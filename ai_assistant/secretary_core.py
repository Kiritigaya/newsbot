"""Общее состояние ИИ-секретаря и обработка кнопок/действий владельца.

Используется двумя процессами:
  * secretary.py     — опрашивает личные сообщения и присылает черновики;
  * bot.py           — принимает нажатия кнопок и текст владельца в Telegram-боте.
Доступ к файлу состояния — через простой файловый lock.
"""
import asyncio
import html
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx

import ai_core
from tg_mcp import TelegramMCP

log = logging.getLogger("secretary")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
STATE_FILE = DATA_DIR / "secretary_state.json"
LOCK_FILE = DATA_DIR / "secretary_state.lock"

NO_REPLY = "NO_REPLY"
MAX_DISPLAY_INCOMING = 1500


# ---------------- Состояние ----------------
def _default_state() -> dict:
    return {"initialized": False, "enabled": True, "seq": 0, "chats": {}, "drafts": {}}


def _load_unlocked() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text("utf-8"))
            if isinstance(data, dict):
                base = _default_state()
                base.update(data)
                return base
        except (ValueError, OSError):
            pass
    return _default_state()


def _save_unlocked(state: dict) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, STATE_FILE)


@contextmanager
def edit_state(timeout: float = 15.0):
    deadline = time.time() + timeout
    fd = None
    while True:
        try:
            fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - LOCK_FILE.stat().st_mtime > 30:
                    LOCK_FILE.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise TimeoutError("Не удалось захватить lock состояния secretary")
            time.sleep(0.05)
    try:
        state = _load_unlocked()
        yield state
        _save_unlocked(state)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                LOCK_FILE.unlink(missing_ok=True)
            except OSError:
                pass


def get_state() -> dict:
    return _load_unlocked()


def is_enabled() -> bool:
    return bool(get_state().get("enabled", True))


def set_enabled(value: bool) -> bool:
    with edit_state() as st:
        st["enabled"] = bool(value)
    return bool(value)


def count_pending() -> int:
    return sum(1 for d in get_state().get("drafts", {}).values() if d.get("status") == "pending")


def prune_drafts(st: dict, keep: int = 300) -> None:
    drafts = st.get("drafts", {})
    if len(drafts) > keep:
        items = sorted(drafts.items(), key=lambda kv: kv[1].get("created", ""))
        for key, _ in items[: len(drafts) - keep]:
            drafts.pop(key, None)


def add_draft(chat_id: str, chat_name: str, username: str, incoming: str, draft: str) -> dict:
    with edit_state() as st:
        st["seq"] = int(st.get("seq", 0)) + 1
        draft_id = f"d{st['seq']}"
        rec = {
            "id": draft_id,
            "chat_id": str(chat_id),
            "chat_name": chat_name,
            "username": username or "",
            "incoming": incoming,
            "draft": draft,
            "status": "pending",
            "created": datetime.now(timezone.utc).isoformat(),
            "owner_msg_id": None,
        }
        st.setdefault("drafts", {})[draft_id] = rec
        prune_drafts(st)
        return rec


def get_draft(draft_id: str) -> dict | None:
    return get_state().get("drafts", {}).get(draft_id)


def update_draft(draft_id: str, **fields) -> dict | None:
    with edit_state() as st:
        rec = st.get("drafts", {}).get(draft_id)
        if rec is None:
            return None
        rec.update(fields)
        return dict(rec)


# ---------------- Уведомление владельца ----------------
def _is_no_reply(draft: dict) -> bool:
    return str(draft.get("draft", "")).strip().upper() == NO_REPLY


def draft_text(rec: dict, footer: str = "") -> str:
    name = html.escape(rec.get("chat_name") or "Без имени")
    username = (rec.get("username") or "").strip()
    who = f"<b>{name}</b>" + (f" (@{html.escape(username)})" if username else "")
    incoming = html.unescape(rec.get("incoming") or "")
    if len(incoming) > MAX_DISPLAY_INCOMING:
        incoming = incoming[:MAX_DISPLAY_INCOMING].rstrip() + "…"
    parts = [
        "💬 <b>Новое личное сообщение</b>",
        f"👤 {who}",
        "",
        f"<blockquote>{html.escape(incoming)}</blockquote>",
        "",
    ]
    if not str(rec.get("draft", "")).strip():
        parts.append("⚠️ <i>ИИ сейчас недоступен — напишите ответ вручную (кнопка «Свой текст»).</i>")
    elif _is_no_reply(rec):
        parts.append("🤖 <i>Похоже, отвечать не нужно (рассылка или уведомление).</i>")
    else:
        parts.append("🤖 <b>Черновик ответа:</b>")
        parts.append(html.escape(rec.get("draft", "")))
    parts.append("")
    parts.append(f"<i>Чат: {html.escape(str(rec.get('chat_id', '')))}</i>")
    if footer:
        parts.append("")
        parts.append(footer)
    return "\n".join(parts)


def draft_keyboard(rec: dict) -> dict | None:
    if rec.get("status") != "pending":
        return None
    did = rec["id"]
    if not str(rec.get("draft", "")).strip():
        return {
            "inline_keyboard": [[
                {"text": "✏️ Свой текст", "callback_data": f"sec:edit:{did}"},
                {"text": "✖️ Закрыть", "callback_data": f"sec:skip:{did}"},
            ]]
        }
    if _is_no_reply(rec):
        return {"inline_keyboard": [[{"text": "✖️ Закрыть", "callback_data": f"sec:skip:{did}"}]]}
    return {
        "inline_keyboard": [
            [
                {"text": "✅ Отправить", "callback_data": f"sec:send:{did}"},
                {"text": "🔄 Другой вариант", "callback_data": f"sec:regen:{did}"},
            ],
            [
                {"text": "✏️ Свой текст", "callback_data": f"sec:edit:{did}"},
                {"text": "✖️ Не отвечать", "callback_data": f"sec:skip:{did}"},
            ],
        ]
    }


def notify_owner(bot_token: str, owner_id: int, rec: dict) -> int | None:
    """Отправляет владельцу уведомление с черновиком. Возвращает message_id."""
    payload = {
        "chat_id": owner_id,
        "text": draft_text(rec),
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    kb = draft_keyboard(rec)
    if kb:
        payload["reply_markup"] = kb
    r = httpx.post(f"https://api.telegram.org/bot{bot_token}/sendMessage", json=payload, timeout=30)
    try:
        data = r.json()
    except ValueError:
        data = {}
    if not r.is_success or not data.get("ok"):
        raise RuntimeError(f"Telegram sendMessage: {data.get('description') or r.status_code}")
    return (data.get("result") or {}).get("message_id")


def edit_owner_message(bot, chat_id: int, message_id: int, text: str, reply_markup=None) -> None:
    """Редактирование HTML-сообщения в Telegram (через aiogram-подобный bot.edit_message_text)."""
    return bot.edit_message_text(
        chat_id=chat_id, message_id=message_id, text=text,
        parse_mode="HTML", reply_markup=reply_markup,
    )


# ---------------- Отправка через MCP ----------------
def _send_via_mcp(chat_id: str, text: str) -> str:
    mcp = TelegramMCP()
    try:
        return mcp.send_message(chat_id, text)
    finally:
        mcp.close()


async def _send_owner_reply(chat_id: str, text: str) -> str:
    return await asyncio.to_thread(_send_via_mcp, chat_id, text)


# ---------------- Обработчики кнопок ----------------
async def handle_callback(query, data: str, context, owner_id: int) -> str | None:
    """Обрабатывает sec:* кнопки. Возвращает 'edit:<draft_id>' если включён режим своего текста."""
    _, action, draft_id = (data.split(":", 2) + ["", "", ""])[:3]
    if query.from_user.id != owner_id:
        await query.answer("Это кнопка владельца", show_alert=True)
        return None
    rec = get_draft(draft_id)
    if not rec:
        await query.answer("Черновик уже неактуален", show_alert=True)
        return None
    if rec.get("status") != "pending":
        await query.answer("Уже обработано")
        return None

    chat_id = query.message.chat.id
    msg_id = query.message.message_id
    short_name = rec.get("chat_name") or "собеседника"

    if action == "edit":
        await query.answer()
        await edit_owner_message(
            context.bot, chat_id, msg_id,
            draft_text(rec, "✏️ <b>Напишите текст ответа следующим сообщением</b> (или /cancel, чтобы отменить)."),
            reply_markup=None,
        )
        return f"edit:{draft_id}"

    if action == "skip":
        await query.answer("Пропущено")
        update_draft(draft_id, status="skipped")
        await edit_owner_message(context.bot, chat_id, msg_id, draft_text(rec, "✖️ <b>Без ответа</b>"), reply_markup=None)
        return None

    if action == "regen":
        await query.answer("Генерирую другой вариант…")
        try:
            new_draft = await ai_core.draft_reply(
                rec.get("chat_name", ""), rec.get("username", ""), rec.get("incoming", ""),
                context=get_state().get("recent", {}).get(str(rec.get("chat_id"))),
            )
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось перегенерировать черновик: %s", e)
            await edit_owner_message(
                context.bot, chat_id, msg_id,
                draft_text(rec, "⚠️ <b>ИИ сейчас недоступен.</b> Попробуйте ещё раз чуть позже."),
                reply_markup=draft_keyboard(rec),
            )
            return None
        updated = update_draft(draft_id, draft=new_draft) or {**rec, "draft": new_draft}
        await edit_owner_message(context.bot, chat_id, msg_id, draft_text(updated), reply_markup=draft_keyboard(updated))
        return None

    if action == "send":
        await query.answer("Отправляю…")
        try:
            await _send_owner_reply(rec["chat_id"], rec["draft"])
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось отправить ответ в чат %s: %s", rec.get("chat_id"), e)
            err = html.escape(str(e)[:300])
            await edit_owner_message(
                context.bot, chat_id, msg_id,
                draft_text(rec, f"⚠️ <b>Не удалось отправить:</b> {err}"),
                reply_markup=draft_keyboard(rec),
            )
            return None
        update_draft(draft_id, status="sent", sent_at=datetime.now(timezone.utc).isoformat())
        await edit_owner_message(context.bot, chat_id, msg_id, draft_text(rec, "✅ <b>Отправлено</b>"), reply_markup=None)
        return None

    await query.answer("Неизвестное действие", show_alert=True)
    return None


async def send_custom_text(update, draft_id: str) -> bool:
    """Отправляет свой текст владельца в чат черновика. Возвращает True при успехе."""
    rec = get_draft(draft_id)
    msg = update.message
    if not rec or rec.get("status") != "pending":
        await msg.reply_text("⚠️ Черновик уже неактуален. Напишите сообщение ещё раз — я отвечу как ИИ.")
        return True
    text = (msg.text or "").strip()
    if not text:
        await msg.reply_text("Пустое сообщение — напишите текст ответа.")
        return False
    try:
        await _send_owner_reply(rec["chat_id"], text)
    except Exception as e:  # noqa: BLE001
        log.warning("Не удалось отправить свой текст в чат %s: %s", rec.get("chat_id"), e)
        await msg.reply_text(f"⚠️ Не удалось отправить: {str(e)[:300]}\nПопробуйте написать текст ещё раз или /cancel.")
        return False
    update_draft(draft_id, status="sent", sent_text=text, sent_at=datetime.now(timezone.utc).isoformat())
    await msg.reply_text(f"✅ Отправлено «{rec.get('chat_name') or 'собеседник'}»")
    return True

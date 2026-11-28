"""Telegram-бот-ассистент: фильтр входящих сообщений.

Люди пишут боту (попадают к боту, а не сразу в личку владельцу).
Пока человек не одобрен, его сообщение уходит владельцу на согласование
с кнопками «Впустить / Заблокировать». После одобрения сообщения такого
человека пересылаются владельцу сразу, а ответ владельца (Reply на
пересланное сообщение) уходит обратно через бота.

Команды владельца:
  /start /help /id /pending /approve /block /unblock
  /users /blocked /clearpending /stats /on /off

Токен: ASSISTANT_BOT_TOKEN (или старый MONITOR_BOT_TOKEN — совместимость).
Владелец: CHAT_ID из окружения, иначе первый, кто напишет /start в личку.
Состояние хранится в monitor_data/ (как и раньше, чтобы деплой не ломался).
"""
import html
import json
import logging
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

TOKEN = os.environ.get("ASSISTANT_BOT_TOKEN") or os.environ["MONITOR_BOT_TOKEN"]
DATA_DIR = Path(os.environ.get("DATA_DIR", "monitor_data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

OWNER_FILE = DATA_DIR / "owner.json"
TRUSTED_FILE = DATA_DIR / "trusted.json"
BLOCKED_FILE = DATA_DIR / "blocked.json"
PENDING_FILE = DATA_DIR / "pending.json"
LINKS_FILE = DATA_DIR / "links.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
STATS_FILE = DATA_DIR / "stats.json"

MAX_FORWARD = 10          # сколько накопленных сообщений переслать при одобрении
PREVIEW_LEN = 500

DEFAULT_SETTINGS = {"enabled": True}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("assistantbot")


# ---------------- Состояние ----------------
def load_json(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text("utf-8"))
        except (ValueError, json.JSONDecodeError):
            pass
    return json.loads(json.dumps(default))


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")


def settings() -> dict:
    s = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
    for key, value in DEFAULT_SETTINGS.items():
        s.setdefault(key, value)
    return s


def get_owner() -> int:
    env = int(os.environ.get("CHAT_ID", "0") or 0)
    if env:
        return env
    try:
        return int(load_json(OWNER_FILE, {}).get("owner", 0) or 0)
    except (ValueError, TypeError):
        return 0


def set_owner(chat_id: int) -> None:
    save_json(OWNER_FILE, {"owner": chat_id})


def is_owner(update: Update) -> bool:
    owner = get_owner()
    return bool(owner) and update.effective_chat.id == owner


def load_dict(path) -> dict:
    """Совместимость: раньше списки могли храниться как list."""
    data = load_json(path, {})
    if isinstance(data, list):
        return {str(x.get("id", x)): x for x in data if isinstance(x, dict)}
    return data if isinstance(data, dict) else {}


def load_trusted() -> dict:
    return load_dict(TRUSTED_FILE)


def load_blocked() -> dict:
    return load_dict(BLOCKED_FILE)


def load_pending() -> dict:
    return load_dict(PENDING_FILE)


def load_links() -> dict:
    return load_dict(LINKS_FILE)


def save_trusted(d): save_json(TRUSTED_FILE, d)
def save_blocked(d): save_json(BLOCKED_FILE, d)
def save_pending(d): save_json(PENDING_FILE, d)
def save_links(d):
    items = list(d.items())[-5000:]
    save_json(LINKS_FILE, dict(items))


def bump_stat(key: str, value: int = 1) -> None:
    stats = load_json(STATS_FILE, {})
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    d = stats.setdefault(day, {})
    d[key] = d.get(key, 0) + value
    if len(stats) > 60:
        for old in sorted(stats)[:-60]:
            stats.pop(old, None)
    save_json(STATS_FILE, stats)


# ---------------- Вспомогательное ----------------
def person_info(user, include_id: bool = True) -> dict:
    return {
        "id": user.id,
        "username": user.username or "",
        "first_name": user.first_name or "",
        "last_name": user.last_name or "",
        "since": datetime.now(timezone.utc).isoformat(),
    }


def info_html(info: dict) -> str:
    name = " ".join(x for x in (info.get("first_name"), info.get("last_name")) if x) or "Без имени"
    out = html.escape(name)
    if info.get("username"):
        out += f" · @{html.escape(info['username'])}"
    if info.get("id") is not None:
        out += f" · <code>{info['id']}</code>"
    return out


def message_preview(msg) -> str:
    if msg.text:
        return msg.text or ""
    if msg.caption:
        return f"[медиа] {msg.caption}"
    kind = (
        ("photo", "[фото]"), ("video", "[видео]"), ("voice", "[голосовое]"),
        ("video_note", "[видеосообщение]"), ("audio", "[аудио]"),
        ("document", "[документ]"), ("sticker", "[стикер]"),
        ("animation", "[гифка]"), ("location", "[геопозиция]"),
        ("contact", "[контакт]"), ("poll", "[опрос]"),
    )
    for attr, label in kind:
        if getattr(msg, attr, None):
            return label
    return "[сообщение]"


def request_text(p: dict) -> str:
    preview = html.escape((p.get("last_text") or "")[:PREVIEW_LEN])
    created = (p.get("created") or "")[11:19]
    return (
        "🔒 <b>Запрос на доступ</b>\n\n"
        f"👤 {info_html(p)}\n"
        f"📨 Сообщений: {p.get('count', 1)}\n"
        f"🕐 {created}\n\n"
        f"📝 «{preview}»\n\n"
        "Впустить — сообщения этого человека будут приходить сразу, "
        "а ваши ответы через бота пойдут ему."
    )


def request_keyboard(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Впустить", callback_data=f"ok|{token}"),
        InlineKeyboardButton("❌ Заблокировать", callback_data=f"no|{token}"),
    ]])


def find_pending(arg: str):
    pending = load_pending()
    if arg in pending:
        return arg, pending[arg]
    for uid, p in pending.items():
        if p.get("token") == arg or str(p.get("id")) == arg:
            return uid, p
    return None, None


# ---------------- Пересылка ----------------
async def forward_direct(update: Update, context: ContextTypes.DEFAULT_TYPE, user) -> None:
    owner = get_owner()
    try:
        sent = await context.bot.forward_message(
            chat_id=owner,
            from_chat_id=update.effective_chat.id,
            message_id=update.message.message_id,
        )
        links = load_links()
        links[str(sent.message_id)] = user.id
        save_links(links)
        bump_stat("forwarded")
    except Exception as e:
        log.warning("Не удалось переслать сообщение: %s", e)
        try:
            await context.bot.send_message(
                owner, f"⚠️ Не удалось переслать сообщение от {info_html(person_info(user))}: {e}",
                parse_mode="HTML")
        except Exception:
            pass


async def on_user_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Все личные сообщения: и от владельца, и от остальных."""
    if update.effective_chat.type != "private":
        return
    msg = update.message
    if msg is None:
        return
    user = update.effective_user
    owner = get_owner()
    if not owner or user.id == owner:
        await on_owner_message(update, context)
        return

    uid = str(user.id)
    blocked = load_blocked()
    if uid in blocked:
        return  # отклонённые пользователи игнорируются

    if not settings()["enabled"]:
        await forward_direct(update, context, user)
        return

    trusted = load_trusted()
    if uid in trusted:
        await forward_direct(update, context, user)
        return

    pending = load_pending()
    preview = message_preview(msg)
    if uid in pending:
        p = pending[uid]
        p.setdefault("messages", []).append(msg.message_id)
        p["count"] = p.get("count", 1) + 1
        p["last_text"] = preview
        save_pending(pending)
        try:
            await context.bot.edit_message_text(
                chat_id=owner, message_id=p["owner_msg_id"],
                text=request_text(p), parse_mode="HTML",
                reply_markup=request_keyboard(p["token"]))
        except Exception as e:
            log.debug("Не удалось обновить запрос: %s", e)
        return

    info = person_info(user)
    token = secrets.token_hex(4)
    p = {
        **info,
        "chat_id": update.effective_chat.id,
        "messages": [msg.message_id],
        "last_text": preview,
        "count": 1,
        "token": token,
        "created": datetime.now(timezone.utc).isoformat(),
    }
    try:
        service = await context.bot.send_message(
            owner, request_text(p), parse_mode="HTML", reply_markup=request_keyboard(token))
        p["owner_msg_id"] = service.message_id
    except Exception as e:
        log.error("Не удалось уведомить владельца: %s", e)
        await msg.reply_text("⚠️ Сейчас отправить сообщение владельцу не получилось. Попробуйте позже.")
        return
    pending[uid] = p
    save_pending(pending)
    bump_stat("requests")
    await msg.reply_text(
        "⏳ Ваше сообщение отправлено владельцу на одобрение. "
        "Как только он вас впустит — мы сможем общаться через бота.")


async def on_owner_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    reply = msg.reply_to_message
    links = load_links()
    key = str(reply.message_id) if reply else ""
    if key not in links:
        await msg.reply_text(
            "Чтобы ответить человеку — сделайте Reply на его пересланное сообщение.\n"
            "/pending — ожидающие · /users — доверенные · /help — команды.")
        return
    target = links[key]
    try:
        await msg.copy_to(chat_id=target)
        bump_stat("replies")
        await msg.reply_text("✅ Отправлено")
    except Exception as e:
        log.warning("Не удалось отправить ответ: %s", e)
        await msg.reply_text(f"❌ Не удалось отправить: {e}")


async def decide(context: ContextTypes.DEFAULT_TYPE, uid: str, p: dict, approve: bool) -> str:
    owner = get_owner()
    trusted, blocked, pending = load_trusted(), load_blocked(), load_pending()
    info = {k: p.get(k) for k in ("id", "username", "first_name", "last_name", "since")}

    if approve:
        trusted[uid] = info
        blocked.pop(uid, None)
        errors = 0
        for mid in p.get("messages", [])[-MAX_FORWARD:]:
            try:
                sent = await context.bot.forward_message(owner, p["chat_id"], mid)
                links = load_links()
                links[str(sent.message_id)] = p["id"]
                save_links(links)
            except Exception as e:
                errors += 1
                log.warning("Не удалось переслать накопленное сообщение: %s", e)
        save_trusted(trusted)
        result = "✅ <b>Впущен</b>"
        if errors:
            result += f"\n⚠️ Не переслано сообщений: {errors}"
        try:
            await context.bot.send_message(
                p["chat_id"],
                "✅ Ваш доступ одобрен! Теперь ваши сообщения владелец получает сразу, "
                "и он может ответить вам через бота.")
        except Exception:
            pass
        bump_stat("approved")
    else:
        blocked[uid] = info
        trusted.pop(uid, None)
        save_trusted(trusted)
        save_blocked(blocked)
        result = "❌ <b>Заблокирован</b>"
        try:
            await context.bot.send_message(
                p["chat_id"], "❌ Владелец отклонил ваш запрос. Дальнейшие сообщения доставлены не будут.")
        except Exception:
            pass
        bump_stat("blocked")

    pending.pop(uid, None)
    save_pending(pending)
    return result + "\n\n" + info_html(info)


# ---------------- Команды ----------------
def owner_only(func):
    async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if not is_owner(update):
            await on_user_message(update, context)
            return
        return await func(update, context)
    wrapped.__name__ = func.__name__
    return wrapped


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    if not get_owner() and update.effective_chat.type == "private":
        set_owner(chat_id)  # первый пишет /start в личку = владелец (если нет CHAT_ID)
    if is_owner(update):
        await update.message.reply_text(
            "🛡 <b>Бот-фильтр включён</b>\n\n"
            "Незнакомцы пишут вам сюда: каждое новое сообщение приходит к вам "
            "с кнопками «Впустить / Заблокировать».\n"
            "Одобренные люди пишут напрямую — их сообщения пересылаются вам, "
            "а ответить можно Reply на пересланное сообщение.\n\n"
            "/help — все команды", parse_mode="HTML")
    else:
        await update.message.reply_text(
            "Здравствуйте! Просто напишите сообщение — я передам его владельцу на одобрение.")


@owner_only
async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🛡 <b>Бот-ассистент / фильтр входящих</b>\n\n"
        "/pending — кто ждёт решения\n"
        "/approve ID|токен — впустить\n"
        "/block ID|токен — заблокировать\n"
        "/unblock ID — снять блок\n"
        "/users — доверенные · /blocked — заблокированные\n"
        "/clearpending — сбросить все запросы\n"
        "/stats — статистика\n"
        "/on /off — выключить/включить фильтр\n"
        "/id — ваш chat_id\n\n"
        "Ответ: Reply на пересланное сообщение → уходит человеку.\n"
        "Владелец задаётся через CHAT_ID или первым /start в личку.",
        parse_mode="HTML")


@owner_only
async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    me = await context.bot.get_me()
    await update.message.reply_text(
        f"🆔 Ваш chat_id: <code>{update.effective_chat.id}</code>\n"
        f"Бот: @{html.escape(me.username or '')}", parse_mode="HTML")


@owner_only
async def cmd_pending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pending = load_pending()
    if not pending:
        await update.message.reply_text("Ожидающих нет.")
        return
    lines = []
    for uid, p in pending.items():
        lines.append(
            f"• {info_html(p)} · токен <code>{p.get('token', '')}</code> · "
            f"сообщений: {p.get('count', 1)}")
    await update.message.reply_text(
        "⏳ <b>Ожидают решения</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@owner_only
async def cmd_approve(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if not args:
        await update.message.reply_text("Формат: /approve ID (номер из /pending)")
        return
    uid, p = find_pending(args[0])
    if not p:
        await update.message.reply_text("Такого запроса нет. Проверьте /pending.")
        return
    result = await decide(context, uid, p, True)
    try:
        await context.bot.edit_message_text(
            chat_id=get_owner(), message_id=p["owner_msg_id"], text=result, parse_mode="HTML")
    except Exception:
        pass
    await update.message.reply_text(
        result + "\n\nОтветьте на пересланное сообщение, чтобы написать ему.", parse_mode="HTML")


@owner_only
async def cmd_block(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if not args:
        await update.message.reply_text("Формат: /block ID (из /pending или /users)")
        return
    arg = args[0]
    uid, p = find_pending(arg)
    if p:
        result = await decide(context, uid, p, False)
        try:
            await context.bot.edit_message_text(
                chat_id=get_owner(), message_id=p["owner_msg_id"], text=result, parse_mode="HTML")
        except Exception:
            pass
        await update.message.reply_text(result, parse_mode="HTML")
        return
    if arg.isdigit():
        uid = str(int(arg))
        trusted, blocked = load_trusted(), load_blocked()
        info = trusted.pop(uid, None) or blocked.get(uid) or {"id": int(uid)}
        save_trusted(trusted)
        blocked[uid] = info
        save_blocked(blocked)
        await update.message.reply_text("🚫 " + info_html(info) + " — заблокирован.", parse_mode="HTML")
        bump_stat("blocked")
    else:
        await update.message.reply_text("Нужен числовой ID пользователя.")


@owner_only
async def cmd_unblock(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if not args or not args[0].isdigit():
        await update.message.reply_text("Формат: /unblock ID")
        return
    uid = str(int(args[0]))
    blocked = load_blocked()
    info = blocked.pop(uid, None)
    save_blocked(blocked)
    await update.message.reply_text(
        "✅ Разблокирован: " + (info_html(info) if info else f"<code>{uid}</code>"), parse_mode="HTML")


@owner_only
async def cmd_users(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    trusted = load_trusted()
    if not trusted:
        await update.message.reply_text("Доверенных пока нет.")
        return
    await update.message.reply_text(
        "✅ <b>Доверенные</b>\n\n" + "\n".join(info_html(p) for p in trusted.values()),
        parse_mode="HTML")


@owner_only
async def cmd_blocked(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    blocked = load_blocked()
    if not blocked:
        await update.message.reply_text("Заблокированных нет.")
        return
    await update.message.reply_text(
        "🚫 <b>Заблокированные</b>\n\n" + "\n".join(info_html(p) for p in blocked.values()),
        parse_mode="HTML")


@owner_only
async def cmd_clearpending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    n = len(load_pending())
    save_pending({})
    await update.message.reply_text(f"🗑 Сброшено запросов: {n}")


@owner_only
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    stats = load_json(STATS_FILE, {})
    lines = []
    for day in sorted(stats, reverse=True)[:7]:
        d = stats[day]
        lines.append(
            f"{day}: ⏳ {d.get('requests', 0)} · ✅ {d.get('approved', 0)} · "
            f"🚫 {d.get('blocked', 0)} · 📨 {d.get('forwarded', 0)} · ↩️ {d.get('replies', 0)}")
    await update.message.reply_text(
        "📊 <b>Статистика</b>\n\n" + ("\n".join(lines) or "Нет данных"), parse_mode="HTML")


@owner_only
async def cmd_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE, enabled: bool | None = None) -> None:
    s = settings()
    s["enabled"] = not s["enabled"] if enabled is None else enabled
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"Фильтр: {'включён' if s['enabled'] else 'выключен (все сразу к вам)'}")


# ---------------- Кнопки ----------------
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_owner(update):
        await query.answer("Только владелец может решать", show_alert=True)
        return
    data = query.data or ""
    if "|" not in data:
        await query.answer()
        return
    action, token = data.split("|", 1)
    await query.answer()
    if action not in ("ok", "no"):
        return
    uid, p = find_pending(token)
    if not p:
        await query.answer("Запрос уже обработан", show_alert=True)
        return
    result = await decide(context, uid, p, action == "ok")
    try:
        await query.edit_message_text(result, parse_mode="HTML")
    except Exception as e:
        log.debug("Не удалось обновить сообщение с кнопками: %s", e)


def main() -> None:
    app = Application.builder().token(TOKEN).build()
    for cmd, handler in [
        ("start", cmd_start), ("help", cmd_help), ("id", cmd_id),
        ("pending", cmd_pending), ("approve", cmd_approve), ("block", cmd_block),
        ("unblock", cmd_unblock), ("users", cmd_users), ("blocked", cmd_blocked),
        ("clearpending", cmd_clearpending), ("stats", cmd_stats),
        ("on", lambda u, c: cmd_toggle(u, c, True)),
        ("off", lambda u, c: cmd_toggle(u, c, False)),
    ]:
        app.add_handler(CommandHandler(cmd, handler))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.ALL & ~filters.COMMAND & filters.ChatType.PRIVATE,
                                   on_user_message))
    log.info("Assistant bot started. Owner: %s", get_owner() or "не задан")
    app.run_polling(bootstrap_retries=10, timeout=30)


if __name__ == "__main__":
    main()

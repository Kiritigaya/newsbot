"""ИИ-секретарь для личных сообщений Telegram.

Раз в ~20 секунд смотрит личные чаты через telegram-cloud MCP. На каждое новое
входящее сообщение (не от бота и не от самого владельца) генерирует черновик
ответа и присылает владельцу в Telegram-бота с кнопками:
  ✅ Отправить · 🔄 Другой вариант · ✏️ Свой текст · ✖️ Не отвечать

Первый запуск только запоминает текущие позиции в чатах (старые сообщения не
обрабатываются). Отправка в чат происходит только после подтверждения владельца.
"""
import asyncio
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ai_core
import secretary_core
from tg_mcp import TelegramMCP

try:
    import winreg
except ImportError:  # не Windows
    winreg = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("secretary")

BASE_DIR = Path(__file__).resolve().parent
TG_DIR = BASE_DIR.parent
POLL_INTERVAL = float(os.environ.get("SECRETARY_POLL_INTERVAL", "20"))
READ_LIMIT = 8

# Свои боты, которых точно не нужно считать собеседниками
OWN_BOT_IDS = {"9098568599", "9264860487", "9261503532", "9139003725", "9094212367"}

CHAT_LINE_RE = re.compile(r"^P (.+?) \((-?\d+)\)(.*)$")
HEADER_RE = re.compile(r"^\[#(\d+)\] \[([^\]]+)\] ([^\n]*?): ", re.M)
USERNAME_RE = re.compile(r"\(@([A-Za-z0-9_]+)\)")


def env_value(name: str, default: str = "") -> str:
    val = os.environ.get(name, "").strip()
    if val or winreg is None:
        return val or default
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            v, _ = winreg.QueryValueEx(key, name)
            return str(v).strip() or default
    except OSError:
        return default


def get_bot_token() -> str:
    token = env_value("BOT_TOKEN")
    if not token:
        raise RuntimeError("BOT_TOKEN не задан")
    return token


def get_owner_id() -> int:
    raw = env_value("CHAT_ID")
    if not raw:
        chat_file = TG_DIR / "chat_id.json"
        if chat_file.exists():
            raw = chat_file.read_text("utf-8").strip()
    return int(raw)


# ---------------- Парсинг ответов MCP ----------------
def parse_private_chats(text: str) -> list[dict]:
    chats = []
    for line in (text or "").splitlines():
        m = CHAT_LINE_RE.match(line.strip())
        if not m:
            continue
        name, cid, flags = m.group(1).strip(), m.group(2), m.group(3)
        chats.append({
            "name": name,
            "id": cid,
            "is_bot": "[bot]" in flags,
            "unread": "[unread]" in flags,
        })
    return chats


def parse_messages(text: str) -> list[dict]:
    text = (text or "").replace("\r\n", "\n")
    matches = list(HEADER_RE.finditer(text))
    msgs = []
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.end():end].strip("\n").rstrip()
        sender = m.group(3).strip()
        um = USERNAME_RE.search(sender)
        msgs.append({
            "id": int(m.group(1)),
            "date": m.group(2),
            "sender": sender,
            "username": um.group(1) if um else "",
            "name": sender[: um.start()].strip() if um else sender,
            "text": body.strip(),
        })
    return msgs


def is_self(msg: dict, self_username: str) -> bool:
    if not self_username:
        return False
    return msg.get("username", "").lower() == self_username.lower()


def is_recent(date_iso: str, minutes: int = 30) -> bool:
    try:
        dt = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return False
    return datetime.now(timezone.utc) - dt <= timedelta(minutes=minutes)


# ---------------- Основная логика ----------------
class Secretary:
    def __init__(self):
        self.mcp = TelegramMCP()
        self.bot_token = get_bot_token()
        self.owner_id = get_owner_id()
        self.self_id, self.self_username = self._detect_self()

    def _detect_self(self) -> tuple[str, str]:
        self_id, self_user = "", ""
        try:
            status = self.mcp.status()
            m = re.search(r"id:\s*(\d+)", status)
            if m:
                self_id = m.group(1)
            m = re.search(r"@([A-Za-z0-9_]+)", status)
            if m:
                self_user = m.group(1)
            log.info("Аккаунт Telegram: %s", status.strip())
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось получить статус Telegram: %s", e)
        return self_id or "1440263744", self_user or "PnM_Circles"

    def _notify(self, text: str) -> None:
        import httpx
        try:
            httpx.post(
                f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
                json={"chat_id": self.owner_id, "text": text, "parse_mode": "HTML"},
                timeout=30,
            )
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось уведомить владельца: %s", e)

    def baseline(self) -> None:
        """Запоминает последние id сообщений во всех личных чатах, ничего не обрабатывая."""
        chats_text = self.mcp.list_private_chats(40)
        chats = parse_private_chats(chats_text)
        positions = {}
        for chat in chats:
            if chat["is_bot"] or chat["id"] in (self.self_id, *OWN_BOT_IDS):
                continue
            try:
                msgs = parse_messages(self.mcp.read_messages(chat["id"], READ_LIMIT))
            except Exception as e:  # noqa: BLE001
                log.warning("Не удалось прочитать чат %s (%s): %s", chat["name"], chat["id"], e)
                continue
            last_id = max((m["id"] for m in msgs), default=0)
            positions[chat["id"]] = {"last_id": last_id, "name": chat["name"]}
        with secretary_core.edit_state() as st:
            st["chats"].update(positions)
            st["initialized"] = True
        log.info("Базовая линия: %s личных чатов", len(positions))

    async def poll_once(self) -> None:
        st = secretary_core.get_state()
        if not st.get("enabled", True):
            return
        chats_text = await asyncio.to_thread(self.mcp.list_private_chats, 40)
        chats = parse_private_chats(chats_text)
        for chat in chats:
            cid = chat["id"]
            if chat["is_bot"] or cid == self.self_id or cid in OWN_BOT_IDS:
                continue
            try:
                raw = await asyncio.to_thread(self.mcp.read_messages, cid, READ_LIMIT)
            except Exception as e:  # noqa: BLE001
                log.warning("Чтение чата %s не удалось: %s", cid, e)
                continue
            msgs = sorted(parse_messages(raw), key=lambda m: m["id"])
            if not msgs:
                continue
            st = secretary_core.get_state()
            chat_known = cid in st.get("chats", {})
            known = int((st.get("chats", {}).get(cid) or {}).get("last_id", 0) or 0)
            max_id = max(m["id"] for m in msgs)
            if not chat_known:
                # Чат впервые появился в списке (новый собеседник): берём только свежее последнее сообщение
                new = [msgs[-1]] if is_recent(msgs[-1]["date"]) else []
            else:
                new = [m for m in msgs if m["id"] > known]
            incoming = [m for m in new if not is_self(m, self.self_username)]
            if not incoming:
                if max_id > known:
                    with secretary_core.edit_state() as st2:
                        rec = st2["chats"].setdefault(cid, {})
                        rec.update({"last_id": max_id, "name": chat["name"]})
                continue

            incoming_text = "\n".join(m["text"] for m in incoming if m["text"]).strip()
            if not incoming_text:
                incoming_text = "(медиа/вложение без текста)"
            incoming_text = incoming_text[:2500]
            first_new_id = min(m["id"] for m in incoming)
            context = [
                {"self": is_self(m, self.self_username), "text": m["text"]}
                for m in msgs if m["id"] < first_new_id and m["text"]
            ][-6:]
            sender = incoming[-1]
            display_name = sender["name"] or chat["name"]
            username = sender["username"]

            # фиксируем позицию до долгой генерации, чтобы не задублировать при сбое
            with secretary_core.edit_state() as st2:
                rec = st2["chats"].setdefault(cid, {})
                rec.update({"last_id": max_id, "name": chat["name"]})
                recent = st2.setdefault("recent", {})
                recent[cid] = [{"self": is_self(m, self.self_username), "text": m["text"]} for m in msgs[-8:]]

            log.info("Новое сообщение от %s (%s): %.80s", display_name, cid, incoming_text.replace("\n", " "))
            try:
                draft = await ai_core.draft_reply(display_name, username, incoming_text, context=context)
            except Exception as e:  # noqa: BLE001
                log.error("ИИ не смог подготовить черновик: %s", e)
                draft = ""

            # Если ИИ недоступен (draft == ""), всё равно пересылаем владельцу входящее без черновика
            rec_d = secretary_core.add_draft(cid, display_name, username, incoming_text, draft)
            try:
                mid = await asyncio.to_thread(
                    secretary_core.notify_owner, self.bot_token, self.owner_id, rec_d
                )
                secretary_core.update_draft(rec_d["id"], owner_msg_id=mid)
                log.info("Черновик %s отправлен владельцу", rec_d["id"])
            except Exception as e:  # noqa: BLE001
                log.error("Не удалось уведомить владельца: %s", e)

    async def run(self) -> None:
        log.info("ИИ-секретарь запускается. Владелец: %s, бэкенд: %s", self.owner_id, ai_core.BACKEND)
        st = secretary_core.get_state()
        if not st.get("initialized"):
            await asyncio.to_thread(self.baseline)
            self._notify(
                "🟢 <b>ИИ-секретарь запущен</b>\nСлежу за новыми личными сообщениями. "
                "Черновики ответов будут приходить сюда.\nПауза/включение: /secretary off | on"
            )
        while True:
            try:
                await self.poll_once()
            except Exception as e:  # noqa: BLE001
                log.exception("Ошибка опроса: %s", e)
                await asyncio.sleep(5)
            await asyncio.sleep(POLL_INTERVAL)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    asyncio.run(Secretary().run())


if __name__ == "__main__":
    main()

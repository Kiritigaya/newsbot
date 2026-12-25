"""Клиент удалённого MCP-сервера telegram-cloud (доступ к личному аккаунту Telegram).

Токен берётся из переменной окружения TELEGRAM_MCP_TOKEN, а если её нет —
из конфигурации OpenCode (~/.config/opencode/opencode.json).
"""
import json
import logging
import os
from pathlib import Path

import httpx

log = logging.getLogger("tg_mcp")

OPENCODE_CONFIG = Path(os.path.expanduser("~/.config/opencode/opencode.json"))


def _load_connector_config() -> tuple[str, str]:
    url = os.environ.get("TELEGRAM_MCP_URL", "").strip()
    token = os.environ.get("TELEGRAM_MCP_TOKEN", "").strip()
    if (not url or not token) and OPENCODE_CONFIG.exists():
        try:
            cfg = json.loads(OPENCODE_CONFIG.read_text("utf-8-sig"))
            srv = cfg["mcp"]["servers"]["telegram-cloud"]
            url = url or srv.get("url", "")
            token = token or (srv.get("headers") or {}).get("Authorization", "")
        except Exception as e:  # noqa: BLE001
            log.warning("Не удалось прочитать конфиг OpenCode: %s", e)
    if not url or not token:
        raise RuntimeError("Не заданы TELEGRAM_MCP_URL / TELEGRAM_MCP_TOKEN")
    return url, token


class TelegramMCP:
    """Синхронный MCP-клиент (Streamable HTTP) для telegram-cloud."""

    def __init__(self, timeout: float = 60.0):
        self.url, self._auth = _load_connector_config()
        self.timeout = timeout
        self._client: httpx.Client | None = None
        self._session_id: str | None = None
        self._next_id = 0

    # --- служебное ---
    def _headers(self) -> dict:
        h = {
            "Authorization": self._auth,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    @staticmethod
    def _parse(r: httpx.Response) -> list[dict]:
        msgs = []
        ct = r.headers.get("content-type", "")
        if "text/event-stream" in ct:
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if raw:
                        try:
                            msgs.append(json.loads(raw))
                        except ValueError:
                            pass
        elif r.text.strip():
            try:
                data = json.loads(r.text)
                msgs.extend(data if isinstance(data, list) else [data])
            except ValueError:
                pass
        return msgs

    def _connect(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
        self._client = httpx.Client(timeout=self.timeout)
        self._session_id = None
        init = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "tg-ai-secretary", "version": "1.0"}},
        }
        r = self._client.post(self.url, headers=self._headers(), json=init)
        r.raise_for_status()
        sid = r.headers.get("mcp-session-id")
        if sid:
            self._session_id = sid
        # notifications/initialized (ответ может быть 202 без тела)
        self._client.post(self.url, headers=self._headers(),
                          json={"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        for attempt in (1, 2):
            if self._client is None:
                self._connect()
            self._next_id += 1
            payload = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
            if params is not None:
                payload["params"] = params
            try:
                r = self._client.post(self.url, headers=self._headers(), json=payload)
                if r.status_code in (400, 404, 410) and attempt == 1:
                    log.info("MCP-сессия истекла (%s), переподключаюсь", r.status_code)
                    self._connect()
                    continue
                r.raise_for_status()
            except (httpx.HTTPError, httpx.TransportError):
                if attempt == 1:
                    self._connect()
                    continue
                raise
            msgs = self._parse(r)
            for m in msgs:
                if m.get("id") == payload["id"]:
                    if "error" in m:
                        raise RuntimeError(str(m["error"].get("message", m["error"])))
                    return m.get("result", {})
            raise RuntimeError("MCP-сервер не вернул ответ на запрос")
        raise RuntimeError("MCP: не удалось выполнить запрос")

    # --- API ---
    def call_tool(self, name: str, arguments: dict | None = None) -> str:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        parts = [p.get("text", "") for p in (result.get("content") or []) if p.get("type") == "text"]
        text = "\n".join(parts).strip()
        if result.get("isError"):
            raise RuntimeError(text or f"MCP-инструмент {name} вернул ошибку")
        return text

    def status(self) -> str:
        return self.call_tool("telegram-status")

    def list_private_chats(self, limit: int = 30) -> str:
        return self.call_tool("telegram-list-chats", {"filterType": "private", "limit": limit})

    def read_messages(self, chat_id: str | int, limit: int = 6) -> str:
        return self.call_tool("telegram-read-messages", {"chatId": str(chat_id), "limit": limit})

    def send_message(self, chat_id: str | int, text: str, reply_to: int | None = None) -> str:
        args = {"chatId": str(chat_id), "text": text}
        if reply_to:
            args["replyTo"] = int(reply_to)
        return self.call_tool("telegram-send-message", args)

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

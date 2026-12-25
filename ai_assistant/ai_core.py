"""Ядро ИИ для Telegram-ассистента.

Бэкенды (выбираются по AI_BACKEND, по умолчанию auto):
  * ollama       — локальная модель (по умолчанию qwen2.5:3b-instruct, если установлена);
  * gemini       — Google Gemini (нужен GEMINI_API_KEY или GOOGLE_API_KEY);
  * groq         — Groq (нужен GROQ_API_KEY);
  * openrouter   — OpenRouter (нужен OPENROUTER_API_KEY);
  * pollinations — бесплатный облачный API без ключа (лимит ~1 ответ в 45 с на IP);
  * opencode     — бесплатная облачная модель через OpenCode CLI (агент tg-ai без инструментов).

AI_BACKEND: auto | ollama | gemini | groq | openrouter | pollinations | opencode | список через запятую.
В auto: в GitHub Actions сначала облачные с ключами (gemini → groq → openrouter), затем ollama (gemma3:4b в раннере),
потом pollinations → opencode; локально: сначала ollama, затем облачные.
"""
import asyncio
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path

import httpx

log = logging.getLogger("ai_core")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
MEMORY_FILE = DATA_DIR / "chat_memory.json"

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("AI_OLLAMA_MODEL", "qwen2.5:3b-instruct")
OPENCODE_CLI = os.environ.get(
    "OPENCODE_CLI",
    r"C:\Users\ZACK\AppData\Roaming\ai.opencode.desktop\cli\2.3.2-x64\opencode-cli.exe",
)
OPENCODE_AGENT = os.environ.get("AI_OPENCODE_AGENT", "tg-ai")
OPENCODE_MODEL = os.environ.get("AI_OPENCODE_MODEL", "opencode/deepseek-v4.1-flash-free")
BACKEND = os.environ.get("AI_BACKEND", "auto").strip().lower()

GEMINI_KEY = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
GEMINI_MODEL = os.environ.get("AI_GEMINI_MODEL", "gemini-2.5-flash")
GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.environ.get("AI_GROQ_MODEL", "llama-3.3-70b-versatile")
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "").strip()
OPENROUTER_MODEL = os.environ.get("AI_OPENROUTER_MODEL", "openrouter/free")
POLLINATIONS_URL = os.environ.get("AI_POLLINATIONS_URL", "https://text.pollinations.ai/openai/chat/completions")
POLLINATIONS_MODEL = os.environ.get("AI_POLLINATIONS_MODEL", "openai")

MAX_HISTORY = 16          # сообщений (user+assistant) в памяти диалога
MAX_PROMPT_CHARS = 6500   # ограничение на текст запроса в opencode-cli (argv Windows)

CHAT_SYSTEM = (
    "Ты — личный ИИ-ассистент владельца в Telegram. Отвечай дружелюбно, по делу и на языке собеседника "
    "(обычно русский). Пиши простым текстом без Markdown-таблиц; короткие списки допустимы. "
    "У тебя ЕСТЬ доступ к интернету: к сообщению могут прилагаться результаты веб-поиска, а при наличии "
    "встроенного поиска ты можешь искать сам. Если результаты поиска релевантны вопросу — опирайся на них, "
    "пересказывай суть своими словами и не выдумывай факты вне этих материалов и своих знаний. "
    "Никогда не отвечай, что у тебя нет доступа к интернету или что ты не можешь искать информацию. "
    "Если информации действительно нет — честно скажи, что не нашёл."
)

WEB_CONTEXT_PREAMBLE = (
    "Ниже — результаты поиска в интернете по запросу пользователя. Ты ОБЯЗАН использовать их в ответе: "
    "перескажи найденное по-русски (если пользователь пишет по-русски), кратко и по делу, своими словами. "
    "Не выдумывай факты, которых нет в этих материалах и твоих знаниях. Если материалы не относятся к вопросу — "
    "игнорируй их. Никогда не говори, что у тебя нет доступа к интернету. "
    "Пиши ответ на языке пользователя, без вставок слов из других языков."
)

DRAFT_SYSTEM = (
    "Ты — ИИ-секретарь владельца аккаунта в Telegram. Владелец получил личное сообщение, и тебе нужно "
    "написать краткий черновик ответа от его имени. Стиль владельца: простой, дружелюбный, живой, без "
    "канцелярита и без обилия эмодзи; обычно 1–3 предложения. Отвечай на языке входящего сообщения. "
    "Не обещай конкретных сумм, сроков или встреч, если этого явно не следует из переписки; если нужно "
    "что-то уточнить — задай короткий вопрос. Если сообщение — спам, реклама, автоматическое уведомление "
    "или явно не требует ответа, верни ровно: NO_REPLY. "
    "Верни только текст ответа, без кавычек, пояснений и подписей."
)


# ---------------- Память диалога ----------------
def load_memory() -> dict:
    if MEMORY_FILE.exists():
        try:
            data = json.loads(MEMORY_FILE.read_text("utf-8-sig"))
            if isinstance(data, dict):
                return data
        except (ValueError, OSError):
            pass
    return {}


def save_memory(mem: dict) -> None:
    tmp = MEMORY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(mem, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, MEMORY_FILE)


def get_history(key: str) -> list[dict]:
    return list(load_memory().get(key, []))


def add_exchange(key: str, user_text: str, assistant_text: str) -> None:
    mem = load_memory()
    hist = list(mem.get(key, []))
    hist.append({"role": "user", "content": user_text})
    hist.append({"role": "assistant", "content": assistant_text})
    mem[key] = hist[-MAX_HISTORY:]
    # не даём файлу расти бесконечно
    if len(mem) > 50:
        for old in list(mem.keys())[:-50]:
            mem.pop(old, None)
    save_memory(mem)


def reset_history(key: str) -> None:
    mem = load_memory()
    if key in mem:
        mem.pop(key, None)
        save_memory(mem)


# ---------------- Бэкенд: Ollama ----------------
_MODEL_CACHE: dict = {"at": 0.0, "model": ""}
_MODEL_PREFERENCE = ("qwen2.5:3b-instruct", "qwen2.5:7b-instruct", "qwen2.5:1.5b-instruct", "qwen2.5:0.5b")


async def resolve_ollama_model() -> str:
    """Возвращает установленную модель Ollama: желаемую из AI_OLLAMA_MODEL или лучшую доступную."""
    now = time.time()
    if _MODEL_CACHE["model"] and now - _MODEL_CACHE["at"] < 60:
        return _MODEL_CACHE["model"]
    model = OLLAMA_MODEL
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(5.0)) as client:
            r = await client.get(f"{OLLAMA_URL}/api/tags")
            r.raise_for_status()
            installed = [m.get("name", "") for m in (r.json().get("models") or [])]
        if installed and model not in installed:
            for cand in _MODEL_PREFERENCE:
                if cand in installed:
                    log.info("Модель %s не установлена, использую %s", model, cand)
                    model = cand
                    break
    except Exception as e:  # noqa: BLE001
        log.debug("Не удалось получить список моделей Ollama: %s", e)
    _MODEL_CACHE.update({"at": now, "model": model})
    return model


async def _ollama(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700) -> str:
    model = await resolve_ollama_model()
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": "30m",
        "options": {"temperature": temperature, "num_ctx": 8192, "num_predict": max_tokens},
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0, connect=5.0)) as client:
        r = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
        r.raise_for_status()
        data = r.json()
    text = ((data.get("message") or {}).get("content") or "").strip()
    if not text:
        raise RuntimeError("Ollama вернула пустой ответ")
    return text


# ---------------- Бэкенды: OpenAI-совместимые облачные API ----------------
async def _openai_compat(
    url: str,
    api_key: str,
    model: str,
    messages: list[dict],
    temperature: float = 0.7,
    max_tokens: int = 700,
    extra_headers: dict | None = None,
    timeout: float = 90.0,
) -> str:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if extra_headers:
        headers.update(extra_headers)
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
        r = await client.post(url, headers=headers, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
    choices = data.get("choices") or []
    text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
    if not text:
        raise RuntimeError("Пустой ответ модели")
    return text


async def _gemini(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700, use_web: bool = False) -> str:
    """Google Gemini (generateContent). При use_web=True подключает встроенный Google Search (grounding)."""
    if not GEMINI_KEY:
        raise RuntimeError("GEMINI_API_KEY не задан")
    system_parts: list[str] = []
    contents: list[dict] = []
    for m in messages:
        role = m.get("role")
        text = str(m.get("content", "") or "")
        if not text.strip():
            continue
        if role == "system":
            system_parts.append(text)
            continue
        grole = "model" if role == "assistant" else "user"
        if contents and contents[-1]["role"] == grole:
            contents[-1]["parts"][0]["text"] += "\n\n" + text
        else:
            contents.append({"role": grole, "parts": [{"text": text}]})
    payload: dict = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max(1024, max_tokens)},
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    if use_web:
        payload["tools"] = [{"google_search": {}}]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    async with httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=10.0)) as client:
        r = await client.post(url, headers={"x-goog-api-key": GEMINI_KEY, "Content-Type": "application/json"}, json=payload)
        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
        data = r.json()
    cands = data.get("candidates") or []
    if not cands:
        fb = (data.get("promptFeedback") or {}).get("blockReason") or "нет кандидатов"
        raise RuntimeError(f"Gemini: пустой ответ ({fb})")
    cand = cands[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")).strip()
    if not text:
        raise RuntimeError("Gemini вернул пустой ответ")
    if use_web:
        chunks = ((cand.get("groundingMetadata") or {}).get("groundingChunks")) or []
        sources: list[str] = []
        for ch in chunks:
            web = ch.get("web") or {}
            uri, title = web.get("uri", ""), web.get("title", "")
            if uri and uri not in [s for s in sources]:
                sources.append(uri)
        if sources:
            text += "\n\nИсточники:\n" + "\n".join(f"— {u}" for u in sources[:3])
    return text


async def _groq(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700) -> str:
    if not GROQ_KEY:
        raise RuntimeError("GROQ_API_KEY не задан")
    return await _openai_compat(
        "https://api.groq.com/openai/v1/chat/completions",
        GROQ_KEY, GROQ_MODEL, messages, temperature, max_tokens,
    )


async def _openrouter(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700) -> str:
    if not OPENROUTER_KEY:
        raise RuntimeError("OPENROUTER_API_KEY не задан")
    return await _openai_compat(
        "https://openrouter.ai/api/v1/chat/completions",
        OPENROUTER_KEY, OPENROUTER_MODEL, messages, temperature, max_tokens,
        extra_headers={"HTTP-Referer": "https://github.com/Kiritigaya/newsbot", "X-Title": "Telegram AI Assistant"},
    )


async def _pollinations(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700) -> str:
    """Бесплатный API Pollinations (без ключа). Лимит: ~1 ответ в 45 с на IP — ждём и повторяем."""
    last_err = ""
    for attempt in range(3):
        try:
            return await _openai_compat(
                POLLINATIONS_URL, "", POLLINATIONS_MODEL, messages, temperature, max_tokens, timeout=120.0,
            )
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            if attempt >= 2 or "FREE_LIMIT" in last_err:
                # дневная квота сети исчерпана — ждать бессмысленно, переходим к следующему бэкенду
                break
            wait = 5.0 * (attempt + 1)
            m = re.search(r"Retry after (\d+)\s*s", last_err)
            if m:
                wait = min(int(m.group(1)) + 2, 55)
            elif "HTTP 402" in last_err or "HTTP 429" in last_err:
                wait = 20.0
            log.info("Pollinations: повтор через %.0f с (%s)", wait, last_err[:120])
            await asyncio.sleep(wait)
    raise RuntimeError(last_err or "Pollinations недоступен")


# ---------------- Бэкенд: OpenCode CLI (облако) ----------------
def resolve_opencode_cli() -> str:
    env = os.environ.get("OPENCODE_CLI", "").strip()
    if env and Path(env).exists():
        return env
    if Path(OPENCODE_CLI).exists():
        return OPENCODE_CLI
    base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData/Roaming")) / "ai.opencode.desktop" / "cli"
    try:
        cands = sorted(base.glob("*/opencode-cli.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
        if cands:
            return str(cands[0])
    except OSError:
        pass
    return OPENCODE_CLI


def _run_opencode_sync(prompt: str, timeout: int = 120) -> str:
    cli = resolve_opencode_cli()
    if not Path(cli).exists():
        raise RuntimeError("opencode-cli не найден")
    env = os.environ.copy()
    env["NO_COLOR"] = "1"
    with tempfile.TemporaryDirectory(prefix="tg_ai_") as cwd:
        proc = subprocess_run(
            [
                cli, "run",
                "--agent", OPENCODE_AGENT,
                "--model", OPENCODE_MODEL,
                "--format", "json",
                "--archived",
                prompt,
            ],
            cwd=cwd, env=env, timeout=timeout,
        )
    texts, errors = [], []
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        etype = ev.get("type")
        if etype == "text":
            part = ev.get("part") or {}
            if part.get("text"):
                texts.append(part["text"])
        elif etype == "error":
            err = ev.get("error") or {}
            msg = err.get("message") or err.get("type") or "неизвестная ошибка"
            errors.append(str(msg))
    answer = "".join(texts).strip()
    if answer:
        return answer
    if errors:
        raise RuntimeError(errors[-1][:300])
    stderr = (proc.stderr or "").strip()
    raise RuntimeError(f"OpenCode не вернул ответ (код {proc.returncode})" + (f": {stderr[:200]}" if stderr else ""))


def subprocess_run(cmd, cwd=None, env=None, timeout=120):
    import subprocess
    return subprocess.run(
        cmd, cwd=cwd, env=env, timeout=timeout, capture_output=True,
        text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


async def _opencode(prompt: str) -> str:
    return await asyncio.to_thread(_run_opencode_sync, prompt)


# ---------------- Единая точка входа ----------------
def backend_order() -> list[str]:
    if BACKEND and BACKEND != "auto":
        return [b.strip() for b in BACKEND.split(",") if b.strip()]
    if os.environ.get("GITHUB_ACTIONS"):
        # Ollama (gemma3:4b) в раннере даёт более чистое русское и лучше держит контекст, чем бесплатный Pollinations;
        # Pollinations остаётся запасным, если Ollama не поднялась.
        return ["gemini", "groq", "openrouter", "ollama", "pollinations", "opencode"]
    return ["ollama", "gemini", "groq", "openrouter", "pollinations", "opencode"]


def _backend_ready(backend: str) -> bool:
    if backend == "gemini":
        return bool(GEMINI_KEY)
    if backend == "groq":
        return bool(GROQ_KEY)
    if backend == "openrouter":
        return bool(OPENROUTER_KEY)
    return True


async def chat(messages: list[dict], temperature: float = 0.7, max_tokens: int = 700, use_web: bool = False) -> str:
    """messages: [{'role': 'system'|'user'|'assistant', 'content': str}, ...]
    use_web=True — разрешить Gemini встроенный Google Search (остальные бэкенды работают как обычно)."""
    errors = []
    for backend in backend_order():
        if not _backend_ready(backend):
            continue
        try:
            if backend == "ollama":
                return await _ollama(messages, temperature=temperature, max_tokens=max_tokens)
            if backend == "gemini":
                return await _gemini(messages, temperature=temperature, max_tokens=max_tokens, use_web=use_web)
            if backend == "groq":
                return await _groq(messages, temperature=temperature, max_tokens=max_tokens)
            if backend == "openrouter":
                return await _openrouter(messages, temperature=temperature, max_tokens=max_tokens)
            if backend == "pollinations":
                return await _pollinations(messages, temperature=temperature, max_tokens=max_tokens)
            if backend == "opencode":
                prompt = _messages_to_prompt(messages)
                return await _opencode(prompt)
            errors.append(f"{backend}: неизвестный бэкенд")
        except Exception as e:  # noqa: BLE001
            msg = str(e).strip().replace("\n", " ")[:200]
            log.warning("Бэкенд %s недоступен: %s", backend, msg)
            errors.append(f"{backend}: {msg}")
    raise RuntimeError("; ".join(errors) or "нет доступных ИИ-бэкендов")


def _messages_to_prompt(messages: list[dict]) -> str:
    system = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system").strip()
    dialog = [m for m in messages if m.get("role") in ("user", "assistant")]
    current = dialog[-1].get("content", "") if dialog else ""
    if len(current) > 3000:
        current = current[:3000].rstrip() + "…"
    head = ("Инструкция: " + system) if system else ""
    tail = f"Сообщение пользователя: {current}\nОтветь только текстом ответа пользователю."
    budget = MAX_PROMPT_CHARS - len(head) - len(tail) - 40
    hist_lines: list[str] = []
    if budget > 200:
        for m in reversed(dialog[:-1]):
            who = "Пользователь" if m["role"] == "user" else "Ассистент"
            entry = f"{who}: {str(m.get('content', ''))[:1200]}"
            if len("\n".join([entry] + hist_lines)) > budget:
                break
            hist_lines.insert(0, entry)
    lines = [head] if head else []
    if hist_lines:
        lines.append("Предыдущий диалог:")
        lines.extend(hist_lines)
    lines.append(tail)
    return "\n".join(lines)


async def _web_context(user_text: str) -> str:
    """Веб-контекст для бэкендов без встроенного поиска (Wikipedia, Fandom, Tavily, ссылки)."""
    try:
        import web_tools
        return await web_tools.build_web_context(user_text)
    except Exception as e:  # noqa: BLE001
        log.warning("Веб-поиск недоступен: %s", e)
        return ""


async def answer(key: str, user_text: str) -> str:
    """Ответ в личном ИИ-чате с учётом истории диалога и доступом в интернет."""
    history = get_history(key)
    messages = [{"role": "system", "content": CHAT_SYSTEM}]
    native_search = "gemini" in backend_order() and bool(GEMINI_KEY)

    if native_search:
        # Gemini умеет искать в интернете сам (Google Search grounding) — один запрос, без пре-поиска
        try:
            reply = await _gemini(messages + history + [{"role": "user", "content": user_text}], temperature=0.7, max_tokens=900, use_web=True)
            add_exchange(key, user_text, reply)
            return reply
        except Exception as e:  # noqa: BLE001
            log.warning("Gemini (поиск) недоступен: %s — пробую другие бэкенды", str(e)[:160])
            native_search = False

    search_text = user_text
    if history:
        followup = len(user_text) < 90 and not re.search(r"https?://", user_text) and (
            re.match(r"^(?:а|и|ну|ещё|еще|потом|дальше|подробнее|продолжи|перескажи|расскажи|используй|поищи|найди)\b", user_text.strip(), re.I)
            or re.search(r"(?:том|тома|томе|книг|volume|vol\.?)\s*\d+", user_text, re.I)
        )
        if followup:
            prev_users = [m.get("content", "") for m in history if m.get("role") == "user"][-3:]
            prefix = " ".join(u.strip() for u in prev_users if u and u.strip() and u.strip() not in user_text)
            if prefix:
                search_text = f"{prefix} {user_text}"
    web_ctx = await _web_context(search_text)
    if web_ctx:
        messages.append({"role": "system", "content": WEB_CONTEXT_PREAMBLE + "\n\n" + web_ctx})
        history = history[-6:]
    messages.extend(history)
    messages.append({"role": "user", "content": user_text})
    reply = await chat(messages, temperature=0.7, max_tokens=800)
    add_exchange(key, user_text, reply)
    return reply


async def draft_reply(contact_name: str, username: str, incoming: str, context: list[dict] | None = None) -> str:
    """Черновик ответа на входящее личное сообщение. Возвращает 'NO_REPLY' или текст."""
    parts = [DRAFT_SYSTEM]
    if context:
        ctx_lines = []
        for m in context[-6:]:
            who = "Владелец" if m.get("self") else (contact_name or "Собеседник")
            ctx_lines.append(f"{who}: {m.get('text', '')[:600]}")
        parts.append("\nПоследние сообщения переписки:\n" + "\n".join(ctx_lines))
    parts.append(f"\nНовое входящее сообщение от {contact_name}" + (f" (@{username})" if username else "") + f":\n{incoming}")
    messages = [{"role": "system", "content": "\n".join(parts)}, {"role": "user", "content": incoming}]
    reply = await chat(messages, temperature=0.6, max_tokens=400)
    reply = reply.strip().strip('"«»').strip()
    if "NO_REPLY" in reply.upper()[:40]:
        return "NO_REPLY"
    return reply

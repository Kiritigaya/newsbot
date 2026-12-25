"""Диагностика №2: llm7.io модели и airforce бесплатные модели."""
import sys
import time

import httpx

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}
MSGS = [
    {"role": "system", "content": "Отвечай кратко по-русски, не выдумывай."},
    {"role": "user", "content": "По этому материалу из вики: Амон схватил Кляйна; Кляйн узнал, что этот мир — Земля; он попал в Забытую Землю Богов. Вопрос: о чём кратко шестой том «Повелителя тайн»? Ответь 2 предложениями."},
]


def log(*a):
    print(*a, flush=True)


# 1. llm7 models
try:
    r = httpx.get("https://api.llm7.io/v1/models", headers={**H, "Referer": "https://github.com/"}, timeout=20, follow_redirects=True)
    log("[llm7_models] HTTP", r.status_code)
    try:
        data = r.json()
        items = data.get("data", data) if isinstance(data, dict) else data
        ids = [str(x.get("id", "")) for x in items if isinstance(x, dict)]
        log("   count:", len(ids), "ids:", ids[:80])
    except Exception as e:  # noqa: BLE001
        log("   not json:", r.text[:300].replace("\n", " "))
except Exception as e:  # noqa: BLE001
    log("[llm7_models] ERR", type(e).__name__, str(e)[:150])

# 2. llm7 chat with several models
for model in ["deepseek-chat", "gpt-4o-mini-2024-07-18", "gpt-5-mini", "mistral-small-3.2-24b-instruct-2506", "qwen2.5-72b-instruct", "gemini-2.0-flash", "gemini-2.5-flash", "llama-3.3-70b-instruct"]:
    try:
        t0 = time.time()
        r = httpx.post("https://api.llm7.io/v1/chat/completions", json={"model": model, "messages": MSGS, "max_tokens": 200}, headers={**H, "Content-Type": "application/json", "Referer": "https://github.com/"}, timeout=60, follow_redirects=True)
        log(f"[llm7 {model}] HTTP {r.status_code} t={time.time()-t0:.1f}s")
        if r.status_code == 200:
            try:
                j = r.json()
                log("   reply:", ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "")[:400].replace("\n", " "))
            except Exception:  # noqa: BLE001
                log("   body:", r.text[:250].replace("\n", " "))
        else:
            log("   body:", r.text[:200].replace("\n", " "))
    except Exception as e:  # noqa: BLE001
        log(f"[llm7 {model}] ERR", type(e).__name__, str(e)[:120])

# 3. airforce models
try:
    r = httpx.get("https://api.airforce/models", headers=H, timeout=20, follow_redirects=True)
    log("[airforce_models] HTTP", r.status_code, "len", len(r.text))
    try:
        d = r.json()
        items = d.get("data", d) if isinstance(d, dict) else d
        if isinstance(items, list):
            free = [x for x in items if isinstance(x, dict) and (x.get("free") or x.get("tier") == "free" or "free" in str(x).lower())]
            log("   total:", len(items), "sample:", [(x.get("id"), x.get("free")) for x in items[:25]])
            log("   free:", [(x.get("id"), x.get("tier")) for x in free[:20]])
        else:
            log("   body:", r.text[:500].replace("\n", " "))
    except Exception:  # noqa: BLE001
        log("   body:", r.text[:400].replace("\n", " "))
except Exception as e:  # noqa: BLE001
    log("[airforce_models] ERR", type(e).__name__, str(e)[:150])

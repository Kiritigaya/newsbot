"""Диагностика: бесплатные LLM-эндпоинты без ключей из GitHub Actions."""
import json
import sys
import time

import httpx

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}
MSGS = [
    {"role": "system", "content": "Отвечай кратко по-русски."},
    {"role": "user", "content": "Скажи одним предложением, кто написал роман «Повелитель тайн»."},
]


def log(*a):
    print(*a, flush=True)


def show(name, t0, r):
    log(f"[{name}] HTTP {r.status_code} t={time.time()-t0:.1f}s ct={r.headers.get('content-type','')[:40]}")
    log("   body:", r.text[:500].replace("\n", " | "))


# 1. duck.ai
try:
    t0 = time.time()
    with httpx.Client(headers=H, timeout=30, follow_redirects=True) as c:
        r = c.get("https://duckduckgo.com/duckchat/v1/status", headers={"x-vqd-accept": "1", "Referer": "https://duckduckgo.com/", "Origin": "https://duckduckgo.com"})
        log(f"[duckai_status] HTTP {r.status_code} t={time.time()-t0:.1f}s vqd4={r.headers.get('x-vqd-4') is not None} hash={r.headers.get('x-vqd-hash-1') is not None} body={r.text[:100]}")
        vqd = r.headers.get("x-vqd-4") or ""
        if vqd:
            for model in ["gpt-4o-mini", "mistral-small-2603", "llama-4-scout"]:
                try:
                    t1 = time.time()
                    r2 = c.post("https://duckduckgo.com/duckchat/v1/chat",
                                headers={"x-vqd-4": vqd, "Referer": "https://duckduckgo.com/", "Origin": "https://duckduckgo.com", "Accept": "text/event-stream", "Content-Type": "application/json"},
                                json={"model": model, "messages": [{"role": "user", "content": MSGS[1]["content"]}]})
                    log(f"[duckai_chat {model}] HTTP {r2.status_code} t={time.time()-t1:.1f}s ct={r2.headers.get('content-type','')[:40]}")
                    log("   body:", r2.text[:400].replace("\n", " | "))
                except Exception as e:  # noqa: BLE001
                    log(f"[duckai_chat {model}] ERR {type(e).__name__}: {str(e)[:150]}")
except Exception as e:  # noqa: BLE001
    log("[duckai] ERR", type(e).__name__, str(e)[:150])

# 2. Hack Club AI
try:
    t0 = time.time()
    r = httpx.post("https://ai.hackclub.com/chat/completions", json={"messages": MSGS}, headers={**H, "Content-Type": "application/json"}, timeout=60, follow_redirects=True)
    show("hackclub", t0, r)
except Exception as e:  # noqa: BLE001
    log("[hackclub] ERR", type(e).__name__, str(e)[:150])

# 3. llm7.io
for url in ["https://api.llm7.io/v1/chat/completions", "https://llm7.io/v1/chat/completions"]:
    try:
        t0 = time.time()
        r = httpx.post(url, json={"model": "gpt-4o-mini", "messages": MSGS}, headers={**H, "Content-Type": "application/json", "Referer": "https://github.com/"}, timeout=60, follow_redirects=True)
        show("llm7 " + url, t0, r)
        break
    except Exception as e:  # noqa: BLE001
        log("[llm7] ERR", url, type(e).__name__, str(e)[:150])

# 4. api.airforce
try:
    t0 = time.time()
    r = httpx.post("https://api.airforce/v1/chat/completions", json={"model": "gpt-4o-mini", "messages": MSGS}, headers={**H, "Content-Type": "application/json"}, timeout=60, follow_redirects=True)
    show("airforce", t0, r)
except Exception as e:  # noqa: BLE001
    log("[airforce] ERR", type(e).__name__, str(e)[:150])

# 5. pollinations status variants
try:
    t0 = time.time()
    r = httpx.get("https://text.pollinations.ai/models", headers=H, timeout=20, follow_redirects=True)
    show("poll_models", t0, r)
except Exception as e:  # noqa: BLE001
    log("[poll_models] ERR", type(e).__name__, str(e)[:150])

# 6. groq-like keyless? no. Check chutes? skip.
# 7. Cloudflare AI playground? skip.
# 8. Yandex free? skip.

"""Диагностика №3: llm7.io чат с доступными моделями + лимиты."""
import sys
import time

import httpx

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}
MSGS = [
    {"role": "system", "content": "Ты — ИИ-ассистент. Отвечай по-русски, кратко, опираясь только на факты из сообщения."},
    {"role": "user", "content": "По этому материалу из вики: Амон схватил Кляйна; Кляйн узнал, что этот мир — Земля; он попал в Забытую Землю Богов и открыл путь во внешний мир. Вопрос: о чём кратко шестой том «Повелителя тайн»? Ответь 2 предложениями."},
]


def log(*a):
    print(*a, flush=True)


for model in ["deepseek-v4.1-flash", "gemini-3.6-flash", "gpt-oss:20b", "mistral-Nemo-Instruct-2407", "glm-5.3-flash", "Qwen3.8-Flash"]:
    try:
        t0 = time.time()
        r = httpx.post("https://api.llm7.io/v1/chat/completions", json={"model": model, "messages": MSGS, "max_tokens": 300}, headers={**H, "Content-Type": "application/json", "Referer": "https://github.com/"}, timeout=90, follow_redirects=True)
        log(f"[llm7 {model}] HTTP {r.status_code} t={time.time()-t0:.1f}s rl={r.headers.get('x-ratelimit-remaining','')}/{r.headers.get('x-ratelimit-limit','')}")
        if r.status_code == 200:
            try:
                j = r.json()
                log("   reply:", ((j.get("choices") or [{}])[0].get("message") or {}).get("content", "")[:500].replace("\n", " "))
                log("   usage:", j.get("usage"))
            except Exception:  # noqa: BLE001
                log("   body:", r.text[:300].replace("\n", " "))
        else:
            log("   body:", r.text[:250].replace("\n", " "))
    except Exception as e:  # noqa: BLE001
        log(f"[llm7 {model}] ERR", type(e).__name__, str(e)[:150])

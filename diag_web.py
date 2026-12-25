"""Тест: веб-поиск + локальная Ollama (fallback) в GitHub Actions."""
import asyncio
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "ai_assistant"))

import web_tools  # noqa: E402
import ai_core  # noqa: E402


async def show(q, do_answer=False):
    t0 = time.time()
    ctx = await web_tools.build_web_context(q)
    print(f"\n=== {q} === len={len(ctx)} t={time.time()-t0:.1f}s", flush=True)
    print(ctx[:1200], flush=True)
    if do_answer:
        t1 = time.time()
        ans = await ai_core.answer("__diag__", q)
        print(f"=== ANSWER t={time.time()-t1:.1f}s ===\n{ans}", flush=True)
        ai_core.reset_history("__diag__")


async def main():
    print("order:", ai_core.backend_order(), "| ollama model:", ai_core.OLLAMA_MODEL, flush=True)
    print("ollama resolved:", await ai_core.resolve_ollama_model(), flush=True)
    await show("сделай краткий пересказ повелителя тайн 6 тома", do_answer=True)
    await show("кто такой Илон Маск")
    await show("расскажи кратко о фильме Интерстеллар", do_answer=True)
    await show("привет")
    await show("какие новости в мире технологий сегодня")


asyncio.run(main())

"""Тест веб-контекста (web_tools) в GitHub Actions."""
import asyncio
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "ai_assistant"))

import web_tools  # noqa: E402
import ai_core  # noqa: E402


async def main():
    print("pollinations model:", ai_core.POLLINATIONS_MODEL, "| order:", ai_core.backend_order(), flush=True)
    print("clean:", repr(web_tools.clean_query("сделай краткий пересказ повелителя тайн 6 тома")), flush=True)
    print("translate:", await web_tools.translate(None, "", "auto", "ru") if False else "", flush=True)

    for q in ["сделай краткий пересказ повелителя тайн 6 тома", "что такое квантовая запутанность"]:
        t0 = time.time()
        ctx = await web_tools.build_web_context(q)
        print(f"\n=== {q} === len={len(ctx)} t={time.time()-t0:.1f}s", flush=True)
        print(ctx, flush=True)

    t0 = time.time()
    ans = await ai_core.answer("__diag__", "сделай краткий пересказ повелителя тайн 6 тома")
    print(f"\n=== ANSWER t={time.time()-t0:.1f}s ===\n{ans}", flush=True)
    ai_core.reset_history("__diag__")


asyncio.run(main())

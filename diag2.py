import asyncio, os, sys
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "ai_assistant"))
import httpx
import web_tools

async def main():
    async with httpx.AsyncClient(headers=web_tools.HEADERS, timeout=web_tools.TIMEOUT, follow_redirects=True) as c:
        for q in ["Volume 7", "Volume 7 Lord of the Mysteries", "Volume 7: Hanged Man", "Том 7"]:
            titles = await web_tools._fandom_search(c, "lordofthemysteries.fandom.com", None, q, 10)
            print("SEARCH", q, "->", titles, flush=True)
        ru_titles = await web_tools._fandom_search(c, "lordofthemysteries.fandom.com", "ru", "Том 7", 10)
        print("SEARCH ru Том 7 ->", ru_titles, flush=True)
        print("extract:", web_tools._extract_volume("повелителя тайн 6 тома а 7 том а 7 том"), flush=True)
        cfg = web_tools.FANDOM_WIKIS[0]
        fc = await web_tools._fandom_context(c, cfg, "сделай краткий пересказ повелителя тайн 6 тома а 7 том? а 7 том? а 7 том?", "ru")
        print("FANDOM_CTX len", len(fc), flush=True)
        for x in fc:
            print("  CHUNK:", x[:700], flush=True)
        ctx = await web_tools.build_web_context("сделай краткий пересказ повелителя тайн 6 тома а 7 том? а 7 том? а 7 том?")
        print("BUILD len", len(ctx), flush=True)
        print(ctx[:1500], flush=True)

asyncio.run(main())

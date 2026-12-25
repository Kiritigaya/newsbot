"""Диагностика веб-поиска №2: Fandom, Jina-прокси поисковиков, русские сайты."""
import re
import sys
import urllib.parse as up

import httpx
from bs4 import BeautifulSoup

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}


def log(*a):
    print(*a, flush=True)


def get(name, url, params=None, headers=None, timeout=20):
    try:
        r = httpx.get(url, params=params, headers=headers or H, timeout=timeout, follow_redirects=True)
        log(f"[{name}] HTTP {r.status_code} len={len(r.content)} ct={r.headers.get('content-type','')[:30]}")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"[{name}] ERR {type(e).__name__}: {str(e)[:120]}")
        return None


def strip_html(html, limit=2500):
    s = BeautifulSoup(html, "lxml")
    for t in s(["script", "style", "noscript", "table", "sup"]):
        t.decompose()
    txt = re.sub(r"\n{3,}", "\n\n", s.get_text("\n", strip=True))
    return txt[:limit]


# 1. Fandom: страницы томов
api = "https://lordofthemysteries.fandom.com/api.php"
for title in ["Volume 6: Lightseeker", "Volume 6: Dream Weaver", "Lord of Mysteries"]:
    r = get("fandom_parse " + title, api, {"action": "parse", "page": title, "prop": "text", "format": "json", "redirects": "1", "disablelimitreport": "1"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        try:
            j = r.json()
            html = (j.get("parse") or {}).get("text", {}).get("*", "")
            log("  text:", strip_html(html, 2200).replace("\n", " | "))
        except Exception as e:  # noqa: BLE001
            log("  parse err:", e, r.text[:200])
        log("-" * 40)

# 2. Fandom ru
for base in ["https://lordofthemysteries.fandom.com/ru/api.php", "https://lord-of-mysteries.fandom.com/ru/api.php"]:
    r = get("fandom_ru " + base, base, {"action": "query", "list": "search", "srsearch": "Том 6", "format": "json", "srlimit": "5"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        try:
            log("  ", [x["title"] for x in r.json()["query"]["search"]])
        except Exception as e:  # noqa: BLE001
            log("  err:", e, r.text[:150])

# 3. Jina-прокси для поисковиков
Q = "Повелитель тайн 6 том краткое содержание"
for name, tgt in [
    ("jina_mojeek", "https://www.mojeek.com/search?q=" + up.quote(Q)),
    ("jina_brave", "https://search.brave.com/search?q=" + up.quote(Q)),
    ("jina_startpage", "https://www.startpage.com/sp/search?query=" + up.quote(Q)),
    ("jina_ecosia", "https://www.ecosia.org/search?q=" + up.quote(Q)),
    ("jina_yandex", "https://yandex.ru/search/?text=" + up.quote(Q)),
    ("jina_marginalia", "https://search.marginalia.nu/search?query=" + up.quote(Q)),
    ("jina_bing_en", "https://www.bing.com/search?q=" + up.quote("Lord of the Mysteries volume 6 summary")),
]:
    r = get(name, "https://r.jina.ai/" + tgt, headers={"User-Agent": UA}, timeout=40)
    if r is not None:
        t = r.text
        log("  topic hits:", t.count("Повелител") + t.count("Mysteries"), "| head:", t[:450].replace("\n", " | "))

# 4. Русские сайты напрямую
for name, url, params in [
    ("litres", "https://www.litres.ru/search/", {"q": "Повелитель тайн том 6"}),
    ("fantlab", "https://fantlab.ru/searchmain", {"searchstr": "Повелитель тайн"}),
    ("shikimori", "https://shikimori.one/api/mangas", {"search": "Повелитель тайн", "limit": 3}),
    ("ranobelib", "https://ranobelib.me/search", {"q": "Повелитель тайн"}),
    ("istari", "https://istaricomics.com/", {"s": "Повелитель тайн"}),
]:
    r = get(name, url, params, timeout=15)
    if r is not None:
        log("  topic hits:", r.text.count("Повелител"), "| head:", r.text[:160].replace("\n", " "))

"""Диагностика веб-поиска №4: альтернативные поисковые API, Fandom детали."""
import json
import re
import sys
import urllib.parse as up

import httpx
from bs4 import BeautifulSoup

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}
Q = "Повелитель тайн 6 том краткое содержание"


def log(*a):
    print(*a, flush=True)


def req(name, method, url, **kw):
    kw.setdefault("headers", H)
    kw.setdefault("timeout", 15)
    kw.setdefault("follow_redirects", True)
    try:
        r = httpx.request(method, url, **kw)
        log(f"[{name}] HTTP {r.status_code} len={len(r.content)} ct={r.headers.get('content-type','')[:30]}")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"[{name}] ERR {type(e).__name__}: {str(e)[:110]}")
        return None


def summarize_json_search(name, r, keys=("title", "url", "description")):
    if r is None or r.status_code != 200:
        return
    try:
        d = r.json()
    except Exception:  # noqa: BLE001
        log("   not json:", r.text[:150].replace("\n", " "))
        return
    items = []
    if isinstance(d, dict):
        for k in ("results", "web", "data", "items"):
            if isinstance(d.get(k), list):
                items = d[k]
                break
        else:
            log("   dict keys:", list(d)[:8])
            return
    elif isinstance(d, list):
        items = [x for x in d if isinstance(x, dict)]
    log("   n_results:", len(items), "| first:", [str(x.get("title", ""))[:50] for x in items[:3]])
    for it in items[:3]:
        log("    *", str(it.get("title", ""))[:70], "|", str(it.get("url", ""))[:70], "|", str(it.get("description", ""))[:100])


# 1. 4get instances
for inst in ["https://4get.ca", "https://4get.silly.computer", "https://4get.konakona.moe", "https://4get.dcs0.hu", "https://4get.lol", "https://4get.sudovanilla.org", "https://4get.perennialte.ch", "https://4get.didyou.men", "https://4get.nerdvpn.de", "https://4get.rooster.lol", "https://4get.uwuclub.org"]:
    r = req("4get " + inst, "GET", inst + "/api/v1/web", params={"s": Q}, headers={**H, "Accept": "application/json"})
    if r is not None and r.status_code == 200:
        try:
            d = r.json()
            items = d[1:] if isinstance(d, list) else []
            log("   n:", len(items), [str(x.get("title", ""))[:45] for x in items[:3]])
        except Exception as e:  # noqa: BLE001
            log("   err:", e, r.text[:120].replace("\n", " "))

# 2. LibreY instances
for inst in ["https://librey.org", "https://search.davidovski.xyz", "https://librey.kieranhomes.com", "https://search.funami.tech", "https://librey.4rst.com"]:
    r = req("librey " + inst, "GET", inst + "/api/v1/web", params={"s": Q})
    if r is not None and r.status_code == 200:
        summarize_json_search("librey", r)

# 3. Stract
r = req("stract", "POST", "https://stract.com/beta/api/search", json={"query": Q}, headers={**H, "Content-Type": "application/json", "Accept": "application/json"})
if r is not None:
    log("   body:", r.text[:300].replace("\n", " "))

# 4. Mwmbl
r = req("mwmbl", "GET", "https://api.mwmbl.org/search", params={"q": Q})
if r is not None:
    log("   body:", r.text[:300].replace("\n", " "))

# 5. Fandom unified variants
for name, url, params in [
    ("funified_a", "https://services.fandom.com/unified-search/page-search", {"query": "Lord of the Mysteries", "limit": 5, "page": 1, "namespace": 0, "language": "en"}),
    ("funified_b", "https://services.fandom.com/unified-search/page-search", {"query": "Lord of the Mysteries", "limit": 5, "lang": "en"}),
    ("funified_c", "https://www.fandom.com/api/v1/Search/List", {"query": "Lord of the Mysteries", "limit": 5}),
]:
    r = req(name, "GET", url, params=params, headers={**H, "Accept": "application/json", "User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        log("   body:", r.text[:350].replace("\n", " "))

# 6. ru fandom: страницы про том 6
ru = "https://lordofthemysteries.fandom.com/ru/api.php"
for q in ["Искатель Света", "Том 6 Искатель Света", "6 том"]:
    r = req("fandom_ru_search " + q, "GET", ru, params={"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": "5"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        try:
            log("   ", [x["title"] for x in r.json()["query"]["search"]])
        except Exception as e:  # noqa: BLE001
            log("   err", e)

# 7. en fandom timeline/synopsis pages
en = "https://lordofthemysteries.fandom.com/api.php"
for title in ["Volume 6: Lightseeker/Timeline of Major Events", "Volume 6: Lightseeker"]:
    r = req("fandom_en " + title, "GET", en, params={"action": "parse", "page": title, "prop": "wikitext", "format": "json", "redirects": "1"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        try:
            wt = r.json()["parse"]["wikitext"]["*"]
            log("   wikitext len:", len(wt), "| head:", wt[:700].replace("\n", " | "))
        except Exception as e:  # noqa: BLE001
            log("   err", e, r.text[:150])

"""Диагностика веб-поиска №5: ru fandom детали, cross-wiki поиск Fandom, mwmbl, перевод запроса, duck.ai."""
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


# 1. ru fandom page details
ru = "https://lordofthemysteries.fandom.com/ru/api.php"
r = req("ru_page", "GET", ru, params={"action": "parse", "page": "Повелитель Тайн (Роман)", "prop": "text", "format": "json", "redirects": "1"}, headers={"User-Agent": "tg-ai-bot/1.0"})
if r is not None and r.status_code == 200:
    try:
        html = r.json()["parse"]["text"]["*"]
        s = BeautifulSoup(html, "lxml")
        anchors = [(a.get("title", ""), a.get_text(" ", strip=True)[:50]) for a in s.find_all("a") if any(k in (a.get("title", "") + a.get_text(" ", strip=True)) for k in ("Искатель", "Том 6", "Том 7", "Том 5", "Том 1"))]
        log("   anchors:", anchors[:20])
        txt = s.get_text("\n", strip=True)
        idx = txt.find("Искатель Света")
        log("   around:", re.sub(r"\s+", " ", txt[max(0, idx - 200): idx + 900]))
        # headings
        log("   headings:", [h.get_text(" ", strip=True)[:60] for h in s.find_all(["h2", "h3", "h4"]) if "Том" in h.get_text() or "Искател" in h.get_text()][:20])
    except Exception as e:  # noqa: BLE001
        log("   err", e, r.text[:150])

# 2. Fandom cross-wiki search
for name, url, params in [
    ("fandom_site_search", "https://www.fandom.com/search", {"query": "Lord of the Mysteries"}),
    ("fandom_community_search", "https://community.fandom.com/wiki/Special:Search", {"query": "Lord of the Mysteries", "scope": "cross-wiki"}),
    ("funified_err", "https://services.fandom.com/unified-search/page-search", {"query": "Lord of the Mysteries", "limit": 5, "page": 1, "namespace": 0, "language": "en"}),
]:
    r = req(name, "GET", url, params=params, headers={**H, "Accept": "application/json, text/html"})
    if r is not None:
        if "search?query" in name or "community" in name:
            s = BeautifulSoup(r.text, "lxml")
            log("   title:", s.title.get_text()[:60] if s.title else None, "| topic:", r.text.count("Mysteries"), "| text:", re.sub(r"\s+", " ", s.get_text(" ", strip=True))[:300])
        else:
            log("   body:", r.text[:400].replace("\n", " "))

# 2b. Fandom search via Jina
for name, tgt in [("jina_fandom_search", "https://www.fandom.com/search?query=" + up.quote("Lord of the Mysteries"))]:
    r = req(name, "GET", "https://r.jina.ai/" + tgt, headers={"User-Agent": UA}, timeout=40)
    if r is not None:
        log("   body:", r.text[:700].replace("\n", " | "))

# 3. mwmbl
r = req("mwmbl_s", "GET", "https://api.mwmbl.org/search", params={"s": "Повелитель тайн 6 том краткое содержание"})
if r is not None:
    log("   body:", r.text[:500].replace("\n", " "))

# 4. translate query ru->en
for text in ["повелитель тайн 6 том", "повелитель тайн 6 том краткое содержание", "Повелитель тайн. Том 6"]:
    r = req("tr_ru_en", "GET", "https://translate.googleapis.com/translate_a/single", params={"client": "gtx", "sl": "ru", "tl": "en", "dt": "t", "q": text})
    if r is not None and r.status_code == 200:
        try:
            log("   ", text, "=>", r.json()[0][0][0])
        except Exception as e:  # noqa: BLE001
            log("   err", e, r.text[:120])

# 5. duck.ai handshake
r = req("duckai_status", "GET", "https://duckduckgo.com/duckchat/v1/status", headers={**H, "x-vqd-accept": "1", "Referer": "https://duckduckgo.com/", "Origin": "https://duckduckgo.com"})
if r is not None:
    log("   vqd:", "x-vqd-4" in r.headers, "| ct:", r.headers.get("content-type"), "| body:", r.text[:120])

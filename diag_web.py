"""Диагностика веб-поиска №6: ru fandom том 6, Mwmbl полностью, litres/fantlab."""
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


def get(name, url, params=None, headers=None, timeout=20):
    try:
        r = httpx.get(url, params=params, headers=headers or H, timeout=timeout, follow_redirects=True)
        log(f"[{name}] HTTP {r.status_code} len={len(r.content)}")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"[{name}] ERR {type(e).__name__}: {str(e)[:110]}")
        return None


def clean(s, n=200):
    return re.sub(r"\s+", " ", s).strip()[:n]


# 1. ru fandom: страница тома 6
ru = "https://lordofthemysteries.fandom.com/ru/api.php"
for title in ["Том 6: Искатель Света", "Том 1: Клоун"]:
    r = get("ru_vol " + title, ru, {"action": "parse", "page": title, "prop": "text", "format": "json", "redirects": "1"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None:
        if r.status_code == 200:
            try:
                j = r.json()
                if "error" in j:
                    log("   error:", j["error"])
                else:
                    s = BeautifulSoup(j["parse"]["text"]["*"], "lxml")
                    t = s.get_text("\n", strip=True)
                    log("   headings:", [h.get_text(" ", strip=True)[:50] for h in s.find_all(["h2", "h3", "h4"])][:15])
                    log("   text:", clean(t, 1800))
            except Exception as e:  # noqa: BLE001
                log("   err", e, r.text[:150])
        else:
            log("   body:", r.text[:150])

# 2. Mwmbl
def mwmbl(q):
    r = get("mwmbl " + q[:35], "https://api.mwmbl.org/search", {"s": q}, timeout=20)
    if r is None or r.status_code != 200:
        return
    try:
        data = r.json()
    except Exception as e:  # noqa: BLE001
        log("   err", e, r.text[:150])
        return
    log("   n:", len(data))
    for it in data[:8]:
        title = "".join(x.get("value", "") for x in it.get("title", [])) if isinstance(it.get("title"), list) else str(it.get("title", ""))
        extract = "".join(x.get("value", "") for x in it.get("extract", [])) if isinstance(it.get("extract"), list) else str(it.get("extract", ""))
        log("    *", clean(title, 80), "|", it.get("url", "")[:90], "|", clean(extract, 130))

mwmbl("Повелитель тайн 6 том краткое содержание")
mwmbl("Повелитель тайн том 6 Искатель Света")
mwmbl("Lord of the Mysteries volume 6 Lightseeker summary")

# 3. litres
r = get("litres", "https://www.litres.ru/search/", {"q": "Повелитель тайн"})
if r is not None and r.status_code == 200:
    s = BeautifulSoup(r.text, "lxml")
    seen = []
    for a in s.find_all("a", href=True):
        t = clean(a.get_text(" ", strip=True), 160)
        tl = t.lower()
        if "повелител" in tl and "тайн" in tl and a["href"] not in [x[1] for x in seen]:
            seen.append((t[:100], a["href"][:110]))
            if len(seen) >= 15:
                break
    for t, h in seen:
        log("   ", t, "|", h)

# 4. fantlab
r = get("fantlab", "https://fantlab.ru/searchmain", {"searchstr": "Повелитель тайн"})
if r is not None and r.status_code == 200:
    s = BeautifulSoup(r.text, "lxml")
    n = 0
    for a in s.find_all("a", href=True):
        t = clean(a.get_text(" ", strip=True), 140)
        if "повелител" in t.lower() and "тайн" in t.lower():
            log("   ", t[:100], "|", a["href"][:110])
            n += 1
            if n >= 12:
                break

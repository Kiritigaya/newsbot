"""Диагностика веб-поиска №3: litres, fandom ru, Jina Bing, перевод, тест ответа ИИ."""
import json
import re
import sys
import time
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
        log(f"[{name}] ERR {type(e).__name__}: {str(e)[:120]}")
        return None


def clean(txt, n=1500):
    return re.sub(r"\s+", " ", txt)[:n]


# 1. litres search
r = get("litres_search", "https://www.litres.ru/search/", {"q": "Повелитель тайн том 6"})
if r is not None and r.status_code == 200:
    s = BeautifulSoup(r.text, "lxml")
    seen = set()
    for a in s.find_all("a", href=True):
        t = clean(a.get_text(" ", strip=True), 160)
        if "повелител" in t.lower() and "тайн" in t.lower() and a["href"] not in seen:
            seen.add(a["href"])
            log("   ", t[:120], "|", a["href"][:120])
            if len(seen) >= 8:
                break
    # also raw regex links
    for m in re.finditer(r'href="(/book/[^"]+)"[^>]*>', r.text):
        pass

# 2. Fandom ru
ru = "https://lordofthemysteries.fandom.com/ru/api.php"
for q in ["Светоносный", "Повелитель тайн 6 том", "Том 6", "Клейн Мороти"]:
    r = get("fandom_ru_search " + q, ru, {"action": "query", "list": "search", "srsearch": q, "format": "json", "srlimit": "5"}, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        try:
            log("   ", [x["title"] for x in r.json()["query"]["search"]])
        except Exception as e:  # noqa: BLE001
            log("   err", e, r.text[:120])

r = get("fandom_ru_page", ru, {"action": "parse", "page": "Повелитель Тайн (Роман)", "prop": "text", "format": "json", "redirects": "1"}, headers={"User-Agent": "tg-ai-bot/1.0"})
if r is not None and r.status_code == 200:
    try:
        html = r.json()["parse"]["text"]["*"]
        s = BeautifulSoup(html, "lxml")
        log("   links:", [(a.get_text(" ", strip=True)[:40], a.get("title", "")[:40]) for a in s.find_all("a")[:40] if a.get("title")])
        log("   text:", clean(s.get_text(" ", strip=True), 1200))
    except Exception as e:  # noqa: BLE001
        log("   err", e, r.text[:150])

# 3. Fandom unified search API
for name, url, params in [
    ("fandom_unified1", "https://community.fandom.com/api/v1/Search/List", {"query": "Lord of the Mysteries Volume 6", "limit": 5}),
    ("fandom_unified2", "https://services.fandom.com/unified-search/page-search", {"query": "Lord of the Mysteries Volume 6", "limit": 5}),
]:
    r = get(name, url, params, headers={"User-Agent": "tg-ai-bot/1.0"})
    if r is not None and r.status_code == 200:
        log("   ", r.text[:400])

# 4. Jina Bing variants
Q = "Повелитель тайн 6 том краткое содержание"
for name, params in [
    ("jina_bing_ru_mkt", {"q": Q, "mkt": "ru-RU"}),
    ("jina_bing_ru_setlang", {"q": Q, "setlang": "ru", "cc": "RU"}),
    ("jina_bing_ru_en", {"q": "Lord of the Mysteries volume 6 Lightseeker summary"}),
    ("jina_bing_translit", {"q": "Повелитель тайн том 6 светоносный"}),
]:
    url = "https://r.jina.ai/https://www.bing.com/search?" + up.urlencode(params)
    r = get(name, url, headers={"User-Agent": UA}, timeout=45)
    if r is not None:
        t = r.text
        heads = re.findall(r"##+ \[([^\]]{3,100})\]\(", t)
        log("   hits:", t.count("Повелител") + t.count("Mysteries") + t.count("Lightseeker"), "| heads:", [clean(h, 60) for h in heads[:6]])
        idx = t.find("Markdown Content:")
        log("   body:", clean(t[idx:idx + 700], 600))

# 5. Google translate free endpoint
tr = get("translate", "https://translate.googleapis.com/translate_a/single", {"client": "gtx", "sl": "en", "tl": "ru", "dt": "t", "q": "Light is the meaning to everything. Amon had captured Klein and was trying to entice him."}, headers={"User-Agent": UA})
if tr is not None and tr.status_code == 200:
    try:
        log("   translated:", tr.json()[0][0][0][:200])
    except Exception as e:  # noqa: BLE001
        log("   err", e, tr.text[:200])

# 6. Pollinations answer with fandom context
ctx = ("Volume 6: Lightseeker is the sixth volume of the Lord of Mysteries series. "
       "Synopsis: Amon had captured Klein and was trying to entice him with taking over his destiny. "
       "Along the way to the Forsaken Land of the Gods, Klein found out that Amon's father, Ancient Sun God, was an Earthling like him. "
       "During Klein's attempts to escape Amon, they went to Chernobyl which made Klein realize that this world is Earth. "
       "After committing suicide, with the help of the Evernight Goddess, Klein looked back to before he transmigrated. "
       "The rest of the volume focuses on Klein's adventure in the Forsaken Land of the Gods until he entered the Giant King's Court and opened a path to the outside world. "
       "Meanwhile, the World War was intensifying before reaching a conclusion with a battle of Gods in Backlund.")
msg = [{"role": "system", "content": "Ты — ИИ-ассистент. Ответь по-русски, кратко перескажи материал из результатов поиска. Не выдумывай."},
       {"role": "user", "content": f"Результаты поиска в интернете:\n{ctx}\n\nВопрос: сделай краткий пересказ повелителя тайн 6 тома"}]
t0 = time.time()
try:
    rr = httpx.post("https://text.pollinations.ai/openai/chat/completions", json={"model": "openai-fast", "messages": msg, "max_tokens": 500}, headers={**H, "Content-Type": "application/json"}, timeout=120)
    log(f"[poll_answer] HTTP {rr.status_code} t={time.time()-t0:.1f}s")
    if rr.status_code == 200:
        log(rr.json()["choices"][0]["message"]["content"])
    else:
        log(rr.text[:400])
except Exception as e:  # noqa: BLE001
    log("poll_answer ERR", repr(e))

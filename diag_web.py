"""Диагностика доступа к поисковикам и ИИ из GitHub Actions."""
import json
import sys
import time
import urllib.parse as up

import httpx
from bs4 import BeautifulSoup

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
H = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7"}
Q = "Повелитель тайн 6 том краткое содержание"
QE = "Lord of the Mysteries volume 6 summary"


def log(*a):
    print(*a, flush=True)


def get(name, url, params=None, headers=None, timeout=15, method="GET", data=None):
    t0 = time.time()
    try:
        kw = dict(params=params, headers=headers or H, timeout=timeout, follow_redirects=True)
        if method == "POST":
            r = httpx.post(url, data=data, **kw)
        else:
            r = httpx.get(url, **kw)
        log(f"[{name}] HTTP {r.status_code} len={len(r.content)} ct={r.headers.get('content-type','')[:35]} t={time.time()-t0:.1f}s")
        return r
    except Exception as e:  # noqa: BLE001
        log(f"[{name}] ERR {type(e).__name__}: {str(e)[:120]}")
        return None


def bing_parse(html_text):
    s = BeautifulSoup(html_text, "lxml")
    out = []
    for li in s.select("li.b_algo")[:4]:
        a = li.select_one("h2 a")
        sn = li.select_one(".b_caption p") or li.select_one(".b_snippet")
        out.append((a.get_text(" ", strip=True)[:70] if a else None,
                    (sn.get_text(" ", strip=True)[:120] if sn else "")))
    return out


log("=== SEARCH ENGINES ===")
r = get("bing_html", "https://www.bing.com/search", {"q": Q})
if r is not None and r.status_code == 200:
    log("  topic hits:", r.text.count("Повелител"), "| results:", bing_parse(r.text))

r = get("bing_en", "https://www.bing.com/search", {"q": QE})
if r is not None and r.status_code == 200:
    log("  topic hits:", r.text.count("Mysteries"), "| results:", bing_parse(r.text))

r = get("bing_rss", "https://www.bing.com/search", {"q": Q, "format": "rss"})
if r is not None and r.status_code == 200:
    s = BeautifulSoup(r.text, "xml")
    log("  rss items:", [(it.title.get_text()[:60] if it.title else "", (it.description.get_text()[:90] if it.description else "")) for it in s.find_all("item")[:4]])

r = get("ddg_html", "https://html.duckduckgo.com/html/", timeout=20, method="POST", data={"q": Q})
if r is not None:
    s = BeautifulSoup(r.text, "lxml")
    links = s.select("a.result__a")[:4]
    log("  ddg results:", [a.get_text(" ", strip=True)[:70] for a in links], "| captcha:", "challenge" in r.text.lower() or "anomaly" in r.text.lower())

r = get("google", "https://www.google.com/search", {"q": Q, "hl": "ru", "num": 10})
if r is not None:
    log("  google topic hits:", r.text.count("Повелител"), "| h3:", len(BeautifulSoup(r.text, "lxml").find_all("h3")))

for inst in ["https://priv.au", "https://searx.tiekoetter.com", "https://paulgo.io", "https://search.rhscz.eu", "https://searx.be", "https://search.inetol.net", "https://opnxng.com", "https://searxng.site", "https://baresearch.org", "https://searx.work", "https://search.sapti.me", "https://searx.namejeff.xyz", "https://searx.oloke.xyz", "https://search.hbubli.cc"]:
    r = get("searx " + inst, inst + "/search", {"q": Q}, timeout=8)
    if r is not None and r.status_code == 200:
        s = BeautifulSoup(r.text, "lxml")
        arts = s.select("article.result")
        log("  results:", len(arts), "|", [(a.select_one("h3").get_text(" ", strip=True)[:60] if a.select_one("h3") else "") for a in arts[:3]], "|", s.title.get_text()[:40] if s.title else None)

for name, url, params in [
    ("marginalia", "https://search.marginalia.nu/search", {"query": Q}),
    ("mojeek", "https://www.mojeek.com/search", {"q": Q}),
    ("yahoo", "https://search.yahoo.com/search", {"p": Q}),
    ("brave", "https://search.brave.com/search", {"q": Q}),
    ("ecosia", "https://www.ecosia.org/search", {"q": Q}),
]:
    r = get(name, url, params, timeout=12)
    if r is not None and r.status_code == 200:
        log("  topic hits:", r.text.count("Повелител"), "| title:", BeautifulSoup(r.text, "lxml").title.get_text()[:50] if BeautifulSoup(r.text, "lxml").title else None)

log("=== APIS ===")
r = get("wiki_en", "https://en.wikipedia.org/w/api.php", {"action": "query", "list": "search", "srsearch": QE, "format": "json", "srlimit": 3}, headers={"User-Agent": "tg-ai-bot/1.0"})
if r is not None and r.status_code == 200:
    log("  wiki_en:", [x["title"] for x in r.json()["query"]["search"]])

r = get("wiki_ru", "https://ru.wikipedia.org/w/api.php", {"action": "query", "list": "search", "srsearch": "Повелитель тайн", "format": "json", "srlimit": 3}, headers={"User-Agent": "tg-ai-bot/1.0"})
if r is not None and r.status_code == 200:
    log("  wiki_ru:", [x["title"] for x in r.json()["query"]["search"]])

r = get("fandom_lotm", "https://lordofthemysteries.fandom.com/api.php", {"action": "query", "list": "search", "srsearch": "Volume 6", "format": "json", "srlimit": 5}, headers={"User-Agent": "tg-ai-bot/1.0"})
if r is not None and r.status_code == 200:
    try:
        log("  fandom:", [x["title"] for x in r.json()["query"]["search"]])
    except Exception as e:  # noqa: BLE001
        log("  fandom not json:", e)

r = get("gbooks", "https://www.googleapis.com/books/v1/volumes", {"q": "Повелитель тайн том 6", "maxResults": 5})
if r is not None and r.status_code == 200:
    d = r.json()
    log("  gbooks total:", d.get("totalItems"))
    for it in (d.get("items") or [])[:4]:
        v = it["volumeInfo"]
        log("   *", v.get("title"), "|", v.get("authors"), "|", (v.get("description") or "")[:150].replace("\n", " "))

log("=== JINA READER ===")
for name, target in [
    ("jina_example", "https://example.com"),
    ("jina_fandom", "https://lordofthemysteries.fandom.com/wiki/Volume_6"),
    ("jina_bing", "https://www.bing.com/search?q=" + up.quote(Q)),
]:
    r = get(name, "https://r.jina.ai/" + target, headers={"User-Agent": UA}, timeout=45)
    if r is not None:
        log("  body:", r.text[:400].replace("\n", " | "))

log("=== POLLINATIONS ===")
r = get("poll_models", "https://text.pollinations.ai/models")
if r is not None and r.status_code == 200:
    try:
        log("  models:", [(m.get("name"), "tools=" + str(m.get("tools"))) for m in r.json()])
    except Exception as e:  # noqa: BLE001
        log("  models parse err:", e, r.text[:200])

def poll_chat(payload, label):
    t0 = time.time()
    try:
        rr = httpx.post("https://text.pollinations.ai/openai/chat/completions", json=payload, headers={**H, "Content-Type": "application/json"}, timeout=120)
        log(f"[{label}] HTTP {rr.status_code} t={time.time()-t0:.1f}s body={rr.text[:900]}")
        return rr
    except Exception as e:  # noqa: BLE001
        log(f"[{label}] ERR {e!r}")
        return None

poll_chat({"model": "openai-fast", "messages": [{"role": "user", "content": "Ответь одним предложением: кто такой Клейн Мороти?"}], "max_tokens": 120}, "plain_knowledge")

tools = [{
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Поиск в интернете по запросу",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "поисковый запрос"}}, "required": ["query"]},
    },
}]
poll_chat({"model": "openai-fast", "messages": [{"role": "user", "content": "Найди в интернете краткое содержание 6 тома «Повелитель тайн» и перескажи."}], "tools": tools, "tool_choice": "auto", "max_tokens": 200}, "tool_call_test")

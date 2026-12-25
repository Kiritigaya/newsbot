"""Веб-поиск и чтение страниц для ИИ-ассистента (без API-ключей).

Источники:
  * Tavily Search API — если задан TAVILY_API_KEY (бесплатный ключ, 1000 запросов/мес);
  * Wikipedia API (ru/en) — поиск и extracts;
  * Fandom MediaWiki API — для известных франшиз (сейчас «Повелитель тайн» / Lord of Mysteries);
  * прямые ссылки из сообщения (httpx + BeautifulSoup, fallback — Jina Reader);
  * перевод найденного на русский — translate.googleapis.com (бесплатно, без ключа).

Всё асинхронное, с короткими таймаутами; ошибки не пробрасываются наружу.
"""
import logging
import os
import re

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger("web_tools")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}
WIKI_UA = {"User-Agent": "tg-ai-bot/1.0 (personal Telegram assistant)"}
TIMEOUT = httpx.Timeout(15.0, connect=6.0)
TAVILY_KEY = os.environ.get("TAVILY_API_KEY", "").strip()

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+")
SMALLTALK_RE = re.compile(
    r"^(привет(?:ик)?|здравствуй(?:те)?|хай|хеллоу|hello|hi|добрый (?:день|вечер)|доброе утро|доброй ночи|"
    r"спасибо(?: большое)?|благодарю|пока|до свидания|до встречи|как дела|как ты|как настроение|"
    r"ты кто|кто ты|что ты умеешь|что умеешь|чем ты можешь помочь|помощь|help|ок|окей|хорошо|понятно|"
    r"я вернусь|до завтра)[\s!,.?)…]*$",
    re.I,
)

_CLEAN_PATTERNS = [
    r"используй(?:те)?\s+(?:поиск\s+в\s+)?интернет\w*",
    r"поищи(?:те)?(?:\s+в\s+интернете)?",
    r"поиск\s+в\s+интернете",
    r"найди(?:те)?(?:\s+в\s+интернете)?",
    r"загугли(?:те)?",
    r"погугли(?:те)?",
    r"проверь(?:те)?(?:\s+в\s+интернете)?",
    r"узнай(?:те)?(?:\s+в\s+интернете)?",
    r"сделай(?:те)?\s+(?:мне\s+)?(?:краткий\s+|краткое\s+)?(?:пересказ|содержание|обзор|выжимку|конспект)",
    r"краткий\s+пересказ",
    r"краткое\s+содержание",
    r"перескажи(?:те)?(?:\s+кратко)?",
    r"расскажи(?:те)?(?:\s+кратко|\s+подробно)?",
    r"что\s+такое",
    r"кто\s+(?:такой|такая|такие)",
    r"что\s+значит",
    r"подскажи(?:те)?",
    r"можешь\s+рассказать",
    r"хочу\s+узнать",
    r"в\s+интернете",
    r"из\s+интернета",
    r"пожалуйста",
    r"по\s+русски",
]
_CLEAN_RE = re.compile("|".join(f"(?:{p})" for p in _CLEAN_PATTERNS), re.I)

# Франшизы, у которых есть удобная Fandom-вики (домен + английское название).
FANDOM_WIKIS = [
    {
        "pattern": re.compile(
            r"(повелител\w*\s+тайн|лорд\s+тайн|lord\s+of\s+(?:the\s+)?mysteries|"
            r"круг\s+неизбежност|circle\s+of\s+inevitability|клейн\s+моретт|klein\s+moretti)",
            re.I,
        ),
        "domain": "lordofthemysteries.fandom.com",
        "en_title": "Lord of the Mysteries",
        "en_lang": None,
        "ru_lang": "ru",
        "ru_page": "Повелитель Тайн (Роман)",
    },
]


# ---------------- Вспомогательные функции ----------------
def _norm(text: str) -> str:
    text = re.sub(r"[ \t\r\f\v]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def has_cyrillic(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    cyr = sum(1 for c in letters if "\u0400" <= c <= "\u04ff")
    return cyr / len(letters) > 0.3


def detect_lang(text: str) -> str:
    return "ru" if has_cyrillic(text) else "en"


def clean_query(text: str) -> str:
    q = URL_RE.sub(" ", text or "")
    q = _CLEAN_RE.sub(" ", q)
    q = re.sub(r"\s+", " ", q).strip(" ,.!?:;—-")
    q = re.sub(r"^(?:и|а|ну|же|да|вот|потом|ещё|еще)\s+", "", q, flags=re.I).strip()
    return q


def _extract_volume(text: str) -> int | None:
    m = re.search(
        r"(?:том|тома|томе|томов|книга|книги|книге|volume|vol\.?|book)\s*[№#]?\s*(\d+)",
        text,
        re.I,
    )
    if not m:
        m = re.search(
            r"\b(\d+)\s*(?:-?й\s+)?(?:том|тома|томе|томов|книга|книги|книге|volume|book)\b",
            text,
            re.I,
        )
    if m:
        try:
            n = int(m.group(1))
            if 1 <= n <= 100:
                return n
        except ValueError:
            pass
    return None


def _split_text(text: str, limit: int) -> list[str]:
    parts: list[str] = []
    cur = ""
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
        if not sent:
            continue
        if len(cur) + len(sent) + 1 > limit and cur:
            parts.append(cur.strip())
            cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur.strip())
    return parts


def _html_to_text(html_text: str, limit: int = 2600) -> str:
    soup = BeautifulSoup(html_text, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "iframe", "nav", "footer", "header", "form", "aside"]):
        tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    text = _norm(root.get_text("\n", strip=True))
    return text[:limit]


async def translate(client: httpx.AsyncClient, text: str, source: str = "auto", target: str = "ru") -> str:
    """Бесплатный перевод через translate.googleapis.com. При ошибке возвращает исходный текст."""
    text = (text or "").strip()
    if not text:
        return ""
    out: list[str] = []
    for chunk in _split_text(text, 1200)[:4]:
        try:
            r = await client.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": chunk},
                timeout=httpx.Timeout(12.0, connect=5.0),
            )
            if r.status_code != 200:
                return text
            data = r.json()
            out.append("".join(seg[0] for seg in (data[0] or []) if seg and seg[0]))
        except Exception as e:  # noqa: BLE001
            log.debug("translate error: %s", e)
            return text
    return "".join(out).strip() or text


async def _tavily_search(client: httpx.AsyncClient, query: str, max_results: int = 5) -> list[dict]:
    if not TAVILY_KEY:
        return []
    try:
        r = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": TAVILY_KEY,
                "query": query,
                "max_results": max_results,
                "search_depth": "basic",
                "include_answer": False,
            },
            timeout=httpx.Timeout(25.0, connect=8.0),
        )
        if r.status_code != 200:
            log.warning("Tavily HTTP %s: %s", r.status_code, r.text[:150])
            return []
        return list(r.json().get("results") or [])[:max_results]
    except Exception as e:  # noqa: BLE001
        log.warning("Tavily error: %s", e)
        return []


# ---------------- Чтение ссылок ----------------
async def fetch_url(client: httpx.AsyncClient, url: str) -> str:
    """Текст страницы по URL: напрямую, при неудаче — через Jina Reader."""
    if not url.lower().startswith(("http://", "https://")):
        return ""
    try:
        r = await client.get(url, timeout=httpx.Timeout(12.0, connect=5.0))
        ct = r.headers.get("content-type", "").lower()
        if r.status_code == 200:
            if "html" in ct:
                text = _html_to_text(r.text)
                if len(text) > 120:
                    return text
            elif any(k in ct for k in ("text/", "json", "xml")):
                text = _norm(r.text)
                if len(text) > 60:
                    return text[:2600]
    except Exception as e:  # noqa: BLE001
        log.debug("direct fetch %s failed: %s", url, e)
    try:
        r = await client.get("https://r.jina.ai/" + url, timeout=httpx.Timeout(25.0, connect=6.0))
        if r.status_code == 200 and len(r.text) > 100:
            t = r.text
            idx = t.find("Markdown Content:")
            if idx >= 0:
                t = t[idx + len("Markdown Content:"):]
            t = _norm(t)
            if len(t) > 80:
                return t[:2600]
    except Exception as e:  # noqa: BLE001
        log.debug("jina fetch %s failed: %s", url, e)
    return ""


# ---------------- Wikipedia ----------------
def _stem(word: str) -> str:
    w = word.lower().replace("ё", "е")
    return w[:5] if len(w) > 6 else w


def _relevant(query: str, text: str) -> bool:
    qwords = [w for w in re.findall(r"[\w]+", query.lower()) if len(w) >= 4]
    if not qwords:
        return False
    stems = {_stem(w) for w in qwords if len(_stem(w)) >= 4}
    if not stems:
        return False
    low = text.lower().replace("ё", "е")
    hits = sum(1 for s in stems if s in low)
    if len(stems) <= 2:
        return hits >= max(1, len(stems) // 2 + len(stems) % 2)
    return hits >= 2


async def _wiki_search(client: httpx.AsyncClient, lang: str, query: str, limit: int = 4) -> list[tuple[str, str]]:
    try:
        r = await client.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": limit,
            },
            headers=WIKI_UA,
            timeout=httpx.Timeout(10.0, connect=5.0),
        )
        if r.status_code != 200:
            return []
        return [(x.get("title", ""), x.get("snippet", "")) for x in r.json().get("query", {}).get("search", [])]
    except Exception as e:  # noqa: BLE001
        log.debug("wiki search %s error: %s", lang, e)
        return []


async def _wiki_extract(client: httpx.AsyncClient, lang: str, title: str, limit: int = 2200) -> str:
    try:
        r = await client.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "prop": "extracts",
                "explaintext": "1",
                "titles": title,
                "format": "json",
                "redirects": "1",
            },
            headers=WIKI_UA,
            timeout=httpx.Timeout(12.0, connect=5.0),
        )
        if r.status_code != 200:
            return ""
        pages = r.json().get("query", {}).get("pages", {})
        for page in pages.values():
            ex = _norm(page.get("extract", ""))
            if ex:
                return ex[:limit]
    except Exception as e:  # noqa: BLE001
        log.debug("wiki extract error: %s", e)
    return ""


async def _wikipedia_context(client: httpx.AsyncClient, query: str, lang: str) -> list[str]:
    chunks: list[str] = []
    if not query or len(query) < 3:
        return chunks
    if lang == "ru":
        hits = await _wiki_search(client, "ru", query)
        for title, snippet in hits[:2]:
            if not _relevant(query, title + " " + snippet):
                continue
            ex = await _wiki_extract(client, "ru", title, 1400)
            if ex:
                chunks.append(f"[Википедия — {title}]\n{ex}")
                break
        en_query = await translate(client, query, "ru", "en") if has_cyrillic(query) else query
        hits = await _wiki_search(client, "en", en_query)
        for title, snippet in hits[:2]:
            if not _relevant(en_query, title + " " + snippet):
                continue
            ex = await _wiki_extract(client, "en", title, 1600)
            if ex:
                ex_ru = await translate(client, ex, "en", "ru")
                chunks.append(f"[Wikipedia — {title}]\n{ex_ru[:1600]}")
                break
    else:
        hits = await _wiki_search(client, "en", query)
        for title, snippet in hits[:2]:
            if not _relevant(query, title + " " + snippet):
                continue
            ex = await _wiki_extract(client, "en", title, 1800)
            if ex:
                chunks.append(f"[Wikipedia — {title}]\n{ex}")
                break
    return chunks


# ---------------- Fandom ----------------
async def _fandom_api(client: httpx.AsyncClient, domain: str, lang: str | None, params: dict) -> dict:
    path = f"/{lang}/api.php" if lang else "/api.php"
    r = await client.get(f"https://{domain}{path}", params=params, headers=WIKI_UA, timeout=httpx.Timeout(12.0, connect=5.0))
    r.raise_for_status()
    return r.json()


async def _fandom_search(client: httpx.AsyncClient, domain: str, lang: str | None, query: str, limit: int = 5) -> list[str]:
    try:
        data = await _fandom_api(
            client, domain, lang,
            {"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": limit},
        )
        return [x.get("title", "") for x in data.get("query", {}).get("search", []) if x.get("title")]
    except Exception as e:  # noqa: BLE001
        log.debug("fandom search (%s) error: %s", domain, e)
        return []


async def _fandom_page(client: httpx.AsyncClient, domain: str, lang: str | None, title: str) -> dict | None:
    try:
        data = await _fandom_api(
            client, domain, lang,
            {
                "action": "parse", "page": title, "prop": "text", "format": "json",
                "redirects": "1", "disablelimitreport": "1", "disableeditsection": "1",
            },
        )
    except Exception as e:  # noqa: BLE001
        log.debug("fandom page %s error: %s", title, e)
        return None
    if "error" in data:
        return None
    html = (data.get("parse") or {}).get("text", {}).get("*", "")
    if not html:
        return None
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "sup", "table"]):
        tag.decompose()
    root = soup.select_one(".mw-parser-output") or soup
    sections: dict[str, str] = {}
    for h in root.find_all(["h2", "h3"]):
        name = h.get_text(" ", strip=True).strip("[] ")
        buf: list[str] = []
        for sib in h.find_next_siblings():
            if sib.name in ("h2", "h3"):
                break
            buf.append(sib.get_text(" ", strip=True))
        txt = _norm(" ".join(buf))
        if name and txt and name not in sections:
            sections[name] = txt
    return {"title": title, "full": _norm(root.get_text("\n", strip=True)), "sections": sections}


def _pick_section(sections: dict[str, str], names: tuple[str, ...]) -> str:
    for k, v in sections.items():
        kl = k.lower()
        if any(n in kl for n in names):
            return v
    return ""


async def _fandom_context(client: httpx.AsyncClient, cfg: dict, user_text: str, lang: str) -> list[str]:
    domain = cfg["domain"]
    en_title = cfg["en_title"]
    en_lang = cfg.get("en_lang")
    ru_lang = cfg.get("ru_lang")
    volume = _extract_volume(user_text)
    chunks: list[str] = []

    if volume:
        titles = await _fandom_search(client, domain, en_lang, f"Volume {volume} {en_title}", limit=6)
        cands = [t for t in titles if re.match(rf"Volume\s+{volume}\b", t, re.I)][:4]
        # если поиск с названием не дал результатов — ищем просто "Volume N"
        if not cands:
            titles = await _fandom_search(client, domain, en_lang, f"Volume {volume}", limit=6)
            cands = [t for t in titles if re.match(rf"Volume\s+{volume}\b", t, re.I)][:4]
        best: tuple[int, dict] | None = None
        for t in cands:
            page = await _fandom_page(client, domain, en_lang, t)
            if not page:
                continue
            full_l = page["full"].lower()
            sec_names = {k.lower() for k in page["sections"]}
            score = 0
            if en_title.lower() in full_l:
                score += 5
            if any(n in sec_names for n in ("synopsis", "plot", "сюжет")):
                score += 3
            if f"{en_title.lower()}" in t.lower():
                score += 2
            if "circle of inevitability" in t.lower():
                score -= 4
            if "circle of inevitability" in full_l and en_title.lower() not in full_l:
                score -= 5
            if best is None or score > best[0]:
                best = (score, page)
            if score >= 8:
                break
        if best and best[0] > 0:
            page = best[1]
            syn = _pick_section(page["sections"], ("synopsis", "plot", "сюжет"))
            meaning = _pick_section(page["sections"], ("title meaning",))
            body = syn or page["full"]
            if lang == "ru":
                body = await translate(client, body[:1800], "en", "ru")
                if meaning:
                    meaning = await translate(client, meaning[:500], "en", "ru")
            parts = []
            if meaning:
                parts.append(f"Смысл названия: {meaning[:450]}")
            parts.append(f"Краткое содержание: {body[:1700]}")
            chunks.append(f"[{en_title} — {page['title']} (фан-вики, т. {volume})]\n" + "\n".join(parts))
        # русскоязычная страница романа: название тома и краткое описание раздела
        ru_page_title = cfg.get("ru_page")
        if ru_lang and ru_page_title and lang == "ru":
            ru_page = await _fandom_page(client, domain, ru_lang, ru_page_title)
            if ru_page:
                for name, txt in ru_page["sections"].items():
                    nl = name.lower()
                    if re.match(rf"том\s+{volume}\b", nl) or re.match(rf"\d+(?:\.\d+)?\s*том\s+{volume}\b", nl):
                        chunks.append(f"[Повелитель тайн — {name}]\n{_norm(txt)[:700]}")
                        break
    else:
        # общий запрос по франшизе: ищем в ru/en вики
        q = clean_query(user_text) or user_text
        for wlang, wq in ((ru_lang, q), (en_lang, await translate(client, q, "ru", "en") if has_cyrillic(q) else q)):
            if wq and len(wq) >= 3:
                titles = await _fandom_search(client, domain, wlang, wq, limit=4)
                for t in titles[:2]:
                    page = await _fandom_page(client, domain, wlang, t)
                    if not page:
                        continue
                    txt = _pick_section(page["sections"], ("synopsis", "plot", "сюжет")) or page["full"]
                    txt = txt[:1300]
                    if lang == "ru" and wlang is None:
                        txt = await translate(client, txt, "en", "ru")
                    chunks.append(f"[{en_title} — {t} (фан-вики)]\n{txt}")
                    break
            if chunks:
                break
    return chunks


# ---------------- Главная точка входа ----------------
async def build_web_context(user_text: str, lang: str | None = None) -> str:
    """Собирает текст из интернета по запросу пользователя. Возвращает '' если ничего не найдено."""
    user_text = (user_text or "").strip()
    if not user_text:
        return ""
    lang = lang or detect_lang(user_text)
    chunks: list[str] = []

    async with httpx.AsyncClient(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        # 1. Ссылки из сообщения
        for url in URL_RE.findall(user_text)[:2]:
            text = await fetch_url(client, url)
            if text:
                if lang == "ru" and not has_cyrillic(text[:400]):
                    text = await translate(client, text, "auto", "ru")
                chunks.append(f"[Ссылка: {url}]\n{text[:2000]}")

        # 2. Поиск по тексту
        smalltalk = bool(SMALLTALK_RE.match(user_text))
        query = clean_query(user_text)
        if query and len(query) >= 3 and not smalltalk:
            # 2.1 Tavily (если есть ключ) — полноценный веб-поиск
            tav = await _tavily_search(client, user_text if len(user_text) < 300 else query)
            if tav:
                for item in tav[:5]:
                    title = _norm(str(item.get("title", "")))
                    content = _norm(str(item.get("content", "")))
                    url = str(item.get("url", ""))
                    if not content:
                        continue
                    if lang == "ru" and not has_cyrillic(content[:200]):
                        content = await translate(client, content[:900], "auto", "ru")
                    chunks.append(f"[{title}]\n{content[:900]}\nИсточник: {url}")

            # 2.2 Fandom (известные франшизы)
            for cfg in FANDOM_WIKIS:
                if cfg["pattern"].search(user_text) or cfg["pattern"].search(query):
                    try:
                        chunks.extend(await _fandom_context(client, cfg, user_text, lang))
                    except Exception as e:  # noqa: BLE001
                        log.warning("Fandom error: %s", e)
                    break

            # 2.3 Wikipedia
            try:
                chunks.extend(await _wikipedia_context(client, query, lang))
            except Exception as e:  # noqa: BLE001
                log.warning("Wikipedia error: %s", e)

    # убираем дубликаты и ограничиваем общий размер
    seen: set[str] = set()
    uniq: list[str] = []
    for c in chunks:
        key = c[:120]
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    result = "\n\n".join(uniq).strip()
    if len(result) > 5000:
        result = result[:5000].rsplit("\n", 1)[0]
    return result

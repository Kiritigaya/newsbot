"""Новостной Telegram-бот: RSS, перевод, дайджесты, панель настроек.

Основные команды: /start /help /news /day /week /digest /status /stats
Источники: /sources /addsource /delsource /testsource
Фильтры: /important /keywords /blockwords /maxage /interval /autopilot /translate /settings
Избранное: /save /saved /unsave
"""
import asyncio
import html
import json
import logging
import os
import re
import sys
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import feedparser
import requests
from deep_translator import GoogleTranslator, MyMemoryTranslator
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

AI_DIR = Path(__file__).resolve().parent / "ai_assistant"
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))
import ai_core  # noqa: E402
import secretary_core  # noqa: E402

BOT_TOKEN = os.environ["BOT_TOKEN"]
MAX_PER_FEED = 3
TRANSLATE_EMAIL = os.environ.get("TRANSLATE_EMAIL", "")
DEFAULT_FEEDS = {
    "BBC World": "https://feeds.bbci.co.uk/news/world/rss.xml",
    "BBC Русская служба": "https://feeds.bbci.co.uk/russian/rss.xml",
    "DW Русский": "https://rss.dw.com/rdf/rss-ru-all",
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "The Guardian World": "https://www.theguardian.com/world/rss",
}
DEFAULT_SETTINGS = {
    "sources": DEFAULT_FEEDS,
    "keywords": [],
    "blocked": [],
    # По умолчанию оставляем только важные темы (политика, войны, экономика,
    # технологии, катастрофы). Выключить: /important off
    "important_only": True,
    # Новости старше этого числа часов в рассылку не попадают (0 = без ограничения)
    "max_age_hours": int(os.environ.get("MAX_AGE_HOURS", "48")),
    "interval_min": int(os.environ.get("INTERVAL_MIN", "30")),
    "autopilot": True,
    "translate": True,
    "weather": {"city": "Красноярск", "lat": 56.0106, "lon": 92.8526, "alerts": True},
}
WEATHER_TZ = ZoneInfo(os.environ.get("WEATHER_TZ", "Asia/Krasnoyarsk"))
WMO = {
    0: "ясно ☀️", 1: "преимущественно ясно 🌤", 2: "переменная облачность ⛅",
    3: "пасмурно ☁️", 45: "туман 🌫", 48: "изморозь 🌫",
    51: "лёгкая морось", 53: "морось", 55: "сильная морось",
    56: "ледяная морось", 57: "ледяная морось",
    61: "небольшой дождь 🌦", 63: "дождь 🌧", 65: "сильный дождь 🌧",
    66: "ледяной дождь", 67: "ледяной дождь",
    71: "небольшой снег 🌨", 73: "снег ❄️", 75: "сильный снег ❄️",
    77: "снежные зёрна", 80: "небольшие ливни", 81: "ливни", 82: "сильные ливни",
    85: "снегопад", 86: "сильный снегопад", 95: "гроза ⛈",
    96: "гроза с градом", 99: "гроза с градом",
}

DATA_DIR = Path(os.environ.get("DATA_DIR", "."))
DATA_DIR.mkdir(parents=True, exist_ok=True)
SEEN_FILE = DATA_DIR / "seen.json"
CHAT_ID_FILE = DATA_DIR / "chat_id.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
SEEN_TITLES_FILE = DATA_DIR / "seen_titles.json"
SAVED_FILE = DATA_DIR / "saved.json"
STATS_FILE = DATA_DIR / "stats.json"
START_TIME = datetime.now(timezone.utc)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("newsbot")


# ---------------- Состояние ----------------
def load_json(path, default):
    if path.exists():
        try:
            return json.loads(path.read_text("utf-8"))
        except (ValueError, json.JSONDecodeError):
            pass
    return json.loads(json.dumps(default))


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")


def settings() -> dict:
    s = load_json(SETTINGS_FILE, DEFAULT_SETTINGS)
    for key, value in DEFAULT_SETTINGS.items():
        s.setdefault(key, value)
    return s


def load_seen() -> list[str]:
    """Список ID в порядке добавления (старые → новые)."""
    data = load_json(SEEN_FILE, [])
    return data if isinstance(data, list) else list(data)


def save_seen(items: list[str]) -> None:
    """Сохраняем хронологически, обрезая только самые старые записи."""
    save_json(SEEN_FILE, items[-5000:])


def load_seen_titles() -> list[str]:
    if SEEN_TITLES_FILE.exists():
        data = load_json(SEEN_TITLES_FILE, [])
        return data if isinstance(data, list) else []
    # Миграция со старой версии: в seen.json заголовки были перемешаны с ID
    old = load_json(SEEN_FILE, [])
    if isinstance(old, list):
        return [x for x in old if isinstance(x, str) and "http" not in x and " " in x][-2000:]
    return []


def save_seen_titles(items: list[str]) -> None:
    save_json(SEEN_TITLES_FILE, items[-2000:])


def get_chat_id() -> int:
    env_id = int(os.environ.get("CHAT_ID", "0") or 0)
    if env_id:
        return env_id
    try:
        return int(load_json(CHAT_ID_FILE, 0))
    except (ValueError, TypeError):
        return 0


def set_chat_id(chat_id: int) -> None:
    save_json(CHAT_ID_FILE, chat_id)


def record_stat(key: str, value: int = 1) -> None:
    stats = load_json(STATS_FILE, {})
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    day = stats.setdefault(today, {})
    day[key] = day.get(key, 0) + value
    if len(stats) > 60:
        for old in sorted(stats)[:-60]:
            stats.pop(old, None)
    save_json(STATS_FILE, stats)


def today_stats() -> dict:
    return load_json(STATS_FILE, {}).get(datetime.now(timezone.utc).strftime("%Y-%m-%d"), {})


def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def is_owner(update: Update) -> bool:
    owner = get_chat_id()
    return not owner or update.effective_chat.id == owner


# ---------------- Перевод ----------------
def needs_translation(text: str) -> bool:
    if not text:
        return False
    cyrillic = len(re.findall(r"[А-Яа-яЁё]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    return cyrillic <= latin


@lru_cache(maxsize=2000)
def translate_cached(text: str) -> str:
    if not needs_translation(text):
        return text
    for make in (
        lambda: GoogleTranslator(source="auto", target="ru"),
        lambda: MyMemoryTranslator(source="english", target="russian", email=TRANSLATE_EMAIL),
    ):
        try:
            result = make().translate(text)
            if result:
                return result
        except Exception as e:
            log.debug("Переводчик недоступен: %s", type(e).__name__)
    return text


async def translate_to_ru(text: str) -> str:
    if not settings()["translate"] or not text:
        return text
    return await asyncio.to_thread(translate_cached, text)


# ---------------- Ленты ----------------
def extract_media(entry) -> tuple[str | None, str | None]:
    for enc in entry.get("enclosures", []):
        t = enc.get("type", "")
        if t.startswith("video"):
            return "video", enc.get("href")
        if t.startswith("image"):
            return "photo", enc.get("href")
    for m in entry.get("media_content", []):
        if m.get("medium") == "video" or m.get("type", "").startswith("video"):
            return "video", m.get("url")
        if m.get("url"):
            return "photo", m["url"]
    for m in entry.get("media_thumbnail", []):
        if m.get("url"):
            return "photo", m["url"]
    img = re.search(r'<img[^>]+src="([^"]+)"', entry.get("summary", ""))
    if img:
        return "photo", img.group(1)
    return None, None


STOP_WORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "at", "by", "from",
    "is", "are", "was", "were", "be", "its", "his", "her", "their", "that", "this", "as",
    "в", "и", "на", "с", "по", "для", "от", "до", "за", "из", "к", "у", "о", "об", "а", "но",
    "что", "как", "это", "его", "ее", "был", "была", "были", "все", "нов", "뉴스",
}

# Строгий режим: новость должна касаться одной из важных тем.
IMPORTANT_TOPICS = (
    # политика и власть
    "политик", "правительств", "президент", "премьер", "парламент", "выбор", "голосован",
    "министр", "кабинет", "указ", "закон", "суд", "конституц", "санкц", "дипломат",
    "переговор", "саммит", "оон", "нато", "евросоюз", "госдум",
    "politics", "political", "government", "president", "prime minister", "parliament",
    "election", "minister", "cabinet", "legislation", "court", "sanction", "diplomat",
    "talks", "summit", "nato", "united nations", "policy", "vote", "lawmaker",
    # войны, конфликты, безопасность
    "войн", "воен", "арми", "удар", "атак", "ракет", "обстрел", "бомбардиров", "вторжен",
    "конфликт", "фронт", "развед", "террор", "захват", "заложник", "погиб", "убит",
    "war", "military", "strike", "attack", "missile", "troops", "invasion", "conflict",
    "ceasefire", "truce", "hostage", "terror", "killed", "casualt", "battle", "defence",
    "defense", "intelligence", "nuclear", "ядерн", "clash", "rally", "dead", "injured",
    "poison", "отравлен", "ранен", "detonat", "contaminat", "химич", "разлив",
    # экономика и финансы
    "экономик", "инфляц", "цены", "курс", "валют", "банк", "ставк", "безработ",
    "рынок", "акци", "бирж", "нефт", "экспорт", "импорт", "торговл", "пошлин",
    "тариф", "ввп", "крипт", "биткоин", "инвест", "бюджет", "долг",
    "econom", "inflation", "prices", "currency", "bank", "interest rate", "unemploy",
    "market", "stocks", "oil", "trade", "tariff", "gdp", "crypto", "bitcoin",
    "invest", "budget", "debt", "financial", "finance", "business",
    # технологии и наука
    "технолог", "интернет", "искусственный интеллект", "нейросет", "ии ", "чип",
    "полупроводник", "робот", "космос", "спутник", "кибер", "хакер", "утечк",
    "artificial intelligence", "chip", "semiconductor", "robot", "space",
    "satellite", "cyber", "hack", "data breach", "quantum", "tech", "startup", "launch",
    # катастрофы, климат, здоровье
    "землетрясен", "наводнен", "ураган", "пожар", "катастроф", "авари", "крушен",
    "взрыв", "эпидеми", "пандеми", "вирус", "вакцин", "болезн", "климат", "потеплен",
    "засух", "шторм", "загрязнен", "earthquake", "flood", "hurricane", "wildfire",
    "crash", "explosion", "pandemic", "virus", "vaccine", "climate", "drought",
    "storm", "pollution", "outbreak", "disease", "disaster", "wild fire",
    # право, коррупция, расследования
    "коррупц", "расследован", "протест", "демонстрац", "арест", "приговор",
    "права человека", "corruption", "investigation", "protest", "arrest", "verdict",
    "human rights", "whistleblower", "data leak", "leaked documents", "fraud",
    "demonstration", "lawsuit", "sued", "industrial accident",
)

# Явный мусор, который отсекается даже в строгом режиме.
JUNK_TOPICS = (
    "гороскоп", "промокод", "распродаж", "скидк", "купить", "рецепт", "спорт",
    "футбол", "теннис", "баскетбол", "олимпи", "знаменитост", "голливуд",
    "сериал", "кино", "фильм", "певиц", "певец", "актрис", "звезд",
    "horoscope", "promo code", "discount", "shopping", "football", "tennis",
    "basketball", "olympic", "celebrity", "hollywood", "movie", "recipe",
    "nba", "lakers", "spurs", "doncic", "championship", "premier league",
    "champions league", "asia cup", "cricket", "baseball", "ufc", "boxing",
    "golf", "formula 1", "lineups", "playoff", "tournament", "sport",
)


def title_tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-zа-яё0-9]+", (title or "").lower())
            if len(w) > 2 and w not in STOP_WORDS}


def title_key(title: str) -> str:
    return " ".join(sorted(title_tokens(title)))


def similar_to_recent(title: str, recent: list[str]) -> bool:
    """Jaccard + вхождение: ловит одну и ту же новость с разных лент."""
    words = title_tokens(title)
    if len(words) < 3:
        return False
    for old in recent[-800:]:
        old_words = set(str(old).split())
        if not old_words:
            continue
        inter = len(words & old_words)
        union = len(words | old_words)
        if inter / union >= 0.55 or inter / min(len(words), len(old_words)) >= 0.8:
            return True
    return False


def _raw_filter_text(title, summary="") -> str:
    return f"{clean(title)} {clean(summary)}".strip().lower()


async def _filter_text(title, summary="") -> str:
    """Сырой текст + перевод: фильтры должны работать и на лентах не на русском."""
    raw = _raw_filter_text(title, summary)
    if not raw:
        return ""
    try:
        translated = await asyncio.to_thread(translate_cached, raw[:500])
    except Exception as e:
        log.debug("Перевод для фильтра недоступен: %s", type(e).__name__)
        translated = ""
    return f"{raw}\n{translated.lower()}"


async def matches_keywords(entry, keywords: list[str]) -> bool:
    """Ключевые слова ищем в заголовке (сыром и переведённом)."""
    words = [w.strip().lower() for w in (keywords or []) if w and w.strip()]
    if not words:
        return True
    title = entry.get("title", "")
    raw = _raw_filter_text(title)
    if any(w in raw for w in words):
        return True
    full = await _filter_text(title)
    return any(w in full for w in words)


async def is_blocked(entry, blocked: list[str]) -> bool:
    """Стоп-слова проверяем и в заголовке, и в тексте, на всех языках."""
    words = [w.strip().lower() for w in (blocked or []) if w and w.strip()]
    if not words:
        return False
    title, summary = entry.get("title", ""), entry.get("summary", "")
    raw = _raw_filter_text(title, summary)
    if any(w in raw for w in words):
        return True
    full = await _filter_text(title, summary)
    return any(w in full for w in words)


async def is_important(entry, s: dict) -> bool:
    """Строгий режим: только важные темы, без спорта/развлечений/рекламы."""
    if not s.get("important_only", DEFAULT_SETTINGS["important_only"]):
        return True
    text = await _filter_text(entry.get("title", ""), entry.get("summary", ""))
    if not text:
        return False
    if any(j in text for j in JUNK_TOPICS):
        return False
    return any(t in text for t in IMPORTANT_TOPICS)


def is_fresh(entry, max_age_hours: int) -> bool:
    """Старые записи и записи без даты в рассылку не пускаем."""
    if not max_age_hours or max_age_hours <= 0:
        return True
    dt = entry_date(entry)
    if dt is None:
        return False
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=max_age_hours) <= dt <= now + timedelta(hours=2)


async def build_caption(source: str, entry) -> tuple[str, str]:
    title = clean(entry.get("title", ""))
    summary = clean(entry.get("summary", ""))
    if len(summary) > 500:
        summary = summary[:500].rsplit(" ", 1)[0] + "…"
    title = html.escape(await translate_to_ru(title))
    summary = html.escape(await translate_to_ru(summary))
    link = html.escape(entry.get("link", ""), quote=True)
    parts = [f"🌍 <b>{title}</b>"]
    if summary and summary != title:
        parts.append(summary)
    parts.append(f'<i>{html.escape(source)}</i> · <a href="{link}">читать</a>')
    return "\n\n".join(parts)[:1024], clean(entry.get("title", ""))


async def send_item(bot, chat_id: int, source: str, entry, context=None) -> None:
    caption, raw_title = await build_caption(source, entry)
    kind, url = extract_media(entry)
    markup = None
    if context is not None:
        token = str(abs(hash(entry.get("link") or raw_title)))[:10]
        context.bot_data.setdefault("news_items", {})[token] = {
            "title": raw_title, "source": source,
            "link": entry.get("link", ""),
            "date": datetime.now(timezone.utc).strftime("%d.%m %H:%M"),
        }
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("⭐ Сохранить", callback_data=f"save|{token}")]])
    try:
        if kind == "video" and url:
            await bot.send_video(chat_id, url, caption=caption, parse_mode="HTML", reply_markup=markup)
            return
        if kind == "photo" and url:
            await bot.send_photo(chat_id, url, caption=caption, parse_mode="HTML", reply_markup=markup)
            return
    except Exception as e:
        log.warning("Медиа недоступно (%s), отправляю текстом", e)
    await bot.send_message(chat_id, caption, parse_mode="HTML",
                           disable_web_page_preview=False, reply_markup=markup)


async def collect_news(bot, chat_id: int, seed_only: bool = False, context=None) -> int:
    s = settings()
    seen = load_seen()
    seen_set = set(seen)
    titles = load_seen_titles()
    new_uids: list[str] = []
    new_titles: list[str] = []
    sent = 0
    max_age = s.get("max_age_hours", DEFAULT_SETTINGS["max_age_hours"])

    for source, url in s["sources"].items():
        try:
            feed = await asyncio.to_thread(feedparser.parse, url)
        except Exception as e:
            log.error("Ошибка загрузки %s: %s", source, e)
            record_stat("feed_errors")
            continue
        if feed.bozo and not feed.entries:
            log.error("Лента недоступна %s: %s", source,
                      getattr(feed, "bozo_exception", "нет записей"))
            record_stat("feed_errors")
            continue
        fresh = []
        for entry in feed.entries:
            uid = entry.get("id") or entry.get("link")
            if not uid or uid in seen_set:
                continue

            title = entry.get("title", "")
            if not title:
                continue
            if not is_fresh(entry, max_age):
                continue
            if not await matches_keywords(entry, s["keywords"]):
                continue
            if await is_blocked(entry, s.get("blocked", [])):
                continue
            if not await is_important(entry, s):
                continue

            key = title_key(title)
            if similar_to_recent(title, titles + new_titles):
                continue

            # Помечаем как увиденное только после всех фильтров:
            # отсеянное не должно навсегда пропасть из-за смены настроек.
            seen_set.add(uid)
            new_uids.append(uid)
            if key:
                new_titles.append(key)
            fresh.append(entry)

        if seed_only:
            continue
        for entry in reversed(fresh[:MAX_PER_FEED]):
            await send_item(bot, chat_id, source, entry, context)
            sent += 1
            record_stat("sent")
            await asyncio.sleep(1.5)

    save_seen(seen + new_uids)
    save_seen_titles(titles + new_titles)
    if sent:
        save_json(DATA_DIR / "last_check.json", {"at": datetime.now(timezone.utc).isoformat(), "sent": sent})
    return sent


# ---------------- Дайджесты ----------------
def entry_date(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        tp = entry.get(key)
        if tp:
            try:
                return datetime(*tp[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                continue
    return None


async def collect_digest(hours: int) -> list[tuple[datetime, str, str, str]]:
    s = settings()
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    items: list[tuple[datetime, str, str, str]] = []
    used: list[str] = []
    for source, url in s["sources"].items():
        try:
            feed = await asyncio.to_thread(feedparser.parse, url)
        except Exception as e:
            log.error("Ошибка загрузки %s: %s", source, e)
            continue
        if feed.bozo and not feed.entries:
            log.error("Лента недоступна %s: %s", source,
                      getattr(feed, "bozo_exception", "нет записей"))
            continue
        for entry in feed.entries:
            dt = entry_date(entry)
            if dt is None or dt < cutoff:
                continue
            title = entry.get("title", "")
            if not await matches_keywords(entry, s["keywords"]):
                continue
            if await is_blocked(entry, s.get("blocked", [])):
                continue
            if not await is_important(entry, s):
                continue
            key = title_key(title)
            if not key or similar_to_recent(title, used):
                continue
            used.append(key)
            items.append((dt, source, clean(title), entry.get("link", "")))
    items = [(dt, src, await translate_to_ru(title), link) for dt, src, title, link in items]
    items.sort(reverse=True)
    return items


def build_digest_messages(items, label: str, max_len: int = 3900) -> list[str]:
    if not items:
        return []
    header = f"📰 <b>Новости за {label}</b>\n\n"
    messages, current = [], header
    for dt, source, title, link in items:
        line = f"• "
        if link:
            line += f'<a href="{html.escape(link, quote=True)}">{html.escape(title)}</a>'
        else:
            line += html.escape(title)
        line += f" — <i>{html.escape(source)}</i> ({dt.strftime('%d.%m %H:%M')})\n"
        if len(current) + len(line) > max_len:
            messages.append(current)
            current = line
        else:
            current += line
    if current.strip():
        messages.append(current)
    return messages


async def send_digest(update, context, hours: int, label: str) -> None:
    if not is_owner(update):
        return
    await update.message.reply_text(f"Собираю новости за {label}…")
    items = await collect_digest(hours)
    messages = build_digest_messages(items, label)
    if not messages:
        await update.message.reply_text(f"За {label} новостей не найдено.")
        return
    for message in messages:
        await update.message.reply_text(message, parse_mode="HTML", disable_web_page_preview=True)
        await asyncio.sleep(0.5)


# ---------------- Погода ----------------
def weather_data(lat: float, lon: float) -> dict | None:
    params = {
        "latitude": lat, "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
        "hourly": "temperature_2m,precipitation_probability,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max,sunrise,sunset",
        "timezone": os.environ.get("WEATHER_TZ", "Asia/Krasnoyarsk"), "forecast_days": 3,
    }
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=20)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        log.error("Open-Meteo: %s", e)
        return None


def weather_now_text(data: dict, city: str) -> str:
    c = data["current"]
    code = c["weather_code"]
    return (
        f"🌤 <b>Погода в {html.escape(city)}</b>\n\n"
        f"{WMO.get(code, 'неизвестно')}\n"
        f"🌡 {c['temperature_2m']}°C (ощущается {c['apparent_temperature']}°C)\n"
        f"💧 Влажность: {c['relative_humidity_2m']}%\n"
        f"💨 Ветер: {c['wind_speed_10m']} км/ч\n"
        f"🌧 Осадки: {c['precipitation']} мм\n"
        f"🕐 Обновлено: {html.escape(c['time'][-5:])}"
    )


def weather_forecast_text(data: dict, city: str) -> str:
    d = data["daily"]
    lines = []
    for i, date in enumerate(d["time"]):
        label = ["Сегодня", "Завтра", "Послезавтра"][i] if i < 3 else date
        lines.append(
            f"<b>{label}</b> ({date[5:]}): {WMO.get(d['weather_code'][i], '—')}\n"
            f"  🌡 {d['temperature_2m_min'][i]}°…{d['temperature_2m_max'][i]}°C · "
            f"осадки {d['precipitation_probability_max'][i]}% · UV {d.get('uv_index_max', [0] * 3)[i]}\n"
            f"  🌅 {d['sunrise'][i][-5:]} · 🌇 {d['sunset'][i][-5:]}"
        )
    return f"📅 <b>Прогноз в {html.escape(city)}</b>\n\n" + "\n\n".join(lines)


async def get_weather():
    s = settings()["weather"]
    return await asyncio.to_thread(weather_data, s["lat"], s["lon"])


async def cmd_weather(update, context):
    if not is_owner(update):
        return
    data = await get_weather()
    if not data:
        await update.message.reply_text("Сервис погоды недоступен.")
        return
    s = settings()["weather"]
    await update.message.reply_text(weather_now_text(data, s["city"]), parse_mode="HTML")


async def cmd_forecast(update, context):
    if not is_owner(update):
        return
    data = await get_weather()
    if not data:
        await update.message.reply_text("Сервис погоды недоступен.")
        return
    s = settings()["weather"]
    await update.message.reply_text(weather_forecast_text(data, s["city"]), parse_mode="HTML")


async def cmd_hourly(update, context):
    if not is_owner(update):
        return
    data = await get_weather()
    if not data:
        await update.message.reply_text("Сервис погоды недоступен.")
        return
    h = data["hourly"]
    now = datetime.now(WEATHER_TZ).replace(minute=0, second=0, microsecond=0)
    lines = []
    for i, ts in enumerate(h["time"]):
        dt = datetime.fromisoformat(ts)
        if dt < now or len(lines) >= 8:
            continue
        lines.append(f"{dt.strftime('%H:%M')}: {h['temperature_2m'][i]}°C · "
                     f"осадки {h['precipitation_probability'][i]}% · {WMO.get(h['weather_code'][i], '—')}")
    await update.message.reply_text("🕐 <b>По часам</b>\n\n" + "\n".join(lines), parse_mode="HTML")


async def cmd_city_weather(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args:
        await update.message.reply_text("Формат: /city Красноярск")
        return
    try:
        r = await asyncio.to_thread(requests.get,
                                    "https://geocoding-api.open-meteo.com/v1/search",
                                    params={"name": " ".join(args), "count": 1,
                                            "language": "ru", "format": "json"}, timeout=15)
        results = r.json().get("results", [])
        if not results:
            await update.message.reply_text("Город не найден.")
            return
        place = results[0]
    except Exception as e:
        await update.message.reply_text(f"Ошибка поиска: {e}")
        return
    s = settings()
    s["weather"]["city"] = place["name"]
    s["weather"]["lat"] = place["latitude"]
    s["weather"]["lon"] = place["longitude"]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"✅ Город погоды: {place['name']}")


async def cmd_weather_alerts(update, context):
    if not is_owner(update):
        return
    s = settings()
    s["weather"]["alerts"] = not s["weather"]["alerts"]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"Утренняя погода: {'включена' if s['weather']['alerts'] else 'выключена'}")


async def daily_weather(context):
    s = settings()["weather"]
    if not s["alerts"]:
        return
    data = await get_weather()
    if not data:
        return
    text = "☀️ <b>Доброе утро!</b>\n\n" + weather_now_text(data, s["city"]) + "\n\n" + weather_forecast_text(data, s["city"])
    try:
        await context.bot.send_message(get_chat_id(), text[:4000], parse_mode="HTML")
    except Exception as e:
        log.error("Погода не отправлена: %s", e)


# ---------------- Команды ----------------
async def cmd_start(update, context):
    chat_id = update.effective_chat.id
    owner = get_chat_id()
    if owner and chat_id != owner:
        return  # чужой /start не должен перехватывать бота
    set_chat_id(chat_id)
    if not SEEN_FILE.exists():
        await collect_news(context.bot, chat_id, seed_only=True)
    await update.message.reply_text(
        "📰 Новостной бот готов.\n"
        f"Интервал: {settings()['interval_min']} мин.\n"
        "Режим: только важные новости (/important off — выключить)\n\n"
        "💬 Просто напишите сообщение — ответит ИИ-ассистент (/ai_reset — очистить память).\n"
        "🤖 /secretary on|off — ИИ-секретарь для личных сообщений.\n\n"
        "Основное: /news /day /week /digest\n"
        "Управление: /settings /sources /keywords /interval /autopilot\n"
        "Полный список: /help"
    )


async def cmd_help(update, context):
    if not is_owner(update):
        return
    await update.message.reply_text(
        "📋 <b>Команды</b>\n\n"
        "/news — свежие новости сейчас\n"
        "/day — за сутки · /week — за неделю · /digest — то же, что /week\n"
        "/status — состояние бота\n"
        "/stats — статистика за сегодня\n"
        "/settings — панель настроек\n"
        "/sources — список лент\n"
        "/addsource URL — добавить ленту\n"
        "/delsource N — удалить ленту\n"
        "/testsource URL — проверить ленту\n"
        "/keywords слово1,слово2 — пропускать только эти\n"
        "/blockwords слово1,слово2 — стоп-слова (исключить)\n"
        "/important on|off — только важные новости (вкл по умолчанию)\n"
        "/maxage 48 — не пускать новости старше N часов (0 = выключить)\n"
        "/preview — предпросмотр новых новостей\n"
        "/interval 30 — интервал в минутах (5–1440)\n"
        "/autopilot on|off — пауза рассылки\n"
        "/translate on|off — перевод на русский\n"
        "/save — сохранить последнюю новость\n"
        "/saved — избранное · /unsave N — удалить из избранного\n"
        "Погода: /weather /forecast /hourly /city /weatheralerts /air\n"
        "Прочее: /rates (курсы) /version /ping\n\n"
        "🤖 <b>ИИ-ассистент</b>\n"
        "Просто напишите любой текст — ответит ИИ (с памятью диалога).\n"
        "/ai_reset — очистить память диалога\n"
        "/secretary on|off — ИИ-секретарь для личных сообщений (черновики ответов)\n"
        "/cancel — отменить режим «свой текст» для черновика",
        parse_mode="HTML",
    )


async def cmd_news(update, context):
    if not is_owner(update):
        return
    await update.message.reply_text("Ищу свежие новости…")
    n = await collect_news(context.bot, update.effective_chat.id, context=context)
    if n == 0:
        await update.message.reply_text("Новых важных новостей пока нет.")


async def cmd_day(update, context):
    await send_digest(update, context, 24, "прошедший день")


async def cmd_week(update, context):
    await send_digest(update, context, 7 * 24, "прошлую неделю")


async def cmd_digest(update, context):
    await send_digest(update, context, 7 * 24, "прошлую неделю")


async def cmd_status(update, context):
    if not is_owner(update):
        return
    s = settings()
    uptime = datetime.now(timezone.utc) - START_TIME
    last = load_json(DATA_DIR / "last_check.json", {})
    stats = today_stats()
    text = (
        "🟢 <b>Статус</b>\n\n"
        f"Источников: {len(s['sources'])}\n"
        f"Интервал: {s['interval_min']} мин.\n"
        f"Авторассылка: {'включена' if s['autopilot'] else 'на паузе'}\n"
        f"Перевод: {'включён' if s['translate'] else 'выключен'}\n"
        f"Режим: {'только важное' if s.get('important_only', True) else 'все новости'}\n"
        f"Ключевые слова: {', '.join(s['keywords']) or 'нет'}\n"
        f"Стоп-слова: {', '.join(s.get('blocked', [])) or 'нет'}\n"
        f"Макс. возраст новости: {s.get('max_age_hours', DEFAULT_SETTINGS['max_age_hours'])} ч.\n"
        f"Отправлено сегодня: {stats.get('sent', 0)}\n"
        f"Ошибок лент сегодня: {stats.get('feed_errors', 0)}\n"
        f"Последняя проверка: {html.escape(last.get('at', 'ещё не было'))[:19]}\n"
        f"В сети: {str(uptime).split('.')[0]}\n"
        f"В избранном: {len(load_json(SAVED_FILE, []))}"
    )
    await update.message.reply_text(text, parse_mode="HTML")


async def cmd_stats(update, context):
    if not is_owner(update):
        return
    stats = load_json(STATS_FILE, {})
    lines = []
    for day in sorted(stats, reverse=True)[:7]:
        d = stats[day]
        lines.append(f"{day}: 📤 {d.get('sent', 0)} · ⚠️ {d.get('feed_errors', 0)}")
    await update.message.reply_text("📊 <b>Статистика</b>\n\n" + "\n".join(lines) or "Нет данных", parse_mode="HTML")


async def cmd_sources(update, context):
    if not is_owner(update):
        return
    s = settings()
    lines = [f"{i}. <b>{html.escape(name)}</b> — {html.escape(url)}"
             for i, (name, url) in enumerate(s["sources"].items(), 1)]
    await update.message.reply_text("📡 <b>Ленты</b>\n\n" + "\n".join(lines), parse_mode="HTML",
                                    disable_web_page_preview=True)


async def cmd_addsource(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args:
        await update.message.reply_text("Формат: /addsource https://site/rss.xml \"Название\"")
        return
    url = args[0].strip()
    name = " ".join(args[1:]).strip("\"' ") or f"Лента {len(settings()['sources']) + 1}"
    s = settings()
    s["sources"][name] = url
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"✅ Добавлено: {name}")


async def cmd_delsource(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args or not args[0].isdigit():
        await update.message.reply_text("Формат: /delsource 3 (номер из /sources)")
        return
    s = settings()
    names = list(s["sources"])
    idx = int(args[0]) - 1
    if not 0 <= idx < len(names):
        await update.message.reply_text("Нет такого номера.")
        return
    removed = names.pop(idx)
    s["sources"] = {n: s["sources"][n] for n in names}
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"🗑 Удалено: {removed}")


async def cmd_testsource(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args:
        await update.message.reply_text("Формат: /testsource https://site/rss.xml")
        return
    url = args[0]
    try:
        feed = await asyncio.to_thread(feedparser.parse, url)
        count = len(feed.entries)
        title = feed.feed.get("title", "без названия")
        await update.message.reply_text(f"✅ Лента доступна: {title} · записей: {count}")
    except Exception as e:
        await update.message.reply_text(f"❌ Ошибка: {e}")


async def cmd_keywords(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if not args:
        await update.message.reply_text("Сейчас фильтр: " + (", ".join(s["keywords"]) or "нет") +
                                        "\nЗадать: /keywords война,выборы\nСбросить: /keywords clear")
        return
    raw = " ".join(args).strip()
    s["keywords"] = [] if raw.lower() == "clear" else [k.strip() for k in raw.split(",") if k.strip()]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text("✅ Фильтр: " + (", ".join(s["keywords"]) or "сброшен"))


async def cmd_blockwords(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if not args:
        await update.message.reply_text("Стоп-слова: " + (", ".join(s.get("blocked", [])) or "нет") +
                                        "\nЗадать: /blockwords сенсация,спойлер\nСбросить: /blockwords clear")
        return
    raw = " ".join(args).strip()
    s["blocked"] = [] if raw.lower() == "clear" else [x.strip() for x in raw.split(",") if x.strip()]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text("✅ Стоп-слова: " + (", ".join(s["blocked"]) or "сброшены"))


async def cmd_maxage(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if not args or not args[0].isdigit():
        current = s.get("max_age_hours", DEFAULT_SETTINGS["max_age_hours"])
        await update.message.reply_text(
            f"Сейчас новости старше {current} ч. не отправляются.\n"
            "Формат: /maxage 48 (0 = без ограничения)")
        return
    value = int(args[0])
    if not 0 <= value <= 720:
        await update.message.reply_text("Укажите от 0 до 720 часов.")
        return
    s["max_age_hours"] = value
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(
        f"✅ Возраст новостей: {value} ч." if value else "✅ Ограничение по дате выключено")


async def cmd_preview(update, context):
    if not is_owner(update):
        return
    s = settings()
    seen = load_seen()
    max_age = s.get("max_age_hours", DEFAULT_SETTINGS["max_age_hours"])
    titles = []
    for source, url in list(s["sources"].items())[:5]:
        feed = await asyncio.to_thread(feedparser.parse, url)
        for entry in feed.entries[:8]:
            title = entry.get("title", "")
            uid = entry.get("id") or entry.get("link")
            if not uid or uid in seen or not is_fresh(entry, max_age):
                continue
            if not await matches_keywords(entry, s["keywords"]):
                continue
            if await is_blocked(entry, s.get("blocked", [])):
                continue
            if not await is_important(entry, s):
                continue
            titles.append(f"• {clean(title)[:110]} — {source}")
    if not titles:
        await update.message.reply_text("Новых новостей для предпросмотра нет.")
        return
    await update.message.reply_text("🔎 <b>Что уйдёт в рассылке</b>\n\n" + "\n".join(titles[:12]),
                                    parse_mode="HTML")


async def cmd_version(update, context):
    await update.message.reply_text("🤖 News Bot v2.1 · новости + погода + избранное + фильтры")


async def cmd_air(update, context):
    if not is_owner(update):
        return
    s = settings()["weather"]
    params = {"latitude": s["lat"], "longitude": s["lon"],
              "current": "us_aqi,pm2_5,pm10", "timezone": s.get("timezone", "Asia/Krasnoyarsk")}
    try:
        r = await asyncio.to_thread(requests.get,
                                    "https://air-quality-api.open-meteo.com/v1/air-quality",
                                    params=params, timeout=20)
        r.raise_for_status()
        c = r.json()["current"]
        aqi = c.get("us_aqi")
        label = "хорошо" if aqi is not None and aqi <= 50 else "умеренно" if aqi is not None and aqi <= 100 else "плохо"
        await update.message.reply_text(
            f"🌬 <b>Качество воздуха · {html.escape(s['city'])}</b>\n\n"
            f"AQI (US): {aqi} — {label}\n"
            f"PM2.5: {c.get('pm2_5')} мкг/м³\n"
            f"PM10: {c.get('pm10')} мкг/м³", parse_mode="HTML")
    except Exception as e:
        await update.message.reply_text(f"Сервис качества воздуха недоступен: {e}")


async def cmd_rates(update, context):
    if not is_owner(update):
        return
    try:
        r = await asyncio.to_thread(requests.get,
                                    "https://api.frankfurter.dev/v1/latest",
                                    params={"base": "USD", "symbols": "RUB,EUR"}, timeout=20)
        r.raise_for_status()
        rates = r.json()["rates"]
        usd = rates["RUB"]
        eur = usd / rates["EUR"]
        await update.message.reply_text(
            f"💱 <b>Курсы</b> ({r.json().get('date', '')})\n\n"
            f"1 USD = {usd:.2f} ₽\n1 EUR = {eur:.2f} ₽")
    except Exception as e:
        await update.message.reply_text(f"Не удалось получить курсы: {e}")


async def reschedule(context) -> None:
    job = context.bot_data.get("news_job")
    if job:
        job.schedule_interval(settings()["interval_min"] * 60)


async def cmd_interval(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args or not args[0].isdigit():
        await update.message.reply_text("Формат: /interval 30 (от 5 до 1440 минут)")
        return
    value = int(args[0])
    if not 5 <= value <= 1440:
        await update.message.reply_text("Укажите от 5 до 1440 минут.")
        return
    s = settings()
    s["interval_min"] = value
    save_json(SETTINGS_FILE, s)
    await reschedule(context)
    await update.message.reply_text(f"✅ Интервал: {value} мин.")


async def cmd_autopilot(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if args and args[0].lower() in ("on", "off"):
        s["autopilot"] = args[0].lower() == "on"
    else:
        s["autopilot"] = not s["autopilot"]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"Авторассылка: {'включена' if s['autopilot'] else 'на паузе'}")


async def cmd_translate(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if args and args[0].lower() in ("on", "off"):
        s["translate"] = args[0].lower() == "on"
    else:
        s["translate"] = not s["translate"]
    save_json(SETTINGS_FILE, s)
    await update.message.reply_text(f"Перевод: {'включён' if s['translate'] else 'выключен'}")


async def cmd_important(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    s = settings()
    if args and args[0].lower() in ("on", "off"):
        s["important_only"] = args[0].lower() == "on"
    else:
        s["important_only"] = not s.get("important_only", True)
    save_json(SETTINGS_FILE, s)
    mode = ("🟢 Только важное: политика, войны, экономика, технологии, катастрофы"
            if s["important_only"] else "⚪ Все новости из лент")
    await update.message.reply_text(mode)


async def cmd_settings(update, context):
    if not is_owner(update):
        return
    s = settings()
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(f"{'⏸ Пауза' if s['autopilot'] else '▶️ Включить'}", callback_data="set|autopilot")],
        [InlineKeyboardButton(f"{'🇷🇺 Перевод вкл' if s['translate'] else 'Перевод выкл'}", callback_data="set|translate")],
        [InlineKeyboardButton("⏱ 15 мин", callback_data="set|int15"),
         InlineKeyboardButton("⏱ 30 мин", callback_data="set|int30"),
         InlineKeyboardButton("⏱ 60 мин", callback_data="set|int60")],
        [InlineKeyboardButton("📡 Ленты", callback_data="set|sources"),
         InlineKeyboardButton("📊 Статус", callback_data="set|status")],
    ])
    await update.message.reply_text("⚙️ <b>Панель настроек</b>", parse_mode="HTML", reply_markup=keyboard)


async def on_button(update, context):
    query = update.callback_query
    data = query.data or ""
    if data.startswith("sec:"):
        pending = await secretary_core.handle_callback(query, data, context, get_chat_id())
        if pending and pending.startswith("edit:"):
            context.bot_data["pending_edit"] = pending.split(":", 1)[1]
        return
    await query.answer()
    if data.startswith("save|"):
        token = data.split("|", 1)[1]
        item = context.bot_data.get("news_items", {}).get(token)
        if not item:
            await query.answer("Новость уже недоступна", show_alert=True)
            return
        saved = load_json(SAVED_FILE, [])
        if not any(x.get("link") == item["link"] for x in saved):
            saved.append(item)
            save_json(SAVED_FILE, saved)
            record_stat("saved")
        await query.answer("⭐ Сохранено")
        await query.edit_message_reply_markup(reply_markup=None)
        return
    if data.startswith("set|"):
        action = data.split("|", 1)[1]
        s = settings()
        if action == "autopilot":
            s["autopilot"] = not s["autopilot"]
        elif action == "translate":
            s["translate"] = not s["translate"]
        elif action.startswith("int"):
            s["interval_min"] = int(action[3:])
            await reschedule(context)
        save_json(SETTINGS_FILE, s)
        if action == "sources":
            lines = [f"{i}. {n}" for i, (n, _) in enumerate(s["sources"].items(), 1)]
            await query.edit_message_text("Ленты:\n" + "\n".join(lines))
            return
        if action == "status":
            await query.edit_message_text(
                f"Авто: {'вкл' if s['autopilot'] else 'пауза'} · Перевод: {'вкл' if s['translate'] else 'выкл'}\n"
                f"Интервал: {s['interval_min']} мин · Лент: {len(s['sources'])}")
            return
        await query.edit_message_text(
            f"✅ Авто: {'вкл' if s['autopilot'] else 'пауза'} · Перевод: {'вкл' if s['translate'] else 'выкл'}\n"
            f"Интервал: {s['interval_min']} мин")


async def cmd_saved(update, context):
    if not is_owner(update):
        return
    saved = load_json(SAVED_FILE, [])
    if not saved:
        await update.message.reply_text("Избранное пусто. Нажмите ⭐ под новостью, чтобы сохранить.")
        return
    lines = []
    for i, item in enumerate(saved[:20], 1):
        link = html.escape(item.get("link", ""), quote=True)
        title = html.escape(item.get("title", "")[:90])
        lines.append(f'{i}. <a href="{link}">{title}</a> — <i>{html.escape(item.get("source", ""))}</i>')
    await update.message.reply_text("⭐ <b>Избранное</b>\n\n" + "\n".join(lines), parse_mode="HTML",
                                    disable_web_page_preview=True)


async def cmd_unsave(update, context):
    if not is_owner(update):
        return
    args = context.args or []
    if not args or not args[0].isdigit():
        await update.message.reply_text("Формат: /unsave 2 (номер из /saved)")
        return
    saved = load_json(SAVED_FILE, [])
    idx = int(args[0]) - 1
    if not 0 <= idx < len(saved):
        await update.message.reply_text("Нет такого номера.")
        return
    saved.pop(idx)
    save_json(SAVED_FILE, saved)
    await update.message.reply_text("🗑 Удалено из избранного.")


async def cmd_ping(update, context):
    latency = int((datetime.now(timezone.utc) - START_TIME).total_seconds())
    await update.message.reply_text(f"🏓 pong · в сети {latency} с")


async def scheduled(context):
    s = settings()
    if not s["autopilot"]:
        return
    chat_id = get_chat_id()
    if chat_id:
        await collect_news(context.bot, chat_id, context=context)


# ---------------- ИИ-ассистент и секретарь ----------------
AI_KEY = "owner"


async def cmd_ai_reset(update, context):
    if not is_owner(update):
        return
    ai_core.reset_history(AI_KEY)
    await update.message.reply_text("🧠 Память диалога очищена. Начинаем с чистого листа.")


async def cmd_cancel(update, context):
    if not is_owner(update):
        return
    if context.bot_data.pop("pending_edit", None):
        await update.message.reply_text("✏️ Режим своего ответа отменён.")
    else:
        await update.message.reply_text("Нечего отменять.")


async def cmd_secretary(update, context):
    if not is_owner(update):
        return
    arg = context.args[0].lower() if context.args else ""
    if arg in ("off", "выкл", "пауза"):
        secretary_core.set_enabled(False)
        await update.message.reply_text("⏸ ИИ-секретарь на паузе: новые личные сообщения не обрабатываются.")
    elif arg in ("on", "вкл"):
        secretary_core.set_enabled(True)
        await update.message.reply_text("▶️ ИИ-секретарь включён: слежу за новыми личными сообщениями.")
    else:
        st = secretary_core.get_state()
        status = "включён" if st.get("enabled", True) else "на паузе"
        pending = secretary_core.count_pending()
        await update.message.reply_text(
            f"🤖 ИИ-секретарь: {status}\nОжидают решения черновиков: {pending}\n"
            "Управление: /secretary on | off"
        )


async def on_ai_message(update, context):
    """Обычный текст в личке с ботом: ИИ-чат для владельца или свой ответ секретарю."""
    msg = update.message
    if msg is None or update.effective_chat.type != "private":
        return
    owner = get_chat_id()
    if not owner or update.effective_chat.id != owner:
        return  # личный бот отвечает только владельцу
    text = (msg.text or "").strip()[:4000]
    if not text:
        return
    pending_edit = context.bot_data.get("pending_edit")
    if pending_edit:
        ok = await secretary_core.send_custom_text(update, pending_edit)
        if ok:
            context.bot_data.pop("pending_edit", None)
        return
    try:
        await context.bot.send_chat_action(update.effective_chat.id, "typing")
    except Exception:
        pass
    try:
        reply = await ai_core.answer(AI_KEY, text)
    except Exception as e:
        log.warning("ИИ-чат: ошибка: %s", e)
        await msg.reply_text("⚠️ Не получилось получить ответ ИИ. Попробуйте ещё раз чуть позже.")
        return
    record_stat("ai")
    for i in range(0, len(reply), 4000):
        await msg.reply_text(reply[i:i + 4000])


def main() -> None:
    app = Application.builder().token(BOT_TOKEN).build()
    for cmd, handler in [
        ("start", cmd_start), ("help", cmd_help), ("news", cmd_news),
        ("day", cmd_day), ("week", cmd_week), ("digest", cmd_digest),
        ("status", cmd_status), ("stats", cmd_stats),
        ("sources", cmd_sources), ("addsource", cmd_addsource),
        ("delsource", cmd_delsource), ("testsource", cmd_testsource),
        ("keywords", cmd_keywords), ("blockwords", cmd_blockwords),
        ("maxage", cmd_maxage),
        ("preview", cmd_preview), ("version", cmd_version),
        ("air", cmd_air), ("rates", cmd_rates),
        ("interval", cmd_interval),
        ("autopilot", cmd_autopilot), ("translate", cmd_translate),
        ("important", cmd_important),
        ("settings", cmd_settings), ("saved", cmd_saved),
        ("unsave", cmd_unsave), ("ping", cmd_ping),
        ("weather", cmd_weather), ("forecast", cmd_forecast),
        ("hourly", cmd_hourly), ("city", cmd_city_weather),
        ("weatheralerts", cmd_weather_alerts),
        ("ai_reset", cmd_ai_reset), ("secretary", cmd_secretary),
        ("cancel", cmd_cancel),
    ]:
        app.add_handler(CommandHandler(cmd, handler))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, on_ai_message))
    # AI_ONLY=1 (ставит start_ai.ps1): бот запускается только для ИИ-чата и секретаря,
    # без фоновой рассылки новостей. Команды /news и др. по-прежнему работают.
    if os.environ.get("AI_ONLY", "").strip() != "1":
        job = app.job_queue.run_repeating(
            scheduled, interval=settings()["interval_min"] * 60, first=5
        )
        app.bot_data["news_job"] = job
        app.job_queue.run_daily(daily_weather, time=time(hour=8, minute=0, tzinfo=WEATHER_TZ))
    app.run_polling(bootstrap_retries=10, timeout=30)


if __name__ == "__main__":
    main()

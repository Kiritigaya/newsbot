# ИИ-ассистент в Telegram

Два сервиса поверх бота `@maga676767_bot` (`BOT_TOKEN`) и личного аккаунта Telegram (коннектор `telegram-cloud`):

1. **Личный ИИ-чат** — пишете боту, отвечает ИИ с памятью диалога.
2. **ИИ-секретарь** — следит за входящими личными сообщениями и присылает черновики ответов с кнопками подтверждения.

## Где это работает

Сейчас бот и секретарь работают **в облаке GitHub Actions** (репозиторий `Kiritigaya/newsbot`):

- workflow **AI bot** (`.github/workflows/ai-bot.yml`) запускает `bot.py` (режим `AI_ONLY=1`, без новостей и погоды) и `ai_assistant/secretary.py`;
- один запуск живёт ~6 часов, затем автоматически запускает следующий; cron `*/30 * * * *` — страховка на случай обрыва цепочки;
- память чата и состояние секретаря (`ai_assistant/data/`) каждые 2 минуты коммитятся в репозиторий, поэтому переживают перезапуски;
- workflow **News bot** отключён (`disabled_manually`) — новостной бот и остальные 4 бота заморожены, в облаке крутится только ИИ-бот.

Секреты репозитория: `BOT_TOKEN`, `CHAT_ID`, `TELEGRAM_MCP_URL`, `TELEGRAM_MCP_TOKEN` (уже заданы), опционально `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY`, `GH_PAT` (продление запусков).

Посмотреть запуски и логи:

```powershell
gh run list -R Kiritigaya/newsbot --workflow ai-bot.yml --limit 5
gh run view <run-id> -R Kiritigaya/newsbot --log
```

## 1. Личный ИИ-чат

Просто напишите боту `@maga676767_bot` любой текст (не команду) — отвечает ИИ с памятью последних 16 сообщений.

- `/ai_reset` — очистить память диалога.
- Команды бота (`/news`, `/weather`, …) в облачном режиме не рассылают новости и погоду, но команды вроде `/secretary` и `/help` работают.
- Отвечает только владельцу (`chat_id` = 1440263744).

## 2. ИИ-секретарь для личных сообщений

`secretary.py` раз в 20 секунд смотрит личные чаты через MCP-коннектор Telegram. Когда приходит новое сообщение от человека (не от бота и не от вас):

1. ИИ пишет черновик ответа от вашего имени.
2. Вам в бота приходит уведомление с текстом сообщения и черновиком.
3. Кнопки:
   - **✅ Отправить** — отправить черновик собеседнику;
   - **🔄 Другой вариант** — перегенерировать;
   - **✏️ Свой текст** — следующим сообщением бота отправить свой текст (отмена: `/cancel`);
   - **✖️ Не отвечать** — закрыть без ответа.

Пока вы не нажали «Отправить», собеседнику ничего не уходит. На спам и рекламу секретарь отвечает `NO_REPLY` и не беспокоит вас.

- `/secretary on | off | status` — включить / поставить на паузу / статус.
- При самом первом запуске старые переписки не обрабатываются: запоминаются только текущие позиции, дальше отслеживаются новые сообщения.
- Чат с самим собой, боты и служебные уведомления игнорируются.

## ИИ-бэкенд

`ai_core.py`, режим `AI_BACKEND=auto`. В облаке GitHub Actions (где Ollama недоступна) порядок такой:

1. **Gemini** (`GEMINI_API_KEY` или `GOOGLE_API_KEY`) — если ключ добавлен.
2. **Groq** (`GROQ_API_KEY`) — если ключ добавлен.
3. **OpenRouter** (`OPENROUTER_API_KEY`) — если ключ добавлен.
4. **Pollinations** — бесплатный облачный API без ключа. Лимит: ~1 ответ в 45 секунд на IP; при 402/429 бот ждёт (до 55 с) и повторяет, затем ошибка в чате.
5. **Ollama** и **OpenCode CLI** — локальные варианты (в облаке их нет).

Чтобы добавить бесплатный ключ Gemini (лучше качество и без лимита 45 с): получить ключ в Google AI Studio и выполнить

```powershell
gh secret set GEMINI_API_KEY -R Kiritigaya/newsbot
```

После добавления секрета новый запуск workflow подхватит его автоматически (перезапуск: `gh workflow run ai-bot.yml -R Kiritigaya/newsbot`).

Локально (вне GitHub Actions) порядок: Ollama → Gemini → Groq → OpenRouter → Pollinations → OpenCode CLI. Для локального запуска нужна установленная Ollama с моделью (`ollama pull qwen2.5:3b-instruct`).

Переменные окружения: `AI_BACKEND` (`auto` или список бэкендов через запятую), `AI_GEMINI_MODEL`, `AI_GROQ_MODEL`, `AI_OPENROUTER_MODEL`, `AI_OLLAMA_MODEL`, `OLLAMA_URL`, `SECRETARY_POLL_INTERVAL`.

## Локальный запуск (альтернатива облаку)

```powershell
cd "C:\Users\ZACK\Desktop\Боты Telegram"
.\start_ai.ps1   # запустить бота и секретаря (в фоне)
.\stop_ai.ps1    # остановить оба
```

**Важно:** одновременно с локальным ботом облачный workflow нужно отключить, иначе Telegram отдаёт `409 Conflict` обоим поллерам:

```powershell
gh workflow disable "AI bot" -R Kiritigaya/newsbot
# вернуть облако:
gh workflow enable "AI bot" -R Kiritigaya/newsbot
gh workflow run ai-bot.yml -R Kiritigaya/newsbot
```

## Файлы

- `ai_core.py` — вызов ИИ (облачные API / Ollama / OpenCode), память диалога, промпты.
- `secretary.py` — демон-секретарь (опрос MCP, черновики, уведомления).
- `secretary_core.py` — состояние, кнопки, отправка через MCP.
- `tg_mcp.py` — MCP-клиент `telegram-cloud`.
- `data/chat_memory.json` — память ИИ-чата.
- `data/secretary_state.json` — позиции в чатах и черновики.

## Если что-то не работает

- Нет ответа в ИИ-чате: посмотрите логи запуска (`gh run view <run-id> -R Kiritigaya/newsbot --log`) — обычно это лимит Pollinations (402/429) или одновременно запущен локальный `bot.py` (409 Conflict).
- Секретарь не видит сообщения: `/secretary status`, логи workflow, статус коннектора `telegram-cloud`.
- `409 Conflict` — с одного `BOT_TOKEN` опрашивают два процесса: отключите либо облачный workflow, либо локальный `start_ai.ps1`.

# Боты в облаке (работа 24/7)

## Пять ботов в одном workflow

1. **Новостной + погода** (`bot.py`) — `@maga676767_bot`: RSS + перевод, `/news`, `/day`, `/week`, `/digest`, `/status`, `/stats`, `/sources`/`/addsource`/`/delsource`/`/testsource`, `/keywords`, `/blockwords`, `/preview`, `/interval`, `/autopilot`, `/translate`, `/settings`, `/saved`/`/unsave`, погода `/weather`/`/forecast`/`/hourly`/`/city`/`/weatheralerts`/`/air` (качество воздуха) + UV-индекс, `/rates` (курсы валют), `/version`, `/help`. Утренняя погода в 08:00.
2. **Напоминания** (`reminder_bot.py`) — `@Zapis64_bot`: естественный язык, повторы, snooze, `/records` с пагинацией, `/next`, `/find`, `/edit`, `/delete`, `/done`, `/snooze`, `/clear`, `/count`, `/repeat`, `/priority`, `/tag`/`/tagged`, `/tz`, `/help`.
3. **Скидки Android** (`deals_bot.py`) — `@Android64_Phone_bot`: `/panel`, `/check`, `/stats`, `/history`, `/top` (лучшие по скидке), `/favorites`/`/unsave`, кнопка ❌ «скрыть», `/alerts`/`/alert`/`/delalert`, `/city`, `/price`, `/minprice`, `/discount`, `/sort`, `/limit`, `/brands`, `/source`/`/sources`/`/delsource`/`/testsource`, `/on`/`/off`, `/help`.
4. **Деньги** (`expense_bot.py`) — `@EXPENSE64_BOT`: `/spend`, `/income`, `/balance`, `/today`, `/month`, `/stats`, `/compare`, `/budget` + алерты по лимиту, теги `#тег` и `/tagged`, `/undo`, `/delete`, `/export` CSV, вечерний отчёт в 22:00, недельный в воскресенье, естественные запросы («сколько на еду в этом месяце?»).
5. **Ассистент-фильтр** (`monitor_bot.py`) — `@Whatever64_bot`: люди пишут боту, и каждое сообщение от незнакомца приходит владельцу с кнопками «Впустить / Заблокировать». Одобренные пишут напрямую (сообщения пересылаются владельцу, ответ — Reply на пересланное). Команды: `/pending`, `/approve`, `/block`, `/unblock`, `/users`, `/blocked`, `/clearpending`, `/stats`, `/on` / `/off`, `/id`, `/help`. Владелец — `CHAT_ID` или первый `/start` в личку. Токен: `ASSISTANT_BOT_TOKEN` (совместимость со старым `MONITOR_BOT_TOKEN`). Состояние — в `monitor_data/`.

Секреты GitHub: `BOT_TOKEN`, `REMINDER_BOT_TOKEN`, `DEALS_BOT_TOKEN`, `EXPENSE_BOT_TOKEN`, `MONITOR_BOT_TOKEN`, `CHAT_ID`, `TRANSLATE_EMAIL`, `GH_PAT`.
Все пять процессов запускаются параллельно внутри одного задания GitHub Actions и автоматически перезапускаются при падении. Состояние сохраняется в папках `state/`, `reminder_data/`, `deals_data/`, `expense_data/`, `monitor_data/`.

Проверено: все пять токенов валидны (`getMe OK`), все пять активно опрашивают Telegram (`getUpdates 409` при внешнем запросе).

---

## АКТУАЛЬНО: GitHub Actions (бесплатно навсегда, без карты и телефона)

Боты работают через **GitHub Actions**: workflow `.github/workflows/news.yml` запускает все пять ботов в непрерывном polling-режиме, автоматически перезапускает их при падении и коммитит состояние обратно в репозиторий.

- Репозиторий: `Kiritigaya/newsbot` (public)
- Секреты репозитория: `BOT_TOKEN`, `REMINDER_BOT_TOKEN`, `DEALS_BOT_TOKEN`, `EXPENSE_BOT_TOKEN`, `MONITOR_BOT_TOKEN`, `CHAT_ID`, `TRANSLATE_EMAIL`, `GH_PAT`
- GitHub Actions ограничивает одно задание 6 часами, поэтому workflow работает циклами по ~350 минут: в конце задание само запускает следующее через GitHub API. Простой между циклами — 1–3 минуты.
- Дополнительно включён cron каждые 5 минут как запасной механизм: если цепочка оборвётся, новое задание подхватит бота. Проверка `in_progress` (с ожиданием завершения предыдущего запуска) не даёт появиться двум копиям одновременно.
- `bot.py` автоматически перезапускается внутри задания при падении, состояние сохраняется в `state/`.
- Команды работают в реальном времени (обычный polling), задержек нет
- Проверено: тестовый запуск `success`, логи содержат `getUpdates 200 OK` и `sendPhoto/sendMessage 200 OK`, состояние закоммичено
- Railway-сервис удалён, чтобы не было конфликта двух ботов
- Карта и номер телефона не использовались и не требуются

Проверить вручную: https://github.com/Kiritigaya/newsbot/actions

---

## Архив: Railway (был установлен ранее, сервис удалён)

## Фактическое состояние (deploy выполнен 20.11.2026)

Бот развёрнут на **Railway**, проект `newsbot`, сервис `newsbot`, среда `production`.
Локальный бот остановлен, автозапуск с ноутбука удалён — работает только облачная копия.
Подключён постоянный том `newsbot-volume` (монтируется в `/app/data`, переменная `DATA_DIR=/app/data`), чтобы `seen.json` и `chat_id.json` не терялись при редеплое. Переменные заданы: `BOT_TOKEN`, `CHAT_ID`, `TRANSLATE_EMAIL`, `INTERVAL_MIN=30`, `DATA_DIR`.

Управление через CLI (папка `railway-deploy`, бинарник `railway-cli\railway.exe`):
```
railway status
railway logs --lines 100
railway redeploy --yes
railway variable list
```

⚠️ Railway — триальный план: **30 дней или $5.00**, после чего сервис остановится, если не перейти на платный план. Для бесплатной круглосуточной работы навсегда используйте Oracle Cloud (инструкция ниже) — могу перенести в любой момент.

---

Бот сейчас живёт на ноутбуке — выключишь его, бот остановится. Ниже два варианта.

Важно: **перед запуском в облаке останови локального бота**, иначе два процесса будут одновременно опрашивать Telegram и один из них упадёт с ошибкой конфликта.

```powershell
powershell -ExecutionPolicy Bypass -File .\stop_bot.ps1
```

---

## Вариант А. Oracle Cloud — бесплатный VPS навсегда (рекомендую)

Always Free tier: виртуальная машина ARM 4 OCPU / 24 ГБ бесплатно indefinitely. Нужны аккаунт и банковская карта для верификации (списаний не будет).

### 1. Создать VM

1. Зайди https://www.oracle.com/cloud/free/ → Sign Up, выбери регион, например `Germany Central (Frankfurt)`.
2. После регистрации: **Compute → Instances → Create Instance**.
3. Настройки:
   - Name: `newsbot`
   - Image: `Ubuntu 24.04` (выбери ARM-версию, если доступна)
   - Shape: `VM.Standard.A1.Flex`, 1 OCPU / 6 ГБ (этого хватит; 4/24 тоже бесплатно, но мест меньше)
   - добавь свой SSH-ключ (сгенерировать можно в PuTTYgen или через `ssh-keygen`)
4. Нажми Create. Дождись статуса **RUNNING** и скопируй **Public IP**.

### 2. Подключиться по SSH

С Windows удобно через **PuTTY**: Host = публичный IP, Port = 22, в разделе Auth укажи приватный ключ (.ppk).

Или из PowerShell:
```
ssh ubuntu@ПУБЛИЧНЫЙ_IP -i путь\к\ключу
```

### 3. Установить Python и загрузить файлы

На сервере:
```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv git
mkdir -p ~/newsbot && cd ~/newsbot
```

Файлы можно загрузить так (выполнять **на своём ПК** в PowerShell):
```powershell
scp bot.py requirements.txt ubuntu@ПУБЛИЧНЫЙ_IP:~/newsbot/
```
Также скопируй `chat_id.json` и `seen.json`, чтобы сохранить владельца и историю (если они есть):
```powershell
scp chat_id.json seen.json ubuntu@ПУБЛИЧНЫЙ_IP:~/newsbot/
```

### 4. Зависимости и секреты

На сервере:
```bash
cd ~/newsbot
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Создай файл с токеном (замени на свой):
```bash
nano .env
```
Содержимое:
```
BOT_TOKEN=твой_токен
TRANSLATE_EMAIL=твой@email.com
INTERVAL_MIN=30
```
Сохрани: Ctrl+O, Enter, Ctrl+X. Ограничь доступ:
```bash
chmod 600 .env
```

### 5. Автозапуск через systemd

Скопируй подготовленный `deploy/newsbot.service` на сервер:
```powershell
scp deploy\newsbot.service ubuntu@ПУБЛИЧНЫЙ_IP:~/newsbot/
```

На сервере поправь путь к python (если используешь venv, он будет `~/newsbot/venv/bin/python`):
```bash
sudo nano ~/newsbot/newsbot.service
```
Замени строку `ExecStart=...` на:
```
ExecStart=/home/ubuntu/newsbot/venv/bin/python /home/ubuntu/newsbot/bot.py
```

Установи службу:
```bash
sudo cp ~/newsbot/newsbot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable newsbot
sudo systemctl start newsbot
```

Проверка:
```bash
sudo systemctl status newsbot
journalctl -u newsbot -f
```

Готово: бот работает круглосуточно и автоматически перезапускается при сбое или перезагрузке сервера.

---

## Вариант Б. Railway — проще, но бесплатный лимит ограничен

1. Зарегистрируйся https://railway.app (нужен GitHub).
2. Создай GitHub-репозиторий, загрузи туда `bot.py`, `requirements.txt` и `deploy/Procfile` (Procfile должен лежать в корне репозитория).
3. Railway → New Project → Deploy from GitHub repo.
4. В настройках проекта добавь переменные: `BOT_TOKEN`, `TRANSLATE_EMAIL`.
5. В Settings → Start Command укажи `python bot.py`.
6. Для сохранения `seen.json`/`chat_id.json` подключи Volume и смонтируй его на `/app/data`, задав `DATA_DIR=/app/data`.

---

## Вариант В. Любой VPS + Docker

Если у тебя уже есть сервер с Docker:

```bash
mkdir newsbot && cd newsbot
# положи сюда bot.py, requirements.txt и содержимое deploy/
nano .env          # BOT_TOKEN=..., TRANSLATE_EMAIL=...
mkdir -p data
docker compose up -d --build
docker compose logs -f
```

`docker-compose.yml` настроен на `restart: unless-stopped` и хранит состояние в `./data`.

---

## Полезное после переноса

- Напиши боту `/start` — он запомнит chat id на новом месте.
- `/news`, `/day`, `/week` работают так же.
- Если бот молчит — смотри `journalctl -u newsbot -f` (systemd) или `docker compose logs -f` (Docker).
- Не публикуй `.env` и логи в интернет — там токен.

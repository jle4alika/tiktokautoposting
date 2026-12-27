# WEEEK → TikTok

Приложение находит задачи в колонке «Готово», выбирает самое позднее видео **из вложений задачи** по времени `createdAt` WEEEK и подготавливает очередь для двух аккаунтов. Видео из комментариев доступны среди этих вложений. Если у нескольких последних видео одинаковое время, задача пропускается: API не позволяет надёжно определить порядок. Если видео добавили после подготовки очереди, оно заменяется, пока ни одна отправка не началась. После начала отправки изменение видео требует ручной проверки. Перед каждой отправкой проверяются последнее видео, файл и положение задачи.

Время — Москва; слоты по умолчанию 08:00, 12:00 и 20:00. На каждый московский календарный день приложение резервирует не более трёх задач на каждый аккаунт; дальнейшие задачи переходят на следующий свободный день. Учитываются слоты локальной очереди, но публикации, созданные вручную в TikTok, автоматически не учитываются. Перенос в «Выложено» разрешён только после подтверждения публикации в обоих аккаунтах.

**Ограничения:** TikTok-адаптер экспериментальный, вход и полное планирование на обоих аккаунтах ещё не подтверждены. После каждой попытки нужен ручной разбор статуса `uncertain` в TikTok Studio. Приложение не определяет автоматически, что публикация действительно состоялась. До проверки на двух реальных аккаунтах не включайте таймер и не считайте работу автономной. Проверка сессии проверяет доступность страницы, но не личность аккаунта. Серверный headless-браузер может быть отклонён TikTok даже при работающей локальной сессии.

## Установка на сервер Linux

Нужны Git, Python 3.12 с `venv`, pip и systemd. Выполняйте от отдельного непривилегированного пользователя:

```bash
git clone https://github.com/jle4alika/tiktokautoposting.git ~/tiktokautoposting
cd ~/tiktokautoposting
python3.12 -m venv .venv
.venv/bin/pip install -r requirements-server.txt
.venv/bin/pip install --no-deps .
sudo apt-get install -y libatomic1
sudo .venv/bin/python -m playwright install-deps chromium
.venv/bin/python -m playwright install chromium
.venv/bin/weeek-tiktok init
install -d -m 700 state state/cookies
```

Перенесите защищённым каналом локальные `state/weeek_token`, `state/cookies/account1.txt`, `state/cookies/account2.txt`, а при переносе очереди — всю папку `state/` целиком, когда обработчик остановлен. У владельца должны быть права записи в `state`; ограничьте доступ: `chmod 700 state state/cookies` и `chmod 600 state/weeek_token state/cookies/*.txt`. Не добавляйте состояние, ключи или cookies в Git. Пути к видео в перенесённой очереди должны существовать на сервере; если они абсолютные, обновите их до запуска. Можно вместо файла установить `WEEEK_TOKEN` через защищённое окружение.

Проверьте подключение и очередь, не отправляя видео:

```bash
export TZ=Europe/Moscow TIKTOK_BROWSER=chromium TIKTOK_HEADLESS=1
.venv/bin/weeek-tiktok check
.venv/bin/weeek-tiktok scan
.venv/bin/weeek-tiktok check-tiktok account1
.venv/bin/weeek-tiktok check-tiktok account2
.venv/bin/weeek-tiktok queue
```

`prepare` скачивает видео и создаёт/обновляет очередь, а `run` выполняет реальную отправку. При переносе очереди проверьте, что предыдущая установка больше не запущена: блокировка действует только на одной файловой системе.

После реальной проверки работы обоих аккаунтов можно установить пользовательские units и включить запуск каждые пять минут:

```bash
install -d ~/.config/systemd/user
install -m 644 systemd/weeek-tiktok.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now weeek-tiktok.timer
journalctl --user -u weeek-tiktok.service -f
```

Путь в unit — `~/tiktokautoposting`. Для работы пользовательского systemd без открытого сеанса администратору может потребоваться `loginctl enable-linger ИМЯ_ПОЛЬЗОВАТЕЛЯ`. Таймер не устраняет необходимость вручную подтверждать результаты.

## Docker: разовый запуск

Образ использует закреплённые версии зависимостей и Chromium в headless-режиме. Создайте `config.json` командой `init` из установки выше, затем поместите защищённое состояние в `state/`. Контейнер запускается от UID/GID владельца папки:

```bash
export APP_UID=$(id -u) APP_GID=$(id -g)
docker compose build
docker compose run --rm planner weeek-tiktok check
docker compose run --rm planner weeek-tiktok check-tiktok account1
docker compose run --rm planner weeek-tiktok queue
```

`docker compose run --rm planner` без дополнительной команды выполняет реальный проход `run`. Compose не запускает периодический обработчик сам по себе. Docker и systemd не должны одновременно работать с разными копиями очереди.

## Ручная проверка TikTok

Локальный интерактивный вход: `.venv/bin/weeek-tiktok login account1` и аналогично для `account2`. Возможную проверку TikTok необходимо выполнить в браузере. Однократная отправка: `.venv/bin/weeek-tiktok upload ID_ЗАДАЧИ account1`. После проверки в Studio сохраните результат отдельно для каждого аккаунта:

```bash
.venv/bin/weeek-tiktok confirm ID_ЗАДАЧИ account1 scheduled --remote-id ID_ПОСТА
.venv/bin/weeek-tiktok confirm ID_ЗАДАЧИ account1 published --remote-id ID_ПОСТА
.venv/bin/weeek-tiktok move-published
```

Если после проверки в TikTok Studio подтверждено, что конкретная попытка не
создала ни запланированного, ни опубликованного ролика, можно записать проверку
и вернуть только эту попытку в очередь:

```bash
.venv/bin/weeek-tiktok retry-absent ID_ЗАДАЧИ account1 --checked-studio --evidence "Проверен список публикаций и запланированных"
```

Команда не проверяет TikTok самостоятельно; повторная отправка без достоверной
проверки может создать дубликат. При неясном результате её не используйте.

Переход `published` выполняйте только после фактической публикации. Команда `recover` помечает прерванные загрузки как `uncertain`; повторная отправка без проверки блокируется. Чтобы проверить тесты: `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q` после установки тестовых зависимостей.

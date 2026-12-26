# Правила работы с проектом

## Рабочий процесс с Codex

- **Сначала согласуем план и границы.** Перед нетривиальными правками Codex должен кратко сформулировать, что именно будет менять, где проходит граница задачи и какие проверки нужны. Работу начинаем после согласования плана пользователем.
- **После согласованной работы commit/push можно делать сразу.** Если изменения выполнены в рамках уже согласованного плана, тесты/проверки пройдены или явно объяснено почему они не запускались, Codex может сразу коммитить и пушить без отдельного повторного подтверждения.
- **Прод обновляется через GitHub/GHCR + Watchtower.** Штатный путь деплоя: commit/push в GitHub → GitHub Actions собирает и публикует Docker image в GHCR → Watchtower на NAS мониторит новый digest, подтягивает образ и пересоздаёт контейнер. Поэтому после обычного push локальный `docker compose up -d --build` не нужен; он нужен только для локальной сборки из checkout.
- **GitHub CLI для Codex.** `gh` установлен и авторизован под `KiMorev` в Windows keyring. Обычный sandbox Codex запускается как `codexsandboxoffline` и не видит keyring напрямую, поэтому команды `gh` для CI/PR/logs нужно запускать с escalation вне sandbox. Проверено: `gh auth status` и `gh run list --repo KiMorev/tg-torrent-bot --limit 5` работают вне sandbox.
- **Сообщать про ручное применение инфраструктурных изменений.** Если в задаче менялись `compose.yaml`, `Dockerfile`, `.env.example`, переменные окружения, зависимости, установщик или способ запуска, в финальном ответе обязательно явно сказать, нужно ли пользователю пересоздать/пересобрать контейнер, и дать точную команду. Помнить: `docker compose restart` не применяет новые значения `.env`/`compose.yaml`; для них нужен `docker compose up -d`, а для локальной сборки образа — `docker compose up -d --build`.

## Установка и onboarding

- **Установка — часть продукта.** При изменениях, которые влияют на запуск, конфигурацию, переменные окружения, Docker, интеграции или первый пользовательский опыт, обязательно проверять, как это пройдёт новый пользователь.
- **Максимум автоматизации.** Всё, что установщик может обнаружить, вычислить или проверить сам, он не должен спрашивать у пользователя: Docker/Compose, архитектура, timezone, дефолтные пути, state/cache-файлы, Plex-секции, Jackett-индексеры, доступность сервисов.
- **Пользователь выбирает возможности, а не заполняет конфиг.** Сначала спрашивать, что включить: базовый бот, Rutracker, Jackett, Plex, `/new`, OpenAI. Потом собирать только нужные данные.
- **Если нужен ввод пользователя — давать инструкцию в моменте.** Для каждого секрета или внешнего доступа объяснять: зачем это нужно, куда зайти, что нажать, что именно скопировать, как выглядит пример, можно ли пропустить и что будет недоступно.
- **После ввода сразу проверять результат.** Token, URL, логин, пароль, API key и пути проверяются сразу, а не в конце установки.
- **Ручной ввод — fallback, не основной путь.** Например: Telegram `chat_id` получать через `/start` + `getUpdates`, Plex token — через auth flow, Jackett indexers — через API; ручной `ADMIN_CHAT_IDS`, `X-Plex-Token` и пути использовать только если автоматический путь не сработал.
- **Тесты для установщика обязательны.** Любая новая логика установщика, генерации `.env`, auto-detect, resume/fallback или проверки внешних настроек должна иметь unit-тесты на успешный путь и минимум один понятный отказ.

## Тесты

### Когда запускать локально (`pytest tests/`)

- **Refactoring, новые фичи, серьёзная логика** — полный `python -m pytest tests/ -v` **обязательно** перед коммитом.
- **Изменения в одной функции / небольшая правка** — можно запустить только затронутый модуль: `pytest tests/test_<module>.py -v` (быстрее, меньше output).
- **Только docs / README / комментарии** — пропустить локально, CI всё равно проверит на push.
- **После того как CI поймал regression** — воспроизвести локально (`pytest tests/test_<failing>.py`), фикснуть, push.

### CI (GitHub Actions) как страховка

После каждого `git push origin main` в GitHub Actions автоматически запускается `pytest tests/ -v` на чистой Ubuntu+Python 3.14. См. `.github/workflows/test.yml`.

Hook `PostToolUse(Bash, git push*)` в `~/.Codex/settings.json` watches CI runs в фоне. При failure меня будит через `asyncRewake` — не нужно помнить проверять самому.

Tl;dr: **обязательно** локально для серьёзных изменений; CI достаточно для тривиальных.

### Правила про тесты

- **Все тесты должны быть зелёными** перед завершением задачи. Если тест упал — разобраться и починить, не оставлять сломанным.
- **Добавлять новые тесты** при каждом добавлении новой функциональности или исправлении бага:
  - новая функция → тест на её поведение
  - новая логика установщика / генерации `.env` / auto-detect → тест успешного пути и отказа
  - новый обработчик callback → тест на callback-data кнопки в keyboards.py
  - изменение логики фильтрации / scoring → тест на граничные случаи
  - исправление бага → тест, который воспроизводил бы этот баг
- **Обновлять существующие тесты** если изменился интерфейс (переименование кнопок, новые параметры функций, изменение формата вывода).

## README.md

Обновлять **в рамках той же задачи**, не откладывать на потом.

### Общие требования к README

- README — это клиентская витрина и рабочая инструкция для продукта **PlexLoader**, а не журнал внутренних решений.
- Перед крупной правкой README нужно сверить текст с текущим кодом, `.env.example`, `compose.yaml`, командами, клавиатурами и тестами.
- Не оставлять устаревшие режимы, legacy-совместимость и временные костыли, если они больше не нужны пользователю.
- Описывать пользовательские сценарии простым языком: поиск, скачивание, подписки, `/new`, Plex, `/status`, `/admin`, диагностика.
- Технические детали оставлять только там, где они помогают установить, настроить, диагностировать или развивать проект.
- Визуалы допустимы: Mermaid-схемы прямо в Markdown, SVG/PNG-диаграммы в репозитории, реальные скриншоты из бота. Не рисовать выдуманные скриншоты Telegram UI, которые могут не совпасть с фактическим интерфейсом.

| Что изменилось | Какой раздел README |
|---|---|
| Кнопки или структура админ-панели | «Админ-панель `/admin`» |
| Новая команда бота | «Команды бота» |
| Новая переменная окружения | Соответствующий раздел «Настройка» |
| Новые тест-классы или покрытие | «Разработка и тесты» → список покрытия |
| Изменение поведения диагностики | «Админ-панель» → блок «Диагностика» |
| Изменение блока новинок | «Новинки фильмов и мультфильмов» |

## Карта структуры бота

- `docs/bot-structure.md` — быстрый навигатор по модулям, handlers, callback namespaces, state-файлам и тестам.
- При любом изменении в проекте проверять, нужно ли обновить `docs/bot-structure.md`.
- Обновлять обязательно в той же задаче, если менялись команды, callback-data, пользовательские флоу, фоновые циклы, JSON-состояние, переменные окружения, интеграции, установщик или ответственность модулей.
- Если изменение локальное и не меняет карту маршрутов, отдельная правка `docs/bot-structure.md` не нужна.

## Чеклист перед завершением задачи

- [ ] Тесты запущены и все зелёные
- [ ] Новые тесты написаны (если добавлялась функциональность)
- [ ] Существующие тесты обновлены (если менялся интерфейс)
- [ ] README обновлён в затронутых разделах
- [ ] `docs/bot-structure.md` проверен/обновлён (если менялась структура бота)

## Правила кнопок (InlineKeyboard)

### Какая кнопка для какой ситуации

| Кнопка | callback_data | Когда добавлять |
|---|---|---|
| `✖️ Закрыть` | `task:close:` | В **каждом** финальном экране: список задач, детали задачи, сообщения об ошибках — везде, где нет следующего шага |
| `❌ Отмена` | `srch:cancel` | Только внутри активного ConversationHandler (поиск, настройки) — удаляет сообщение и показывает «Отменено» |
| `⬅️ Назад` | зависит от контекста | Переход на предыдущий экран внутри одного флоу (диалог подтверждения, выбор трекера и т.п.) |
| `🔄 Повторить` / `🔄 Попробовать снова` | `srch:retry` | На экранах ошибок поиска — перезапускает последний поисковый запрос |

### Обязательные правила

1. **Промежуточные состояния без кнопок запрещены.**  
   Если для действия нужен сетевой запрос (fetch задачи, список задач), не показывай «Загружаю…» без клавиатуры. Либо покажи подтверждение сразу (без fetch), либо оставь предыдущие кнопки до завершения загрузки.

2. **Каждый экран с ошибкой должен иметь как минимум две кнопки:**  
   `🔄 Попробовать снова` + `✖️ Закрыть` → используй `_search_error_keyboard()` для ошибок поиска.

3. **Список задач и детали задачи** всегда оканчиваются кнопкой `✖️ Закрыть` (`task:close:`).

4. **Диалоги подтверждения** (удаление, очистка кэша и т.п.) оканчиваются `⬅️ Назад` (не «Закрыть»), потому что пользователь ожидает вернуться к предыдущему экрану.

5. **Финальный экран** (задача добавлена, задача удалена, операция завершена) — нет кнопки «Назад»; используй `✖️ Закрыть` если нет следующего логичного шага.

### Поведение после нажатия «Закрыть» / «Отмена»

Оба действия **удаляют** сообщение с кнопками **и** отправляют короткое авто-удаляемое уведомление (через `_send_auto_delete`, исчезает через 3 сек):

| Кнопка | Текст уведомления |
|---|---|
| `✖️ Закрыть` | «Закрыто» |
| `❌ Отмена` | «Отменено» |

Это уведомление нужно, чтобы пользователь видел отклик — иначе кажется что кнопка не сработала.  
**Всегда добавляй вызов `asyncio.create_task(_send_auto_delete(context.bot, chat_id, "Закрыто"))` после удаления сообщения.**

### Callback-обработчики «закрыть»

- `task:close:` — обрабатывается в `task_callback` (глобальный хендлер, работает в любом состоянии); удаляет сообщение + «Закрыто»
- `srch:cancel` — обрабатывается внутри ConversationHandler (только когда разговор активен); удаляет сообщение + «Отменено»
- `admin:close` — обрабатывается в `admin_callback` (только для администратора); удаляет сообщение + «Закрыто»

Добавляй новые «закрыть»-кнопки через `task:close:` — он уже зарегистрирован глобально.

## Структура проекта

| Файл | Назначение |
|---|---|
| `bot.py` | Telegram-обработчики, точка входа |
| `keyboards.py` | Inline-клавиатуры и callback-константы |
| `movie_discovery.py` | Фильтрация и скоринг новинок (`/new`) |
| `kinopoisk.py` | Клиент KP API (kinopoiskapiunofficial.tech) |
| `diagnostics.py` | Диагностика внешних сервисов для `/admin` |
| `state_store.py` | Хранение состояния в JSON-файлах |
| `rutracker.py` | Клиент Rutracker |
| `jackett.py` | Клиент Jackett |
| `tests/` | Юнит-тесты (pytest) |

## Диагностические логи

Когда что-то идёт не так на проде — искать в логах эти маркеры (logger name: `tg_torrent_drop`).

### Уведомления о завершении задач (`_run_task_notifications_once`)

- `Recipient skipped (failures cap) task=... chat=... failures=N/3 key=done` — счётчик failures исчерпан, push не отправлен. Решение: «🔄 Сбросить счётчики» в `/admin`.
- `Task notification failed (permanent: <label>) chat_id=... attempt=N/3` — отправка не удалась. `label`:
  - `blocked` — бот заблокирован пользователем
  - `chat_not_found` — чат удалён или `user is deactivated`
  - `message_format_bug` — наш баг в формате сообщения (НЕ считается против chat'а)
  - `permanent` — неизвестная ошибка, treat as permanent
- `Task notification deferred (transient: <label>) chat_id=... — will retry` — transient ошибка, счётчик НЕ растёт. INFO для `rate_limit`/`timeout`/`network`, ERROR для `message_format_bug`.

### Plex polling (`_plex_poll_after_finish` / `_plex_poll_lookup_target`)

- `Plex polling started task_id=... title=... kind=... chat_ids=[...]` — запуск (после finished).
- `Plex torrent rules prepared: hints=N` — до добавления `.torrent` в Download Station подготовлены постоянные правила `.plexmatch` по путям из torrent-файла; для файлов с несколькими сериями сохранены точные подсказки. Ошибка подготовки не запускает задачу и не обходит защиту через magnet. У magnet без метаданных ранняя подготовка не гарантируется.
- `Plex torrent paths restored: files=N` — после публикации правил восстановлены исходные torrent-имена ранее переименованных видео, чтобы Download Station мог проверить старые данные; сами видео не копируются и не перемещаются.
- `Plex episode match hints task_id=... hints=N` — после завершения проверены постоянные правила для `Sxx.Eyy` и точные исключения; `N` считает добавленные/изменённые директивы, а не покрытые файлы. Затем запрашивается сканирование TV-библиотеки и проверяется фактический сезон и номер каждой серии по пути файла. В историю пишется `plex_match_hints` с `hint_count`.
- `Plex episode match hints failed task_id=...` — подготовка `.plexmatch` не удалась (файлы завершённого сериала недоступны, противоречащая пользовательская подсказка, повреждённый управляемый блок или права записи); lookup не выполняется, задача остаётся доступной для повтора после исправления причины. Пользовательские правила и видео не перезаписываются.
- `Plex scan deferred task_id=...` — сканирование TV-библиотеки не стартовало; перед lookup запрос повторяется в следующей попытке. Если сканирование не стартовало за всё окно ожидания, `plex_done` не выставляется и проверка остаётся доступной для повтора. Неожиданная ошибка polling также не завершает проверку навсегда.
- Явные `norm_apply`/`norm_skip` запускают новую Plex-проверку даже после прежнего found/timeout: сбрасываются только `plex_done` и per-chat `plex_poll`, обычные уведомления о задаче сохраняются. Новая попытка снова сканирует TV-библиотеку и может повторно прислать результат Plex-проверки.
- `Plex lookup: ignoring stale season ... expected_season=...` — путь найден в другом сезоне; такой матч не отправляет успешное уведомление.
- `Plex polling: found 'TITLE' after N attempt(s)` — нашли контент в Plex, шлём push. Для сериала Plex подтвердил ожидаемые пути в нужном сезоне с правильными номерами серий: наличие одной старой серии или пути под неверным episode index не считается успехом. Очистка прежних ошибочных записей этим маркером не подтверждается.
- `Plex lookup: series show not found query=... year=... shows_cached=N` — show не нашёлся в кэше TV-секции. Проверить: 1) подключена ли секция в Plex, 2) совпадает ли normalised title (`_normalize_movie_title`), 3) если ничего не помогает — посмотреть `_plex_shows_library.keys()` через debug.
- `Plex lookup: show 'X' found but season N missing (have: [...])` — show нашёлся, но нужного сезона ещё нет в Plex (новый сезон ещё не вышел, либо файл не индексирован).
- `Plex lookup: movie not found task_title=... meta_title=... year=... movies_cached=N` — для фильмов: ни canonical, ни substring lookup не сработали.
- `Plex poll: failed to send found-notification chat_id=...` — push нашёлся, но send_message упал. Смотреть `Task notification failed/deferred` рядом — обычно та же причина (rate-limit / blocked / format-bug).

### Докачать серии и сезоны (`/seasons`)

- `series_continue: metadata totals show=... rating_key=... cached_tmdb=N cached_tvmaze=N live_tmdb=N live_tvmaze=N selected=N conflicts=N` — сбор стартовавших сезонов для missing-проверки. Если `selected` меньше ожидаемого количества сезонов, смотреть `cached_*` vs `live_*`: старый/частичный кэш может быть отброшен TTL или `__version__`, будущие сезоны с нулём вышедших серий не попадают в список, а `conflicts>0` означает, что сезон не скрыт, но количество серий спорит между TMDB и TVMaze.

### Pending downloads (`_run_pending_downloads_once`)

- `Pending download queued: id=... title=... chat_id=...` — задача поставлена в очередь.
- `Pending download retry failed: id=... attempts=N err=...` — фоновая попытка не сработала.
- `Pending download succeeded: id=... task_id=... method=...` — успех, push отправлен.

### Скачивание через Jackett (`_download_and_add`)

- `Jackett download failed (...), trying rutracker_client direct: topic_id=...` — fallback на прямой Rutracker.
- `rutracker_client direct also failed: ... — falling back` — fallback тоже не сработал, идём на re-search / magnet.
- `Download failed for index=N: <error>` — финальная ошибка, юзеру показана кнопка retry/queue.

### Jackett Guardian (`_jackett_warmup_loop` / `_jackett_guardian_loop`)

- `jackett_guard: loop started` — запущен targeted retry для проблемных Jackett-индексеров.
- `jackett_guard: targeted retry indexers=...` — Guardian проверяет конкретные индексеры, у которых наступил `next_retry`.
- `jackett_guard: retry skipped before search reason=busy` — Jackett занят пользовательским поиском/скачиванием, targeted retry пропущен без влияния на пользователя.
- `jackett_guard: warmup events=indexer:state,...` — warmup/guardian изменил состояние индексера (`recovered`, `degraded`, `quarantined`, `manual_required`).

### Movie discovery (`_movie_discovery_loop` / `_refresh_movie_discovery_cache` / `_run_movie_discovery_notifications`)

Все маркеры начинаются с `movie_discovery:` — `docker logs tg_torrent_drop | grep movie_discovery:` даёт полную цепочку refresh → notify → render.

- `movie_discovery: loop started — first refresh now, interval=Nh` — старт фонового цикла. Один раз на запуск бота.
- `movie_discovery: first refresh after startup BEGIN/DONE` — границы самого первого refresh после старта. Между BEGIN и DONE может быть несколько строк refresh/notify.
- `movie_discovery: refresh started prev_cards=N rutracker_paused=bool jackett=bool` — старт refresh. `rutracker_paused=True` относится только к прямому клиенту. Успешный поиск RuTracker через Jackett от паузы не зависит.
- `movie_discovery: rutracker direct_enabled=… direct_errors=N jackett_ok=N jackett_reports=N jackett_served=N direct_calls=N direct_paused=N` — число успешных отчётов RuTracker, всего отчётов, запросов с подтверждённым ответом или раздачами через Jackett, обращений к прямому клиенту и пропусков из-за паузы. `direct_errors` учитывает только ошибки вызовов. При четырёх успешных запросах ожидаются `jackett_served=4 direct_calls=0 direct_paused=0`.
- `Rutracker direct login: status=… page=… challenge=… captcha=… redirects=N stage=… evidence=…` — этап прямого входа. `index` проверяет сессию, `form` получает форму, `submit` отправляет данные, `verify` проверяет результат. `evidence=header` означает заголовок `cf-mitigated: challenge`, `html` — признаки в HTML, `none` — признаков проверки браузера нет. При блокировке на этапе `form` пароль не отправлялся. `Rutracker direct cooldown: reason=… seconds=N` — причина и длительность паузы.
- `movie_discovery: sources fetched jackett_raw=N rutracker_raw=N accepted=N errors=jackett:N,rutracker:N` — сколько релизов отдали источники, сколько прошло первичные фильтры, какие источники упали с ошибкой.
- `movie_discovery: cache built cards=N prev_cards=N added=N removed=N top10=[title=kp,…]` — финальный кэш перед записью на диск, состав топ-10. Сравни с предыдущим refresh.
- `movie_discovery: cards diff added_kp=… removed_kp=…` — точечный diff kp_id. **Главное место для разбора race / transient ошибок.** Если в одном refresh kp_id есть, а в следующем убрался — найди что упало в `sources fetched`.
- `movie_discovery: Jackett missing RuTracker report for …` — индексер ожидался, но для этого запроса нет ни статуса, ни раздач RuTracker. При включённом трекере возможен резервный прямой запрос.
- `movie_discovery: query 'YYYY 1080p' unavailable sources=...` — общий сбой Jackett (`*`) или прямого поиска (`@direct`) без рабочего Jackett.
- `movie_discovery: supplemented N releases from prev cache failed_by_query=...` — восстановление по источнику и запросу до 24 часов от последнего получения. Успешный пустой ответ не дополняется.
- `movie_discovery: tracker_stats=...` — по каждому трекеру видны полученные раздачи, отсечение лимитом 100 на запрос, прохождение фильтров, восстановление, дедупликация, исключение из рейтинга, уникальные кандидаты до КП и ошибки.
- `movie_discovery: KP run=... daily=...` — запросы за цикл и за сутки. `deferred` показывает число отложенных поисков при ошибках КП или исчерпании лимита. `legacy_estimate` учитывает оценку до перехода на прямой подсчёт.
- `movie_discovery: Jackett guard marks indexers unready enabled=... disabled=... manual=...` — Guardian добавил память о проблемных индексерах к текущему refresh. `enabled` влияет на `/new` и ready/recovery, `disabled` info-only.
- `movie_discovery: degraded cache rejected, keeping previous cache prev_cards=X new_cards=Y ...` — новый refresh деградировал и построил подозрительно короткий список; хороший прошлый кэш сохранён, а failure-сигналы записаны для retry/backoff.
- `movie_discovery: indexer=X query='Y' elapsed_ms=N results=N outcome=...` — результат отдельного запроса трекера. При тайм-ауте следующие запросы этого сбора пропускаются, в `tracker_stats` видны `timeouts`, `paused` и `max_ms`.
- `movie_discovery: Jackett indexer 'X' failed for 'Y' (status=N results=N) — will supplement from prev` — восстановление по трекеру X и запросу Y, включая пропуски во время паузы Guardian.
- `movie_discovery: failed indexers not in rating (info-only, no retry): [...]` — список индексеров что упали, но юзер их отключил в `/admin → 🎬 Трекеры новинок`. Их failures **не считаются** degradation — лог есть, но retry не запускается, ready signal не блокируется. Пример: `noname-club` без FlareSolverr навсегда вернёт error.
- Admin ready notification теперь делит failures на две группы: **⚠️ Индексеры рейтинга с проблемами** (gates ready пока backoff не исчерпан) и **ℹ️ Прочие индексеры (не влияют на /new)** (info-only, никогда не блокируют ready).
- `movie_discovery: degraded refresh (streak=N, failed_specs=...) — retry in Xs` — частичная неудача обнаружена, следующий refresh **opportunistically** через 3 → 10 → 30 мин (вместо обычных 12ч). После 3 неудач возвращаемся к 12ч интервалу — нет смысла долбить упавший источник вечно.
- `movie_discovery: recovered after N failed refreshes` — успешный refresh после серии деградаций → админ получает push «✅ Поиск восстановился после N неудачных попыток».
- **Админ-нотификации**: «✅ Поиск разогрет, бот полноценно функционирует» — первый успешный refresh после старта бота (один раз за процесс). «✅ Поиск восстановился после N неудачных попыток» — после streak ≥ 1 неудачного refresh'а.
- `movie_discovery: notify start subscribers=N top10_kp=[…]` — начали рассылку, какой топ-10 берётся.
- `movie_discovery: notify chat=N candidates=N kp_ids=[…]` — что собрался пушить конкретному пользователю (с учётом его notified/shown флагов + consensus C-lite через prev_top10).
- `movie_discovery: notify chat=N no_new (all top10 already notified/shown)` — нечего пушить, пользователь всё уже видел.
- `movie_discovery: notify skipped — first refresh after startup` — Layer A защиты от ложных push'ей: при первом обновлении без сохранённого топ-10 бот ждёт подтверждения. Если есть предыдущая десятка, на старте возможна отправка подтверждённых фильмов.
- `movie_discovery: notify skipped — degraded refresh` — push подавлен, потому что текущий refresh имеет gating-деградацию (`last_failed_specs` или enabled-indexer failures). Пользователь не получает уведомление по неполному/восполненному снимку.
- `movie_discovery: notify skipped — regression detected removed_pct=X% prev_top10=N current_common=M` — Layer B: новый top-10 потерял слишком много фильмов из прошлого top-10 (>60%). Признак нестабильного refresh (Jackett прогревается дольше одного цикла / временный сбой одного из источников). Push подавлен целиком.
- `movie_discovery: notify sent chat=N pushed=N kp_ids=[…]` — успешная отправка, `notified_at` обновлён.
- `movie_discovery: notify failed chat=N candidates=N kp_ids=[…]` — отправка упала, `notified_at` НЕ обновлён (попробуем ещё раз на следующем рефреше).
- `movie_discovery: /new render path=… chat=N cache_cards=N available=N shown=N confirmed=N delivered=… top10_kp=[…]` — доступные карточки с раздачами, показанные фильмы, пересечение с предыдущей десяткой и результат отправки. При `delivered=False` история показов не меняется. Возможные пути — `command`, `refresh_callback`, `open_callback`, `back`.
- `movie_discovery: /new render path=open_callback_snapshot` — открытие сохранённого состава уведомления. Его карточки могут отличаться от текущего рейтинга.

**Как проверить расхождение списка с уведомлением**

1. Найди `notify sent chat=<твой_chat_id>` с нужным kp_id.
2. Проверь `render path=open_callback_snapshot` после клика. При отсутствии снимка проверь `render path=open_callback` для того же чата.
3. Если kp_id отсутствует, сопоставь `cards diff removed_kp`, `sources fetched` и статусы обоих способов доступа к RuTracker между отправкой и открытием.

### Когда найден новый баг — сюда же

Если выяснили причину «почему что-то не работало» по логам, и логи помогли — стоит добавить новый маркер в этот список. Лог-строки в коде живут вместе с фичей, эта таблица — оглавление для будущих сессий.

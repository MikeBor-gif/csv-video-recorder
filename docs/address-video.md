[← Чистая установка](clean-install.md) · [README](../README.md) · [Рекордер →](recorder.md)

# Task 5: видео ввода адреса с QWFV

`capture_address_video.py` выбирает компании без доступного видео, дополняет отсутствующие компоненты адреса из Impressum, открывает Magento checkout и записывает только ввод адреса. Запись отправляется в существующий `POST /upload`; сервер upsert-ит `videos`.

Для нового компьютера начните с [чистой установки из Git](clean-install.md): там приведены prerequisites, установщик, ручной путь и последовательность первого запуска с собственным ключом. Ниже — полный контракт CLI и подробности адресного сценария.

## Установка на Windows

Нужны Python **3.11+**, Docker Desktop и видимый рабочий стол. Основной backend переиспользует Browser-Use 1.0.6 из Task 4. Старые инструменты сохраняют свой Python 3.9; новый CLI на 3.9 не запускается. Playwright 1.63.0 закреплён для Python >=3.11.

Выполняйте команды отдельно из корня проекта. Установка venv одинакова для cmd и PowerShell; активация не нужна. Далее сокращённое `python` означает `.venv-task5\Scripts\python.exe`:

```powershell
py -3.12 -m venv .venv-task5
.venv-task5\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv-task5\Scripts\python.exe -m playwright install chromium
.venv-task5\Scripts\python.exe -m pip check
```

На Linux для установки `mod-wsgi` нужны Apache headers/compiler, как для прежних задач. Headed CLI запускается на машине с графическим сеансом; обычный контейнер `web` предназначен для сервиса, не для показа браузера.

Скачайте [QWFV ZIP 1.0.0](https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip) и распакуйте:

```powershell
Invoke-WebRequest -Uri 'https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip' -OutFile "$env:TEMP/qwfv-integration.zip"
Expand-Archive -LiteralPath "$env:TEMP/qwfv-integration.zip" -DestinationPath extensions/qwfv-integration-chrome-extension-1.0.0
```

В указанной папке должен лежать `manifest.json`, не ещё одна вложенная папка. Проверенная поставка: name `qWFV`, version `1.0`, SHA256 ZIP `bda453cca098bb5d283ba100308b4526c04b565311e981613b683ce5c65449d3`.

Запустите сервер с дополнительным доступом к той же PostgreSQL с хоста:

```powershell
docker compose -f docker-compose.yml -f docker-compose.qwfv.yml up --build -d --wait
```

Override публикует **только** `127.0.0.1:55432` → `db:5432`. Основной Compose без override по-прежнему не публикует БД. Имена сервисов, тома и порт web `8000:80` сохранены. Другой host port задаётся `QWFV_DB_PORT`; DB_PORT для CLI должен совпадать с ним.

Скопируйте `.env.example` в `.env` только если файла ещё нет. Существующий файл отредактируйте, сохранив ключ. Заполните `DB_NAME`, `DB_USER`, `DB_PASSWORD` значениями того же Compose и `DEEPSEEK_API_KEY`. Для локального CLI задайте:

```powershell
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '55432'
```

Внутри `web` адрес БД остаётся `db:5432`; контейнерные environment settings имеют приоритет над `.env`. Ключ и пароль не указываются в CLI-аргументах, Git или results.

Импорт компаний выполняется через [Task 3](companies.md). Наличие `status=0` после enrichment не гарантирует заполненные отдельные postcode/city/street/house_no: Task 5 проверяет сами компоненты.

## Запуск

```powershell
python capture_address_video.py --company "Название компании" --server http://127.0.0.1:8000
python capture_address_video.py --limit 2 --stop-on-first
```

Первый пример обрабатывает одну компанию. Второй обрабатывает до двух компаний в порядке id и останавливается после первого полностью успешного опубликованного видео. Ошибка или неполный адрес не считаются первым успехом.

| CLI | Переменная окружения | По умолчанию |
|---|---|---|
| --check-config | — | Read-only диагностика; без браузера/LLM/записи |
| --company | QWFV_COMPANY | Все нуждающиеся в видео |
| --limit | QWFV_LIMIT | Без ограничения |
| --extension-dir | QWFV_EXTENSION_DIR | extensions/qwfv-integration-chrome-extension-1.0.0 |
| --profile-dir | QWFV_PROFILE_DIR | qwfv_profiles/default |
| --server | QWFV_SERVER | http://127.0.0.1:8000 |
| --video-dir | QWFV_VIDEO_DIR | address_videos |
| --output | QWFV_OUTPUT | address_results.json |
| --env-file | QWFV_ENV_FILE | .env |
| --width / --height | QWFV_WIDTH / QWFV_HEIGHT | 1280 / 720 |
| --timeout | QWFV_TIMEOUT | 240 секунд на checkout; отдельно тот же предел на запись |
| --max-steps | QWFV_MAX_STEPS | 50 |
| --autofill-timeout | QWFV_AUTOFILL_TIMEOUT | 3 секунды |
| --suggestion-timeout | QWFV_SUGGESTION_TIMEOUT | 3 секунды после полного набора |
| --suggestion-selector | QWFV_SUGGESTION_SELECTOR | .q-autocomplete-suggestions .q-autocomplete-suggestion |
| --checkout-model | QWFV_CHECKOUT_MODEL | deepseek-flash |
| --stop-on-first / --no-stop-on-first | QWFV_STOP_ON_FIRST | false |

Приоритет: CLI → environment → `.env` → defaults. `QWFV_LOG_LEVEL=DEBUG` включает журнал этапов и пауз без HTTP authorization/body. `DEEPSEEK_MODEL` относится к Impressum, `QWFV_CHECKOUT_MODEL` — к агенту checkout.

## Поведение и границы

Видео доступно при существующей `videos` строке с непустым после trim `video_url`. Такая компания пропускается, даже если передана через --company. Empty/whitespace URL считаются отсутствием видео — это уточнение текстового определения §2 PDF относительно его более узкого SQL-примера.

Отсутствует любой из четырёх компонентов адреса — повторяется Task 3 Impressum extraction. Компоненты берутся из nested `raw_json.postal_address`, а не разбираются из объединённой строки. Непустые поля не затираются; optimistic updated_at защищает от конкурентного CSV import. Ведущие нули postcode и суффиксы номера сохраняются. Если объединённый адрес неполный, устанавливается `CompanyStatus.ADDRESS_INCOMPLETE=3`, запись пропускается.

Основной backend использует DeepSeek **также для навигации Task 4**, даже при полном адресе. При полном адресе Impressum/API extraction не вызывается; это отражено отдельно от `checkout_agent_used`. Формулировка PDF «ключ только для Impressum» буквально не выполняется этим разрешённым PDF вариантом Browser-Use. Детерминированный backend для Python 3.9 не реализован.

Браузер всегда bundled Chromium, headed, `launch_persistent_context`. Флаги Chrome/Edge/headless и MAGENTO_CHANNEL не наследуются. Profile сохраняется и повторно используется; не удаляйте активный profile и не запускайте два процесса с ним одновременно. Последовательная обработка компаний не является распределённой очередью.

У исходного QWFV manifest **нет service worker**. Проверка подтверждает исполнение именно extension isolated world через CDP, его id/manifest, CSS-ресурс и `qautocomplete=on` у целевых postcode/city/street. Если будущая поставка объявит worker, проверяется и worker этого id. Отсутствующий worker у content-only архива не считается ошибкой и не выдаётся за выполненный буквальный пункт PDF.

Task 4 заканчивает на пустой форме с независимой Magento-корзиной и актуальным подтверждённым PNG. Task 5 получает конкретную выбранную Page внутри ещё живого context, проверяет controls/расширение, очищает сохранённые значения и начинает per-page Screencast. Старый PNG не используется как подтверждение заполненного адреса.

В записи: Deutschland → postcode → ожидание целевого city autofill → при необходимости city по буквам → street по буквам → house_no. После выбора страны controls разрешаются заново и до ввода postcode повторно подтверждается подключение того же QWFV через isolated world, CSS и `qautocomplete=on` на актуальных полях. Ожидание подключения ограничено общим deadline detector; при отказе возвращается `extension_not_loaded`, видео не публикуется. Между буквами города/улицы пауза 500–700 мс; после каждой буквы проверяется список. Первая точная подсказка выбирается мышью, дальнейший набор прекращается. Совпадение — trim/casefold, не substring. Номер добавляется в конец выбранной улицы с пробелом, либо в отдельный control. Перед камерой фактический viewport восстанавливается и проверяется по innerWidth/innerHeight: агентский CDP screenshot может оставлять другую высоту. Запись содержит собственные курсор/ореол/ripple без встроенных selector/input/output-подписей. Активное поле выводится в видимую область. После завершения виден итоговый кадр; заказ не отправляется, email/name/phone/payment не вводятся. Если без них пройти невозможно, возвращается ошибка/блокировка без вымышленных данных.

Неподдерживаемая разметка, неоднозначные billing/shipping controls, отсутствующая целевая подсказка и неверный autofill не превращаются в success. Script не имитирует расширение, не переписывает DOM/CSS формы и не записывает cart в localStorage. Защиты Cloudflare/CAPTCHA/login дают отдельный исход.

## Результат и повторный запуск

UTF-8 JSON сохраняется атомарно после каждой компании; включает company_name/id, status, company_status, video_path/url, address_source, country, city_autofilled, city_suggested, street_suggested, extension evidence, checkout diagnostics, error, timings. Файлы имеют уникальное безопасное имя, без zoom sidecar.

Основные status: `success`, `skipped_existing`, `address_incomplete`, `configuration_error`, `no_website`, `blocked`, `platform_mismatch`, `checkout_not_reached`, `extension_not_loaded`, `address_form_not_supported`, `address_entry_failed`, `recording_failed`, `upload_failed`, `db_update_failed`, `conflict`, `cancelled`, `error`. Они отдельны от числового companies.status 0–5.

Upload и последующий company update не являются общей транзакцией. При уже опубликованном видео и ошибке company update URL сохраняется с `published=true`, видео не удаляется. После сетевого timeout проверяется DB и SHA256 опубликованных байтов относительно текущего файла; чужой параллельный ролик и явный HTTP rejection не считаются успехом. Повторной слепой отправки нет. Следующий запуск пропускает уже доступный URL. Локальный diagnostic WebM от неуспешного ввода не загружается как успешный результат.

Exit codes: 0 — нет failures/нет работы; 1 — есть failed/blocked/incomplete/conflict; 2 — глобальная ошибка конфигурации/старта; 130 — прерывание. Существование JSON само по себе не доказывает успех.

## Проверки

Без DeepSeek и без изменения пользовательских companies:

```powershell
python scripts/verify_address_video.py --extension-dir extensions/qwfv-integration-chrome-extension-1.0.0 --video-qa
python scripts/verify_magento_cart.py
```

Default verifier проверяет локальные DOM fixtures, реальные keyboard/click события, delayed autofill, timing, настоящий persistent Chromium, QWFV activation и завершение WebM. При переданном extension-dir он проверяет реальный ZIP; без него проверяет negative extension case. `LOCAL ADDRESS VIDEO CHECKS PASSED` не является live-приёмкой Magento или qaddress suggestions. Без `--video-qa` проверка декодированных кадров явно отмечается NOT RUN. С `--video-qa` обязательны ffmpeg и ffprobe в PATH: проверяются фазы ввода, dropdown, курсор/ореол/ripple, отсутствие технической панели, регрессия стороннего CDP viewport 1280×1400. В чистом Git-клоне 5 декабря 2026 полный verifier дал **154 passed**, `VIDEO QA: PASSED` (118 address checks + 36 delivery checks). В отдельном Docker-проекте серверный набор дал **405 passed**, 89 browser tests deselected. [Проверка установки и реальные повторы](clean-install.md#проверенная-поставка-5-декабря-2026) описаны отдельно; пропущенные browser tests этим серверным прогоном не подтверждаются.

Явный live opt-in с API-расходами, записью БД и upload:

```powershell
python scripts/verify_address_video.py --live --extension-dir extensions/qwfv-integration-chrome-extension-1.0.0 --company "Название компании" --server http://127.0.0.1:8000
```

DB tests выполнять последовательно с остальными suites: они используют общую изолированную `<DB_NAME>_test`:

```powershell
docker compose exec -T web python -m pytest tests/test_address_video_data.py -q
docker compose exec -T web python -m unittest discover -s tests -v
```

Для live-приёмки нужны настоящий Magento, настоящий QWFV dropdown и просмотр WebM: первый кадр уже с формой, курсор/клики видны, DE до postcode, обе ветки city, street выбран мышью, номер введён, заказ не отправлен, URL проигрывается и повторный запуск пропускает компанию. Skip, mock dropdown или blocked сайт не заменяют этот результат.

## Повторить две демонстрации

Нужны собственный DeepSeek API key и доступные реальные магазины. Навигация вызывает платный API. Пример CSV содержит полные публичные адреса, поэтому Impressum в этих двух запусках не вызывается. Внешний сайт или антибот могут дать отказ — это не успешная приёмка.

### 1. Настроить .env и сервер

Создайте `.env` только при его отсутствии. Для **cmd**:

```bat
if not exist .env copy .env.example .env
notepad .env
```

Для **PowerShell**:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Сохраните свой ключ и DB-параметры. Для нового локального Compose подходят значения ниже; для уже существующей БД используйте её реквизиты. Изменение `.env` не меняет пароль уже созданного PostgreSQL-тома.

```dotenv
DB_HOST=127.0.0.1
DB_PORT=55432
DB_NAME=videos
DB_USER=video_user
DB_PASSWORD=video_pass
DEEPSEEK_API_KEY=ваш_собственный_ключ
```

`video_pass` — пример локального пароля из Compose, не API key. Не публикуйте `.env`. Ранее заданные в терминале переменные имеют приоритет над файлом: согласуйте их с `.env`.

```bat
docker compose -f docker-compose.yml -f docker-compose.qwfv.yml up -d --build --wait
curl.exe --noproxy "*" http://127.0.0.1:8000/health
.venv-task5\Scripts\python.exe capture_address_video.py --check-config
```

Ожидается READY: 5/5. Проверяются runtime, manifest, наличие ключа, доступность требуемых колонок companies/videos и `/health`; действительность ключа через API не проверяется. До READY исправьте перечисленные ошибки.

Если задаёте переменные вместо `.env`, синтаксис **cmd**:

```bat
set "DB_HOST=127.0.0.1"
set "DB_PORT=55432"
set "DB_NAME=videos"
set "DB_USER=video_user"
set "DB_PASSWORD=video_pass"
```

Эквивалент для **PowerShell**:

```powershell
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '55432'
$env:DB_NAME = 'videos'
$env:DB_USER = 'video_user'
$env:DB_PASSWORD = 'video_pass'
```

Ключ безопаснее сохранить в `.env`, а не вводить в историю команд.

### 2. Подготовить и импортировать компании

Выберите новый run label для каждой новой записи. Команды одинаковы для cmd и PowerShell. Если `review-01` уже использовали, замените его во всех командах. Helper только создаёт CSV и отказывается перезаписывать существующий файл.

```bat
.venv-task5\Scripts\python.exe scripts/prepare_address_demo.py --run-label review-01 --output address_videos/demo-review-01.csv
curl.exe --noproxy "*" -F "file=@address_videos/demo-review-01.csv" http://127.0.0.1:8000/upload_companies
```

Ожидаются две импортированные компании: `Task5 Rupp review-01` и `Task5 Schmuck review-01`. Базовый [task5_demo_companies.csv](../task5_demo_companies.csv) также можно импортировать напрямую; уже готовые компании будут пропущены. Старые videos удалять не нужно.

### 3. Выполнить живые записи

```bat
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Rupp review-01" --limit 1 --profile-dir qwfv_profiles/review-01 --output address_results_review_rupp.json
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Schmuck review-01" --limit 1 --profile-dir qwfv_profiles/review-01 --output address_results_review_schmuck.json
```

Дождитесь завершения каждого процесса; не управляйте его браузером вручную, не запускайте одновременно второй процесс с тем же profile. В JSON нужны `status=success`, `phase=done`, `company_status=0`, `published=true`, `error=null`, `cleanup_error=null`; в обеих ветках `street_suggested=true`. Для Rupp ожидается `city_suggested=true`, для Schmuck — `city_autofilled=true`. Смотрите реальные flags: магазины могут изменить поведение.

### 4. Просмотреть и повторить

Откройте полученный `video_url` в Chrome/Edge либо найдите компанию на http://127.0.0.1:8000/videos. Проверьте DE, postcode, город, dropdown улицы, номер и клики. Заказ не отправляется. `/companies` показывает адрес и числовой статус.

Повторите с **другим output**, чтобы сохранить первый результат:

```bat
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Rupp review-01" --limit 1 --output address_results_review_rupp_repeat.json
```

Ожидается `selected=0`, exit 0 и JSON `[]`: готовое видео пропущено без браузера, DeepSeek и upload. Для новой демонстрации подготовьте новый label.

## Переносимые демонстрации 2026-12-04

[Переносимые WebM и JSON](../README.md#посмотреть-результат) получены новым Python 3.12 venv с настоящими Magento/QWFV. Они записаны до последующих исправлений multiline street и country autocomplete и показывают основной сценарий:

| Компания | Ветка | Запись | Итог |
|---|---|---|---|
| Task5 Rupp employer-20261204-final, id 34 | Город из подсказки мышью | 1280×720, 8.08 с, 294435 байт | success, company status=0 |
| Task5 Schmuck employer-20261204-final, id 35 | Автозаполнение города | 1280×720, 5.96 с, 220957 байт | success, company status=0 |

В обоих случаях street_suggested=true, published=true, error/cleanup_error=null. Просмотрены реальные кадры и последовательность ввода: технической панели и серой полосы нет. Заказ не отправлен. HTTP 200 и SHA256 совпадения локального/опубликованного файла подтверждены после пересоздания web. Адреса в БД сохранены; повторные CLI дали selected=0. Хеши — в [results.example.json](demo/task5/results.example.json); video_path относительный, localhost URL относится к серверу автора.

Первый финальный заход Schmuck остановлен visual gate: агент отметил штатную кнопку приватности как помеху. Один повтор с неизменённым gate завершился успехом. Это зависимость навигации от агента, а не гарантия одинакового исхода каждого запроса. Дефект высокого CDP viewport исправлен и воспроизведён регрессионным тестом; дефектные записи не включены в поставку.

Исторические nutrimmun/Cloudflare и Barolo/Shopware дали blocked/platform_mismatch и не считаются успешной приёмкой. Пользовательское видео id 31 и прежние записи сохранены.

### Дополнительные live-прогоны после исправлений controls

На новых профилях 2026-12-04 дополнительно проверены три других сайта:

| Сайт | Адрес | Ветка города | Результат |
|---|---|---|---|
| samenfest.de | Собственный адрес компании из Impressum | Autofill | success, 1280×720, 4.48 с |
| magento2-demo.magebit.com | Заданный тестовый немецкий адрес | Mouse suggestion | success, 1280×720, 8.12 с |
| demo.hyva.io | Заданный тестовый немецкий адрес | Mouse suggestion | success, 1280×720, 8.08 с |

Для этих результатов подтверждены HTTP 200, SHA256 совпадение опубликованных и локальных байтов, полное декодирование, обновления БД и повторный selected=0. Новые записи не входят в переносимые Rupp/Schmuck WebM. На Samenfest extraction заполнил адрес в первом запуске, но лимита 35 шагов не хватило на обязательный preview; повтор с обычными 50 шагами завершился успехом, используя уже сохранённый адрес из БД. Обычный country select на этих магазинах не заменяет регрессионных проверок custom country autocomplete.

## Соответствие и границы приёмки

Таблица относится к поведению задания, а не объявляет устранёнными противоречия исходного PDF.

| Пункт задания / поведение | Реализация и проверка |
|---|---|
| Выбрать компании без готового video_url | company_data.select_for_address_video; DB tests; повтор обоих live selected=0 |
| Дополнить только missing address; неполный → status=3 | company_data + Impressum; leading-zero/conflict tests; полный адрес двух демо сохранён без extraction |
| Прежний checkout, один persistent headed Chromium | magento_cart_agent handoff; независимая Magento cart, текущая Page и PNG; оба live |
| Подтвердить реальное расширение QWFV | Manifest/id, isolated world, CSS, qautocomplete; повтор после country rerender; dropdown двух WebM |
| Записать адресную фазу | Page.screencast, фактический viewport, финализация; decoded-frame QA и реальные ролики |
| DE перед postcode; две ветки города | address_entry; timing/delayed-autofill tests; manual Rupp и auto Schmuck |
| Ввод 500–700 мс и mouse selection | timing fixtures, реальные suggestions; ввод прекращается при точной подсказке |
| Улица + номер, правильный итог, без submit | exact/decorated suggestions, house control/append, settle validation; финальные кадры |
| Курсор/ореол/ripple | address_video_overlay; hit-through/cleanup tests и декодированные кадры |
| UploadVideo, videos URL, companies.status/updated_at | Прежний API, 5 DB tests, 43 legacy unittest; live HTTP/hash/DB и сохранность после пересоздания web |
| Отказы не маскируются успехом | negative/timeout/cancel/conflict regressions; реальные blocked/platform_mismatch отдельно |
| Код, инструкция, sample run, per-company JSON | README, runbook, scripts/tests, переносимые docs/demo/task5 |

Три расхождения формулировок PDF согласованы выбранным подходом:

- **Runtime:** Task 5 работает на Python 3.11+, fresh install проверен на 3.12. Указанный PDF Playwright 1.63.0 сам требует >=3.10, а Browser-Use стек — 3.11+. Поддержка нового CLI на 3.9 не заявляется; прежние инструменты сохраняют прежние ограничения.
- **DeepSeek:** §4 разрешает Browser-Use из Task 4, но фраза §8 «ключ только для Impressum» несовместима с этим вариантом. Здесь Browser-Use использует платную навигацию. `impressum_api_called` и `checkout_agent_used` разделены; в двух демо false/true соответственно.
- **Worker:** исходный QWFV content-only manifest не объявляет service worker. Проверяется реальное подключение к полям; будущий manifest с worker потребует и его проверки.

## Диагностика

| Симптом | Действие |
|---|---|
| `$env:...` вызывает ошибку в cmd | Используйте `set "NAME=value"` или `.env`; `$env:` — PowerShell |
| missing DB_NAME/DB_USER/DB_PASSWORD | Заполните все DB_* той же БД и выполните --check-config |
| curl Empty reply from server | Проверьте /health, docker compose ps/logs; используйте curl.exe --noproxy "*" и /upload_companies |
| missing DeepSeek extra / SOCKS transport | Переустановите requirements-dev.txt в выбранном venv: httpx2[socks] входит в зависимости; --check-config выявляет missing socksio при SOCKS proxy |
| extension_not_loaded | Проверьте путь прямо к manifest.json и isolated-world/CSS/controls; worker=False допустим для этого архива |
| blocked / platform_mismatch | Нужен доступный Magento без CAPTCHA/login wall; защита не обходится |
| checkout_not_reached | Смотрите JSON: cart, актуальность PNG, visual_issues; success агента недостаточен |
| VIDEO QA NOT RUN | Запустите --video-qa с ffmpeg/ffprobe; обычный PASS не включает кадры |
| selected=0 | URL уже существует; подготовьте другой run label для новой записи |

## Историческая live-проверка 2026-12-01

Проверка выполнена в изолированной БД `videos_task5_acceptance` через существующий upload endpoint, с настоящими headed Chromium/QWFV и Magento. Две исходные компании основной БД не изменялись.

| Магазин | Результат | Ветка города | WebM |
|---|---|---|---|
| rupp-onlineshop.de | success, upload + company update | Город выбран из QWFV suggestion | 1280×720, 17.52 с |
| schmuckshopping.de | success, upload + company update | city_autofilled=true | 1280×720, 15.56 с |
| nutrimmun.de | blocked/Cloudflare после извлечения адреса | Форма не открылась | Не записывалось |
| senso-care.de | address_incomplete, company status=3 | Форма не открывалась | Не записывалось |

В обоих успешных случаях street_suggested=true, заказ не отправлялся, cleanup_error отсутствует. Просмотрены ввод адреса, выбор QWFV и курсор. Итоговые улицы в форме — Bahnhofstr. 101 и August-Bebel-Str. 99; исходные полные названия в БД сохранены. HTTP 200 и SHA256 подтвердили совпадение локальных и опубликованных файлов. Повторный CLI для успешной компании завершился с exit 0 и пустой выборкой, без запуска браузера/API/upload.

Локальные результаты сохранены в `address_results_verified.json`; WebM, profiles и logs исключены из Git. URL с портом 18000 относятся к изолированному проверочному серверу. Для него использовались свои QWFV_SERVER/DB_*; основной Compose web доступен на 8000.

## Ограничения идентичности и ожидания

`company_name` должен быть непустым и без внешних пробелов (включая табуляцию и NBSP). Иначе CLI возвращает `configuration_error` до Impressum, браузера и upload. Исправьте исходную строку компании: автоматическое обрезание могло бы объединить разные записи, поскольку upload-сервис обрезает имя, а выборка БД использует точное сравнение.

Обнаружение QWFV ограничено общим deadline, включая создание CDP-сессии и все запросы. Отсоединение сессии имеет отдельный лимит 0.5 с. При неоднозначном timeout загрузки проверка опубликованного файла выполняется в отдельном процессе с общим бюджетом 30 с, включая чтение локального файла; по истечении бюджета или отмене процесс завершается с ограниченным ожиданием очистки.

Impressum extraction и `UploadVideo` также выполняются в отдельных управляемых процессах. Общие бюджеты, включая запуск процесса: 240 с для extraction и 300 с для upload; отмена завершает локальный процесс с ограниченным ожиданием очистки до 0.7 с. Результат передаётся через временный JSON не более 1 MiB и принимается только после успешного завершения worker. Для Task 5 HTTP fetch выполняется внутри этого же процесса, без вложенных workers; DNS pinning, SSRF-защита, TLS, redirects и ограничение размера страницы сохраняются. Task 3 использует прежний fetch по умолчанию.

Отмена не откатывает уже принятый сервером upload или уже отправленный DeepSeek-запрос. `upload_warning` отмечает неопределённость публикации, автоматической повторной отправки нет. `impressum_api_called=null` означает, что прерванный worker не подтвердил, дошёл ли до API; это отличается от подтверждённого `false`.

Страна исходной компании и страна извлечённого адреса проверяются независимо до сохранения компонентов. Любая явно не немецкая страна останавливает обработку; пустое значение сохраняет прежнюю семантику отсутствующего сведения. Извлечённый `DE` не маскирует исходный `AT`.

После ошибки или отмены ввода остановка screencast имеет отдельный лимит 5 с, отключение визуальных эффектов — 1 с. Очистка сохраняет исходную ошибку/отмену, а свои ошибки добавляет в `cleanup_error`. При успешном вводе и неудачной финализации ролик не публикуется; отключение визуальных эффектов всё равно предпринимается.

## См. также

- [Task 4: CDP и независимая корзина](cart-agent.md)
- [Task 3: компании и Impressum](companies.md)
- [Видео и jobs API](zoom.md)

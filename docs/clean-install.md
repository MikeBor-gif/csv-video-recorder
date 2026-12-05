[README](../README.md) · [Адресное видео →](address-video.md)

# Task 5: чистая установка из Git и первый запуск

Эта инструкция предназначена для нового Windows-компьютера без файлов, профилей, `.env` и Python-пакетов автора. Установщик подготавливает локальную среду и проверяет работу Chromium/QWFV на локальных страницах. Полный проход чужого магазина дополнительно требует собственного DeepSeek API key, доступа к магазину и отсутствия блокировки.

## Что установить на Windows

| Компонент | Для чего нужен |
|---|---|
| Windows с видимым рабочим столом | Запись запускает headed Chromium |
| Git | Получить исходники и тестовые fixtures |
| Python 3.12 с Python Launcher (`py`) | Создать отдельный venv; новый CLI требует Python 3.11+ |
| Docker Desktop, запущенный в режиме Linux containers | PostgreSQL и Apache/mod_wsgi upload-сервис |
| ffmpeg и ffprobe | Декодирование и проверка кадров WebM |

При наличии WinGet компоненты можно установить отдельными командами PowerShell:

```powershell
winget install --exact --id Git.Git
winget install --exact --id Python.Python.3.12
winget install --exact --id Docker.DockerDesktop
winget install --exact --id Gyan.FFmpeg
```

Выполните требуемую установщиками перезагрузку. Docker Desktop должен завершить собственную настройку WSL/виртуализации и показывать работающий Linux engine. После установки откройте новый PowerShell, чтобы обновился PATH.

Проверки prerequisites:

```powershell
git --version
py -3.12 --version
docker version
docker compose version
ffmpeg -version
ffprobe -version
```

`docker version` должен показывать и Client, и Server. Одного установленного `docker.exe` недостаточно. На этапе установки нужен доступ к GitHub, PyPI, Playwright download CDN, Docker registry и серверу загрузки QWFV. Для live дополнительно нужны DeepSeek и сайты магазинов.

## Получить проверяемую ветку

Команды одинаковы для PowerShell и cmd; выполняйте каждую отдельно:

```powershell
git clone https://github.com/MikeBor-gif/csv-video-recorder.git
cd csv-video-recorder
git rev-parse HEAD
```

Сохраните вывод последней команды вместе с результатами приёмки: это версия полученных исходников. Не переносите `.env`, `.venv-task5` или браузерный профиль автора в новый клон.

Проверенная поставка Task 5 опубликована в `main` и `delivery/task5-20261205`; отдельный выбор ветки для установки не требуется.

## Автоматическая установка и локальная проверка

Из корня клона:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_task5.ps1
```

Сценарий:

1. Проверяет Python и необходимые инструменты.
2. Создаёт `.venv-task5`, устанавливает `requirements-dev.txt` и выполняет `pip check`.
3. Устанавливает bundled Chromium через Playwright.
4. Загружает исходный QWFV ZIP и проверяет его SHA256 перед распаковкой. Ожидаемый digest: `bda453cca098bb5d283ba100308b4526c04b565311e981613b683ce5c65449d3`.
5. Создаёт `.env` из `.env.example`, только если файл отсутствует. Существующий ключ и настройки не перезаписываются.
6. Запускает `web`/`db` через основной Compose и loopback override, проверяет сервис.
7. Запускает локальный verifier с настоящим Chromium, расширением и `--video-qa`.

При отсутствии ffmpeg/ffprobe сценарий пробует установить пакет `Gyan.FFmpeg` через WinGet. Если WinGet недоступен, установите инструменты вручную, откройте новый терминал и повторите запуск. Prerequisites Git, Python и Docker Desktop устанавливаются до сценария.

Ключ DeepSeek может оставаться пустым на этом этапе. Установщик не вызывает платную навигацию, не импортирует demo-компании и не отправляет заказ. Локальные fixtures проверяют controls и видео, но не являются live-приёмкой внешнего магазина.

Параметры для осознанного сокращённого запуска:

| Параметр | Что пропускается |
|---|---|
| `-SkipDocker` | Запуск Compose; подходит для уже подготовленного собственного сервиса |
| `-SkipTests` | Локальные браузерные проверки |
| `-SkipVideoTools` | Подготовка ffmpeg/ffprobe и декодирование кадров |

Пропущенный этап не считается успешно пройденным. Для полной локальной приёмки используйте запуск без этих параметров.

## Ручной путь без установщика

Если требуется выполнить каждый шаг явно, используйте следующие отдельные команды из корня клона. Активация venv не нужна:

```powershell
py -3.12 -m venv .venv-task5
.venv-task5\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv-task5\Scripts\python.exe -m pip check
.venv-task5\Scripts\python.exe -m playwright install chromium
```

Скачайте QWFV в PowerShell:

```powershell
Invoke-WebRequest -Uri 'https://download.qaddress.com/test/qwfv-integration-chrome-extension-1.0.0.zip' -OutFile "$env:TEMP\task5-qwfv.zip"
Get-FileHash -Algorithm SHA256 -LiteralPath "$env:TEMP\task5-qwfv.zip"
Expand-Archive -LiteralPath "$env:TEMP\task5-qwfv.zip" -DestinationPath extensions/qwfv-integration-chrome-extension-1.0.0
```

До распаковки сравните hash с ожидаемым выше. В `extensions/qwfv-integration-chrome-extension-1.0.0` должен лежать `manifest.json`, без дополнительной вложенной папки. Если папка уже существует, сначала проверьте её содержимое; не накладывайте непроверенный архив поверх работающего расширения.

Для создания `.env` в PowerShell:

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
```

Эквивалент в cmd:

```bat
if not exist .env copy .env.example .env
```

Запустите сервис и локальные проверки (одинаково для обеих оболочек):

```powershell
docker compose -f docker-compose.yml -f docker-compose.qwfv.yml up --build -d --wait
curl.exe --noproxy "*" http://127.0.0.1:8000/health
.venv-task5\Scripts\python.exe scripts/verify_address_video.py --extension-dir extensions/qwfv-integration-chrome-extension-1.0.0 --video-qa
```

Ожидается здоровый сервис и `VIDEO QA: PASSED` / `LOCAL ADDRESS VIDEO CHECKS PASSED` после завершения тестов. Ошибка или skip требуют разбора; наличие каталога venv не доказывает готовность установки.

## Первый live-запуск

### 1. Заполнить собственные настройки

Откройте `.env`:

```powershell
notepad .env
```

Для новой локальной установки нужны значения:

```dotenv
DB_HOST=127.0.0.1
DB_PORT=55432
DB_NAME=videos
DB_USER=video_user
DB_PASSWORD=video_pass
DEEPSEEK_API_KEY=ваш_собственный_ключ
```

`video_pass` — пример локального пароля из Compose, не API key. Для своей существующей БД используйте её реальные реквизиты. Изменение `.env` не меняет пароль уже созданного PostgreSQL-тома. Внутри `web` Compose задаёт `DB_HOST=db` и порт 5432 независимо от host CLI settings.

Не публикуйте `.env`. Заданные в терминале переменные имеют приоритет над файлом: проверьте их, если диагностика подключается к неожиданному серверу. Ключ безопаснее редактировать в `.env`, чем передавать в CLI или сохранять в истории команд.

```powershell
.venv-task5\Scripts\python.exe capture_address_video.py --check-config
```

Нужен `READY` с 5 успешными проверками. Диагностика проверяет наличие ключа, но не его действительность через платный API. Без ключа локальные тесты могут проходить, а полный Browser-Use checkout не запустится.

### 2. Создать и импортировать новые demo-записи

Выберите новый run label, например `employer-01`; при повторной новой записи замените его во всех командах. Подготовка CSV сама не обращается к БД/API и не перезаписывает существующий файл.

```powershell
.venv-task5\Scripts\python.exe scripts/prepare_address_demo.py --run-label employer-01 --output address_videos/demo-employer-01.csv
curl.exe --noproxy "*" -F "file=@address_videos/demo-employer-01.csv" http://127.0.0.1:8000/upload_companies
```

Ожидается импорт двух компаний: `Task5 Rupp employer-01` и `Task5 Schmuck employer-01`. Их публичные адреса заранее заполнены, поэтому эти примеры проверяют checkout/record/upload без Impressum fallback. Для проверки fallback импортируйте свою компанию с реальным `web` и недостающими адресными полями; это запускает дополнительный платный extraction.

### 3. Записать, просмотреть и проверить повтор

Каждая команда ниже делает платные вызовы DeepSeek. Дождитесь завершения предыдущей команды и не управляйте её браузером вручную:

```powershell
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Rupp employer-01" --limit 1 --profile-dir qwfv_profiles/employer-01 --output address_results_employer_rupp.json
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Schmuck employer-01" --limit 1 --profile-dir qwfv_profiles/employer-01 --output address_results_employer_schmuck.json
```

В успешном JSON нужны `status=success`, `phase=done`, `company_status=0`, `published=true`, `error=null`, `cleanup_error=null`, `street_suggested=true`. Откройте `video_url` в Chromium/Chrome/Edge или VLC. В записи должны быть форма, DE перед postcode, реальная подсказка улицы, номер дома и подсветка кликов. Поля имени/email/телефона и отправка заказа не входят в сценарий.

Ожидаемые ветки исторических демо: Rupp — `city_suggested=true`, Schmuck — `city_autofilled=true`. Проверяйте фактические flags: магазины и QWFV могут изменить поведение. `blocked`, `platform_mismatch` или ошибка формы не являются успешной приёмкой.

Повторите с отдельным output, чтобы сохранить успешный результат:

```powershell
.venv-task5\Scripts\python.exe capture_address_video.py --company "Task5 Rupp employer-01" --limit 1 --output address_results_employer_rupp_repeat.json
```

Ожидается `selected=0`, exit 0 и JSON `[]`: готовое видео пропущено без нового браузера/API/upload. Не удаляйте старое видео ради повтора; для нового ролика используйте новый label.

## Проверки БД и прежнего API

DB suites используют отдельную `<DB_NAME>_test` и выполняются последовательно:

```powershell
docker compose exec -T web python -m pytest tests/test_address_video_data.py -q
docker compose exec -T web python -m unittest discover -s tests -v
```

Рабочие companies/videos от этих тестов не очищаются. Не задавайте `TEST_DB_NAME` равным рабочей БД. Для просмотра реальных результатов доступны `/companies` и `/videos` локального сервиса.

## Собрать и проверить переносимый архив

```powershell
.venv-task5\Scripts\python.exe scripts/package_task5.py build --output output/task5-delivery-20261205.zip
.venv-task5\Scripts\python.exe scripts/package_task5.py verify output/task5-delivery-20261205.zip --source-root .
```

Verifier сверяет SHA256 manifest, состав и актуальность исходников. В архив входят необходимые test fixtures, в том числе `tests/fixtures/impressum/legal.html`; секреты, профили и локальные runtime JSON исключаются. Для проверки именно поставки распакуйте её в новую папку, установите зависимости там и повторите локальный verifier из этой папки. Не подмешивайте модули старого рабочего каталога через PYTHONPATH.

## Проверенная поставка 5 декабря 2026

Проверка выполнялась из настоящего clone опубликованной ветки `delivery/task5-20261205`, без Python-пакетов, `.env`, профилей и Chromium из рабочего каталога автора. Созданы новый venv без system-site-packages, отдельный browser cache с новой загрузкой Chromium и отдельный Compose-проект с пустыми `companies`/`videos`. Git, Python, Docker Desktop и графический сеанс Windows были установлены на машине заранее.

| Проверка | Фактический результат |
|---|---|
| `pip install -r requirements-dev.txt`, `pip check` | Установка в новый venv прошла; конфликтов зависимостей нет |
| Chromium и QWFV | Заново загружены; SHA256 QWFV совпал с закреплённым |
| Установщик без API key | Прошёл локальную установку, readiness БД/HTTP и browser/video QA |
| Полный Task 5 verifier | 154 passed, VIDEO QA PASSED; включает 36 проверок поставки |
| Серверный pytest в Docker | 405 passed, 89 browser tests deselected |
| Документированный CSV → HTTP import | Созданы и импортированы две новые demo-компании |
| Rupp из чистого клона | success; город выбран мышью; WebM 1280×720, 8.48 с |
| Schmuck из чистого клона | success; город autofilled; WebM 1280×720, 5.88 с |
| Публикация двух роликов | HTTP 200, SHA256 локальных и опубликованных файлов совпал; WebM полностью декодируются |
| Повтор двух CLI-запусков | selected=0, exit 0, JSON `[]`; нового browser/API/upload нет |

Финальная проверка 6 декабря: весь Task 5 verifier из распакованного ZIP дал **154 passed** с `VIDEO QA: PASSED`; отдельные Impressum tests — **12 passed**, включая поставляемый HTML fixture. После Docker `build --no-cache` серверный набор повторён на новом образе: **405 passed, 89 deselected** за 38.40 с. Браузерные проверки выполняются отдельно на Windows с видимым Chromium.

Для проверки серверный проект был изолирован на портах 18080/55433, а штатная Docker-ветка установщика отдельно проверена на 8000 с новой БД. Это тестовая изоляция автора: приведённые выше команды работодателя используют обычные 8000/55432. Исходный сервис автора после проверки восстановлен. В новый clone ключ не записывался: платные live-проверки получили его только через окружение дочернего процесса.

Эти результаты подтверждают указанные прогоны. Работодатель использует собственный ключ и доступные в момент запуска магазины. Установка локального окружения не обходит CAPTCHA/login wall и не гарантирует постоянную доступность внешних API/сайтов.

## Если установка или live не прошли

| Симптом | Что проверить |
|---|---|
| `py -3.12` не найден | Установите Python 3.12 с Python Launcher, откройте новый терминал |
| Docker Client есть, Server недоступен | Запустите Docker Desktop и завершите настройку Linux engine/WSL |
| Порт 8000 или 55432 занят | Найдите владельца порта; остановите свой старый экземпляр или согласуйте отдельные порты/настройки |
| Нет ffmpeg/ffprobe после WinGet | Откройте новый терминал; проверьте PATH обеих утилит |
| `Executable doesn't exist` для Chromium | Повторите `python -m playwright install chromium` тем Python и с тем browser path, которые использует этот клон |
| Hash QWFV не совпадает | Не распаковывайте файл; проверьте источник/доступ к загрузке и актуальность поставки |
| missing DB_* / connection refused | Согласуйте `.env`, host port и работающий Compose; выполните `--check-config` |
| DeepSeek key пуст или отклонён | Добавьте собственный действующий ключ; локальный verifier ключ не проверяет |
| CAPTCHA, Cloudflare, mandatory login | Скрипт фиксирует блокировку; защита не обходится |
| `selected=0` | Компания уже имеет video URL; используйте новый label для новой записи |

Проверка чистого клона устанавливает воспроизводимость локальной среды. Она не гарантирует доступность чужого магазина, стабильность его разметки или услуг API в момент повторения.

Остановить свой локальный сервис с сохранением данных:

```powershell
docker compose -f docker-compose.yml -f docker-compose.qwfv.yml down
```

Не добавляйте `-v`, если нужно сохранить PostgreSQL и загруженные видео.

## См. также

- [Адресное видео](address-video.md) — полный CLI, статусы, QWFV и ограничения.
- [Компании и Impressum](companies.md) — CSV, extraction и статусы компании.
- [Рекордер и сервис](recorder.md) — прежние инструменты и API.

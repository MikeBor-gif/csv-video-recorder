# Internship Task 5 — видео ввода адреса с QWFV

> Компании из PostgreSQL → Magento checkout → немецкий адрес с настоящими подсказками QWFV → WebM и рабочий URL.

Сценарий открывает магазин в видимом Chromium, проверяет корзину, находит форму доставки и записывает адресную фазу. Заказ не отправляется. Недостающие поля адреса дополняются из Impressum; готовые видео пропускаются.

## Посмотреть результат

Две переносимые демонстрации основного сценария от **4 декабря 2026**, без монтажа и имитации подсказок:

| Сценарий | Видео | Что проверить |
|---|---|---|
| Rupp: город выбирается мышью | [manual-city.webm](docs/demo/task5/manual-city.webm), 8.08 с | DE → 55234 → Framersheim из подсказки → улица → 101 |
| Schmuck: город заполняется автоматически | [autofilled-city.webm](docs/demo/task5/autofilled-city.webm), 5.96 с | DE → 08344 → Grünhain-Beierfeld без печати города → улица → 99 |

[Результаты JSON с SHA256](docs/demo/task5/results.example.json) · [Кадр Rupp](docs/demo/task5/manual-city-preview.png) · [Кадр Schmuck](docs/demo/task5/autofilled-city-preview.png)

Скачайте WebM и откройте в Chrome/Edge или VLC. Эти файлы не требуют сервера автора. `video_url` в примере JSON относится к его локальному серверу.

## Установить из Git на чистой Windows

Нужны Git, Python **3.12**, запущенный Docker Desktop с Linux containers и видимый рабочий стол. Для проверки кадров нужны ffmpeg и ffprobe в PATH. [Пошаговая установка, ручной вариант и диагностика](docs/clean-install.md).

```powershell
git clone https://github.com/MikeBor-gif/csv-video-recorder.git
cd csv-video-recorder
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup_task5.ps1
```

Установщик создаёт отдельный venv, устанавливает зависимости и Chromium, получает проверенный QWFV, создаёт `.env` только при его отсутствии, запускает Docker и локальную проверку. Ключ DeepSeek для установки и локальных тестов не нужен; платная навигация и импорт компаний автоматически не запускаются.

## Проверить установленный проект

Команды выполняются отдельно из корня клона; активация venv не нужна:

```powershell
.venv-task5\Scripts\python.exe -m pip check
.venv-task5\Scripts\python.exe scripts/verify_address_video.py --extension-dir extensions/qwfv-integration-chrome-extension-1.0.0 --video-qa
```

Проверка чистого Git-клона **5 декабря 2026** дала **154 passed**, `VIDEO QA: PASSED`: 118 проверок адресного сценария и 36 проверок поставки. Использованы новые venv, загрузка Chromium/QWFV и отдельная БД. Серверный набор в Docker: **405 passed** (89 browser cases проверяются отдельно). Из этого же клона повторены обе реальные демо-записи, upload и повторный skip. [Подробности проверки и границы](docs/clean-install.md#проверенная-поставка-5-декабря-2026). Локальный verifier не вызывает DeepSeek и не изменяет пользовательские компании.

## Повторить полный сценарий

Финальная проверка **6 декабря 2026**: распакованный ZIP — **154 passed** с `VIDEO QA: PASSED`, восстановленный Impressum fixture — **12 passed**; серверный набор на Docker-образе после `build --no-cache` — **405 passed**, 89 browser tests deselected. Исходники Task 5 доступны в `main`; ветка `delivery/task5-20261205` сохранена для поставки.

[Инструкция для cmd и PowerShell](docs/clean-install.md#первый-live-запуск): собственный ключ в `.env`, host DB settings, импорт CSV, запуск, просмотр и повторный пропуск готовой компании.

После настройки:

```powershell
.venv-task5\Scripts\python.exe capture_address_video.py --check-config
.venv-task5\Scripts\python.exe capture_address_video.py --company "Название вашей компании" --limit 1
```

`--check-config` проверяет окружение, расширение, наличие ключа, схему БД и `/health` без LLM и записи данных. Полный сценарий использует платный DeepSeek для навигации Browser-Use; Impressum вызывается только при неполном адресе.

## Проверить ZIP-поставку

Архив собирается из явного списка исходников, документации и test fixtures, с SHA256 manifest. `.env`, ключи, профили и локальные runtime-результаты в поставку не входят:

```powershell
.venv-task5\Scripts\python.exe scripts/package_task5.py build --output output/task5-delivery-20261205.zip
.venv-task5\Scripts\python.exe scripts/package_task5.py verify output/task5-delivery-20261205.zip --source-root .
```

## Что реализовано

- Один persistent headed Chromium для checkout и записи; проверка QWFV после перерисовки полей при выборе страны.
- Две ветки города, ввод 500–700 мс на букву, выбор точных подсказок мышью, номер дома.
- Белый курсор, жёлтый ореол и подсветка кликов; технические подписи остаются в журнале.
- Проверка фактического viewport перед записью, финальных значений, upload и обновления БД.
- Отдельные результаты блокировок и ошибок; готовое видео сохраняется при повторном запуске.

В [матрице приёмки](docs/address-video.md#соответствие-и-границы-приёмки) приведены доказательства и противоречия PDF: фактический runtime 3.11+, DeepSeek в разрешённом Browser-Use варианте и content-only расширение без worker. Не-Magento и сайты с Cloudflare/CAPTCHA не считаются успешной демонстрацией.

## Документация

| Руководство | Содержание |
|---|---|
| [Чистая установка](docs/clean-install.md) | Git clone, prerequisites, установщик, ручной путь и первый live-запуск |
| [Task 5: адресное видео](docs/address-video.md) | Установка, полный запуск, результаты, приёмка, диагностика |
| [Рекордер и веб-сервис](docs/recorder.md) | Tasks 1–3: прежний сценарий, Docker, CSV и проверки |
| [Зум и API](docs/zoom.md) | Sidecar, ffmpeg, upload, jobs API |
| [Компании и Impressum](docs/companies.md) | CSV, PostgreSQL, DeepSeek extraction |
| [Task 4: агент корзины](docs/cart-agent.md) | Browser-Use, независимая корзина, checkout PNG |
| [Объяснение лабораторной](docs/LAB_EXPLANATION.md) | Теория, устройство кода и подготовка к защите |

Исходники: [capture_address_video.py](capture_address_video.py), [address_entry.py](address_entry.py), [address_video_overlay.py](address_video_overlay.py). Прежние API и рекордер сохранены.

Логи сервера: `docker compose logs -f web`. Остановка с сохранением данных: `docker compose down`.

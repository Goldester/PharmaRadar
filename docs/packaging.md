# Как собрать автономный PharmaRadar

Для работы со всеми 11 моделями используй [запуск из ZIP](../README.md) или установку wheel с дополнением `explain`. Они включают комплект V2. Сведения об исследованиях приложение получает из ClinicalTrials.gov при первой синхронизации.

Ниже описана сборка отдельного исполняемого файла для работы с источниками на одной платформе. Распакуй его целиком и запусти `PharmaRadar.exe` в Windows или `./PharmaRadar` в Linux и macOS. Сборка по этой инструкции не включает численные библиотеки для расчёта рейтингов.

## Подготовка дерева

Этот архив включает клиент, API и менеджер источников. Сборка истории V2, применение CatBoost и объяснения требуют Python-варианта с дополнением `explain` и совместимого корпуса. См. [подключение движка и ограничения](engine-setup.md). Архивы, ключи, скрипты локального окружения MIRA и объединённые базы не включаются в сборку.

Для разработки нужны Python 3.12 и Node.js 24. Работать следует в чистом экспорте с файлом `pharmaradar/static/THIRD_PARTY_NOTICES.txt`. Если сборка начинается в исследовательской копии, выполни в её корне

```sh
cd web
npm ci
npm run build
cd ..
python tools/export_workspace.py ../candidate
cd ../candidate
```

Каталог назначения должен быть новым. Не передавай Docker и упаковщику исходную исследовательскую папку, архивы, домашний каталог или переменные с ключами.

## Архив для одной платформы

Создай новое окружение командой `python -m venv ../freeze`. Активируй его через `..\freeze\Scripts\Activate.ps1` в PowerShell или `. ../freeze/bin/activate` в POSIX-оболочке.

```sh
python -m pip install ".[test]" pyinstaller==6.22.3
python -m pip check
python -m unittest discover -s workspace_tests
python tools/package_workspace.py ../desktop
```

Сборщик сохраняет тексты лицензий из среды Python и запускает собранную программу из пустого каталога. Проверяет главную страницу браузера, доступность API, схему OpenAPI, список источников и отсутствие встроенного рейтинга. После проверки создаёт ZIP для Windows либо tar.gz для Unix и соседний файл SHA-256. На Unix распаковывать с сохранением символических ссылок и прав запуска.

Workflow `workspace.yml` повторяет сборку на трёх платформах и проверяет экспорт и Linux-архив с помощью Gitleaks. Он ничего не публикует. Для выпуска нужна отдельная проверка каждой ОС, архива, нативных библиотек, прав и секретов. Сборки не подписаны и не прошли нотарификацию Apple. Успех CI для одной архитектуры не гарантирует работу на другой. Зависимости и инструменты ОС могут изменять содержимое архива между сборками.

## Docker на Linux

Из корня чистого экспорта

```sh
docker build -t pharmaradar-local .
docker run --rm --network host --mount type=volume,source=pharmaradar-local,target=/workspace pharmaradar-local
```

Используй этот вариант только на доверенной Linux-машине. Открой [локальное приложение](http://127.0.0.1:8765/). Контейнер использует сетевой стек машины и принимает запросы на loopback. Не публикуй порт через прокси. В отдельном сетевом пространстве контейнера адрес 127.0.0.1 недоступен браузеру хоста. Для Docker Desktop режим host зависит от платформы и настроек. Приложение работает под UID 10001, данные сохраняются в именованном томе. Файлы монтируй только при необходимости. Системное хранилище ключей хоста обычно недоступно. При необходимости передавай только имя переменной `-e OPENFDA_API_KEY` из окружения, учитывая доступность значений администратору Docker.

## Изолированный демопрофиль

`--demo` — штатный параметр запуска рабочей папки и автономного приложения:

- Экспортированная папка, macOS/Linux: `sh start.sh --demo`
- Экспортированная папка, Windows: `Windows.cmd --demo`
- Автономный архив, macOS/Linux: `./PharmaRadar --demo`
- Автономный архив, Windows: `PharmaRadar.exe --demo`

При запуске выбирается отдельный каталог `PharmaRadar-Demo`; `PHARMARADAR_DEMO_HOME` позволяет задать его путь для тестов. Исходный `PHARMARADAR_HOME` сохраняется как рабочий профиль и передаётся существующему `cohort_evidence.import_demo_profile` только для проверки изоляции. Маркер `.pharmaradar-demo-profile` и файл агрегированной когорты создаёт существующий импортёр. Второй маркер или ручное копирование JSON не используются.

`tools/export_workspace.py` генерирует и добавляет в экспорт:
- checksum-pinned пакет рейтинга `demo-snapshot-20261205` и дату среза 05.12.2026;
- синтетический кэш ClinicalTrials API с placeholder `NCT99999999` для Retatrutide/ожирения;
- агрегированную синтетическую когорту Retatrutide/ожирение через существующий импортёр;
- CSV-локаторы L20/E11 для США через существующий `ingest.upload`, с состоянием `needs_manual_review` и без текста клинических рекомендаций;
- финансовый пример через существующую операцию `finance / demo-package`, а не отдельную копию JSON.

Все материалы помечены `demo_only`/ `synthetic_demo`; `pharmaradar/demo/manifest.json` содержит SHA-256 и размеры каждого файла. `tools/check_distribution.py` проверяет полный состав каталога и разрешает ровно один синтетический пакет. В обычном профиле такой пакет скрыт, его установка и активация запрещены. Серверный финансовый demo-package также требует штатный маркер профиля.

Приёмочный smoke запускает досье Retatrutide и альтернативной молекулы с `live=false`, чтобы прогреть локальный профиль и проверить синтетические фикстуры, затем перезапускает установленный бинарный файл за deny-all proxy и повторяет сценарий. `proxy.hits` должен остаться равен нулю. Это офлайн-проверка локальных данных, а не проверка покрытия внешних источников. ClinicalTrials-кэш, рейтинг, когорта и L20 остаются синтетическими фикстурами; живые ответы ChEMBL/Europe PMC не входят в дистрибутив. Отдельная проверка `accept_sources_live.py` запускается только при явном `workflow_dispatch` с `live_sources=true`; обычный CI её пропускает. `tools/package_workspace.py` проверяет установленный бинарный файл: изоляцию двух профилей, дату и рейтинг, карту L20, Retatrutide/ожирение, другую молекулу с частичным результатом, четыре финансовых маршрута, три сценария, различие выручки и NPV, XLSX, отказ после изменения подтверждённого входа и отсутствие внешнего трафика. Playwright дополнительно проходит маршрут через интерфейс установленного архива на Linux.

Workflow собирает и запускает standalone smoke на Linux, Windows и macOS; браузерный сквозной сценарий запускается на Linux. Это проверки CI распакованных standalone-архивов, а не ручная установка MSI/DMG/подписанного пакета. Подписание и нотарификация не выполняются.

Сброс демо выполняется удалением только каталога `PharmaRadar-Demo`. Каталог с данными, но без штатного маркера, не перезаписывается автоматически.

### Held-out live-source acceptance

On push to `codex/b-release-candidate`, the Linux job runs the installed-demo/offline
acceptance first, then checks the held-out pair `C34` and `osimertinib` once
each against live providers in a fresh temporary profile. The output preserves
resolution candidates, country/source coverage, official-statistics match
scope and dates, cohort criteria and denominator provenance, registration,
access-program status, and separate price-reference/net-price status. A manual
`workflow_dispatch` with `live_sources=true` continues to run the broader
N18/G40 and macitentan/canakinumab/ralinepag suite.

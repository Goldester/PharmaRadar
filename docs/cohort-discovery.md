# Автоматический поиск численных когортных кандидатов

## Поиск
Модуль radar/commercial/cohort_discovery.py не содержит списка диагнозов. Принимает название и до 4 явных алиасов; не передаёт внутренние идентификаторы. Использует официальный Europe PMC REST API (https://europepmc.org/RestfulWebService) с TITLE_ABS, явными географическими словами Russia/Russian Federation/Россия и тремя независимыми группами терминов: эпидемиология, подгруппы, лечение/доступ. По умолчанию первые 20 записей каждой группы (максимум 30). Сохраняются hitCount, scanned, запрос, SHA и дата ответа. Дедупликация по PMID; записи без PMID не рассматриваются. Поиск по текстовому упоминанию страны не удостоверяет географию исследования.

В RC3 запускается для каждого выбранного показания коммерческого досье после попытки прочитать индивидуальный протокол. Не зависит от успеха этой попытки. При отсутствии выбранных показаний поиск не запускается автоматически. Необязательный callback cohort_search в collect_molecule сохраняет совместимость с прежним CLI и тестами. Используется существующий consent-aware Network/cache; live=false не требует внешних запросов. Нет нового фонового сбора.

## Права и численные кандидаты
По умолчанию только метаданные resultType=lite. При явном запросе full_text=true в API коммерческого сценария допускаются до 3 попыток чтения JATS XML на показание (макс. 5 в модуле), только для записей с OA и PMCID. Перед принятием кеша проверяются PMID, HTTPS-хост Europe PMC и разрешающая лицензия статьи (CC BY/CC0, существующий oa_guideline_rights). Неизвестные, NC, ND и несогласованные лицензии не допускаются к извлечению. Ограничение относится к новому пути; не утверждается, что весь прежний код источников прошёл правовой аудит. Правила: https://europepmc.org/Copyright .

Числа извлекаются только в абзацах реферата и явно обозначенных Results, с буквальным упоминанием одного из поисковых названий. Узкие шаблоны выделяют проценты, частоты на 1000/100000 человек или человеко-лет, пары числитель/знаменатель. Не извлекаются таблицы, рисунки, OCR, неявные связи между предложениями, большинство сложных формулировок. До 30 кандидатов на статью. Сохраняются PMID, лицензия, публикационный год, квитанция XML, позиция и хеш абзаца без цитаты. Метрика и единица — подсказки, а не утверждения. Даже при найденной паре чисел не вычисляется доля или национальный итог. Территория, когорта, период наблюдения остаются null, пока их не проверят; год публикации не является годом наблюдения.

## Выход и ограничения
indication_dossiers[].cohort_discovery: searches, documents, candidates, coverage, status, full_text_requested, full_text_attempts, gap_reason. Значения needs_manual_review, source_unavailable и not_found_in_checked_search различаются. Никакого перехода в normalized_cohort_evidence, cohort_reference, eligible_patients, access_fraction, prescribing_share или финансы. Не меняет ранжирование показаний и модели. Веб-клиент показывает охват и числовые кандидаты в предварительной карточке и XLSX. Полнотекстовый режим включается явным флажком в коммерческой форме; проверяются только статьи с разрешённой лицензией.

## Приёмка
python -m unittest discover -s tests -p 'test_cohort_discovery.py' -v
python -m unittest discover -s workspace_tests -p 'test_cohort_discovery_integration.py' -v

Первый набор 9/9 изолированно выполнен на синтетических данных с настоящим модулем oa_guideline_rights. Второй добавлен, не выполнен. Прямые запросы REST для N18/G40 не доступны из текущего окружения, живые результаты/число документов не заявлены. Независимо найдены статьи PMID 32450794, 21035312, PMC11010601, PMC11876103; их нельзя считать результатом автоматического поиска. Для следующего этапа необходим установленный RC3 с сетью/разрешёнными снимками, сверка полного маршрута, национальных официальных источников и ручная проверка чисел/знаменателей перед любым повышением статуса.


## Assemble independently reviewed national observations

No disease or molecule whitelist is needed. The local normalized cohort evidence
bundle (schema `pharmaradar.commercial.normalized_cohort_evidence.v1`) can contain
separate operator-reviewed records from independent publications. Existing
Europe PMC library import keeps all source receipts rather than overwriting
previous records. The current-year clinical definition is still explicit:
`kind=target_definition`, `clinical_scope=drug_specific_market_eligibility`,
population ID, demand metric/unit, age/subtype/severity/treatment line/
contraindications, reviewed source locator, method and date.

New optional normalized records:
- `kind=population_count`, `metric=population_count`, `unit=patients`,
  `population_basis=prevalent_patient_stock`, explicit population ID and count.
- `kind=clinical_filter`, `metric=clinical_eligibility_filter`, `unit=fraction`,
  `filter_basis=conditional_clinical_eligibility`, denominator and numerator
  population IDs, low/high fraction and criteria matching the final definition
  when this transition terminates at the target population.

All records must match the substance, indication, national RU territory and
observation year. Population IDs must refer to the same reviewed populations,
not just equal strings copied from unrelated studies. The engine joins only
explicit sequential transitions, rejects incomplete paths, preserves source
steps, propagates bounds, and does not average conflicting accepted estimates.
Exact direct counts still take precedence. A previous-year observation stays
historical. No conversion from episodes, annual incidence, programmes, trial
enrollment, foreign populations, access or prescribing into eligible stock.
Search bounds (100 records/edges, 8 transitions, 500 visits, 32 candidate paths)
are protective; when exceeded, no partial graph estimate is selected.

The existing local-cache replay operation `market-evidence-review` now supports
two additional fields: `population_count` (explicit confirmation of prevalent
stock and stock definition) and `clinical_filter` (explicit conditional clinical
eligibility and confirmation that the percentage is not access/prescribing,
distinct denominator/numerator matching the reviewed population). Both require
existing identity, national RU, source, unit, year, denominator and clinical
review checks. This operation prepares normalized evidence for local import;
it does not approve or write the finance packet or automatically create the
target definition. The review remains an API/import workflow; no new
expert-review UI was added this cycle.

Synthetic acceptance imports four independent files, then uses the actual
commercial funnel: 1000 × 0.4 × 0.25 = 100 eligible patients, with downstream
access and all dependent stages null. Source-by-source rows appear in the
preliminary card and XLSX. These synthetic counts are not market findings.

## Экспертный разбор из карточки и Excel

В группе «Экспертный разбор когорты» найдите первую недостающую предпосылку и источник клинического определения. При отклонении наблюдения строка содержит причину, путь в досье и контекст исходного решения. Для части числовых наблюдений доступен «Черновик решения по наблюдению». Скопируйте JSON из столбца `value`. Идентификатор наблюдения и SHA снимка уже указаны. В столбце `context` сохранены исходное числовое выражение, позиция в тексте и квитанция источника.

1. Проверьте исходное место в документе. Запишите основания для территории, периода наблюдения, популяции, единицы, знаменателя и всех клинических критериев. Укажите проверяющего, дату и метод. Подтверждайте каждое поле только после проверки.
2. Выберите `field` и `metric` по определению источника. Для запаса пациентов нужны `population_count`, `eligible_prevalent_patients`, описание `stock_definition` и подтверждение `prevalent_stock_confirmed`. Для условной клинической доли нужны `clinical_filter`, идентификаторы исходной и конечной популяций, подтверждения `conditional_clinical_eligibility_confirmed` и `not_access_or_prescribing`. Для обоих вариантов нужен идентификатор наблюдаемой популяции; для доли он совпадает с конечной популяцией.
3. Передайте заполненный JSON как `payload` операции `market-evidence-review` с исходными МНН и показанием. Операция повторяет поиск в локальном кеше и сверяет кандидата и SHA. Полученный пакет можно импортировать в локальную библиотеку. Определение целевой когорты требует отдельной проверенной записи `target_definition`.


## Создание и импорт определения целевой популяции

В группе «Экспертный разбор когорты» карточка и XLSX содержат JSON-шаблон «Черновик определения целевой популяции», если проверенное определение отсутствует. Скопируйте объект из столбца value и заполните по первичному источнику: МНН, точное показание, текущий год, устойчивый идентификатор популяции, метрику/единицу, все пять клинических критериев, HTTPS URL, точный локатор, дату/год источника, метод и сведения о проверяющем. Не выводите критерии из возраста участников NCT или из текста поискового сниппета.

Шесть обязательных подтверждений требуют проверить источник и локатор, идентичность молекулы, соответствие показанию, национальную территорию РФ, клиническую пригодность (не доступ и не долю назначений) и наличие в источнике всех пяти критериев. Передайте заполненный объект в поле payload операции cohort-definition-review через POST /api/v1/jobs с kind=review, query=<молекула> и indication=<показание>. Сервер повторно разрешает молекулу, проверяет совпадение МНН/терминов и показания, HTTPS-источник, даты, метрику/единицу и полноту критериев.

Результат операции — пакет pharmaradar.commercial.normalized_cohort_evidence.v1. Сохраните его как JSON и импортируйте через «Источники» → Europe PMC (существующий source-import с явным согласием). Импорт добавляет отдельный cohort_input и не перезаписывает независимые записи. После импорта пересоберите досье. Только затем могут быть рассмотрены совместимые population_count и clinical_filter. Одна запись target_definition не создаёт численность.

Проверка содержимого первичного источника остаётся ответственностью названного эксперта: операция не скачивает и не сертифицирует документ. Запись не подтверждает регистрацию показания в РФ, доступ или финансовые предпосылки и остаётся usable_in_financial_model=false. Отдельная браузерная форма для этой операции пока не входит в собранный клиент.


Живая приёмка сборки 4b1ad6e на одном показании для каждой молекулы дала 263 строки XLSX для леветирацетама и 258 для олапариба. В обоих случаях проверены по два разрешённых полных текста, извлечено ноль когортных численных кандидатов. Отдельный поиск рыночных доказательств дал 114 и 108 кандидатов соответственно. В обоих досье первая недостающая предпосылка — определение целевой популяции. [Журнал приёмки](https://github.com/Goldester/PharmaRadar/actions/runs/47262459420).

# Справочные наблюдения когорт

Новый канал не восстанавливает старый закрытый индекс cohort_publications.json и не меняет финансовую модель. Встроенные данные — две заново сверенные агрегированные публикации с CC BY 4.0, с указанием авторов, DOI, даты проверки, разделов и ограничений. Пересказ и структурирование выполнены PharmaRadar; оригинальные авторы не утверждали этот коммерческий расчёт.

## Проверенные примеры

- Cook S et al., BMC Nephrology 23:145 (2022), https://doi.org/10.1186/s12882-022-02738-2 ; Results, Prevalence of CKD: 6,5% (95% ДИ 5,4–7,7%) в выборке 40–69 лет, Архангельск и Новосибирск, 2015–2018. Возрастно-половая стандартизация, не национальная оценка. 1398+548 = 1946 — численность региональных аналитических выборок, не знаменатель стандартизованной доли.
- Bikbov MM et al., Frontiers in Neurology (2026), https://doi.org/10.3389/fneur.2026.1751674 ; Methods, Results, Table 1: 23/1523, 1,51% (95% ДИ 0,90–2,12%), возраст 85+, Башкортостан, 2017–2020. Симптомы в анамнезе по анкете, не диагноз активной эпилепсии и не численность требующих терапии.

Обе лицензии: https://creativecommons.org/licenses/by/4.0/ . Проверено 2026-12-04. Исходные тексты и индивидуальные данные не включены.

## Импорт локальных справочных наблюдений

В разделе источника Europe PMC можно импортировать JSON с новым форматом. Пример полностью синтетический:

```json
{
  "schema": "pharmaradar.commercial.cohort_reference.v1",
  "records": [{
    "id": "synthetic-example",
    "indications": ["Synthetic indication"],
    "territory": "RU",
    "geography": "Synthetic region",
    "population": "Synthetic sample",
    "outcome": "Synthetic endpoint",
    "method": "Synthetic cross-sectional sample",
    "limitations": "Fixture only",
    "observation_years": [2000, 2001],
    "metric": "treatment_fraction",
    "unit": "percent",
    "value": 20,
    "denominator": {"kind": "observed_sample", "definition": "Respondents", "count": 100, "numerator_count": 20},
    "reported_decimals": 0,
    "source": {
      "url": "https://example.invalid/synthetic",
      "title": "Synthetic",
      "authors": "Synthetic",
      "locator": "Results",
      "publication_date": "2002-01-01",
      "checked_on": "2002-02-01",
      "license_url": "https://creativecommons.org/licenses/by/4.0/"
    }
  }]
}
```

Метрики: prevalence, incidence, treatment_fraction, observed_count. Валидатор проверяет совместимые единицы, период наблюдения отдельно от даты публикации, числитель/знаменатель, точность округления, границы ДИ, HTTPS, атрибуцию, заявленную лицензию CC BY 4.0/CC0. Для incidence текущая версия требует целочисленную величину person-time; дробные экспозиции и альтернативные единицы требуют расширения схемы. Лицензия и значения локального импорта не проверяются по сайту автоматически; не указывай лицензию без проверки. Запрещены произвольные утверждения об одобрении, численности пригодной когорты или выручке в выходной записи. При совпадении ID с встроенным наблюдением локальный набор не применяется.

## Контракт потребителя

- `cohort_reference_index`: отдельное покрытие источника, не подменяет `cohort_index`.
- `preliminary_potential.indication_funnel.cohort_estimate.reference_observations`: точные совпадения по указанным алиасам нозологии. Не проводится расширение подклассов, экстраполяция регионов, расчёт на текущий год, или перенос на МНН.
- `status=reference_only`, `usable_as_eligible_population=false`, `national_extrapolation_allowed=false`, `usable_in_financial_model=false`.
- Результаты выводятся в HTML-отчёте CLI, доступны в JSON/API; отдельное отображение в собранном веб-клиенте ещё не проверено.
- Существующий normalized_cohort_evidence.v1 остаётся отдельным контрактом, не подтверждается автоматически новым валидатором. Для drug-specific расчёта нужны уникальная клиническая дефиниция, национальный знаменатель и согласованные условные фильтры.

## Приёмка

`python -m unittest discover -s tests -p 'test_cohort_reference*.py' -v`

`python -m unittest discover -s workspace_tests -p 'test_cohort_reference_integration.py' -v`

Первый набор локально выполнен (12 тестов). Второй требует полноценной среды RC3, пока не выполнен. Автоматический поиск реальных числителей и знаменателей на произвольную нозологию остаётся отдельным этапом; существующие текстовые кандидаты не конвертируются в числа без проверки. Для N18/G40 национальная текущая заболеваемость, доля лечения и препарат-специфичная численность остаются неизвестны.

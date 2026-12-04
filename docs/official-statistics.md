# Официальная статистика РФ (справочный канал)

## Источники и проверенные факты

- Росстат: https://rosstat.gov.ru/folder/13721 и https://rosstat.gov.ru/folder/210/document/13218 (включая «Здравоохранение в России — 2025» и таблицы Excel). Условия именно открытых данных: https://rosstat.gov.ru/opendata . Не переносить эти условия на любой сторонний документ.
- ЕМИСС: https://rosstat.gov.ru/emiss и https://www.fedstat.ru/organizations . Паспорта показателей: https://rosstat.gov.ru/folder/13390 . Прямой доступ к ЕМИСС в текущем окружении не подтверждён; ID показателей не выдумываются.
- Минздрав/ЦНИИОИЗ: «Заболеваемость всего населения России в 2023 году», часть II, Москва, 2024. [Публичная копия PDF](https://www.niig.su/images/documents/sgm/regions/02_%D0%9E%D0%B1%D1%89%D0%B0%D1%8F_%D0%B7%D0%B0%D0%B1%D0%BE%D0%BB%D0%B5%D0%B2%D0%B0%D0%B5%D0%BC%D0%BE%D1%81%D1%82%D1%8C_%D0%B2%D1%81%D0%B5%D0%B3%D0%BE_%D0%BD%D0%B0%D1%81%D0%B5%D0%BB%D0%B5%D0%BD%D0%B8%D1%8F_%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D0%B8_%D0%B2_2023_%D0%B3%D0%BE%D0%B4%D1%83.pdf). Визуально сверены титульный лист и страницы 38, 136. Встроены только 8 агрегированных фактов, не исходный документ и не таблицы целиком. SHA исходного PDF не получен; массовое повторное использование не утверждается.
- [Форма №12, редакция от 27.10.2023](https://www.kontur-extern.ru/info/normativ/document/44/46608-forma-12): строки 7.6.1 G40–G41, 15.2 N17–N19. Сопоставление с группой не означает выделение конкретного кода.

| Группа | 2022, всего | 2023, всего | 2022 на 100 тыс. | 2023 на 100 тыс. |
| --- | ---: | ---: | ---: | ---: |
| G40–G41 (табл. 2.17) | 380973 | 392412 | 259,7 | 268,0 |
| N17–N19 (табл. 2.66) | 148608 | 182976 | 101,3 | 124,9 |

Единицы указаны как в сборнике. Не восстанавливается точная численность населения обратным расчётом из округлённой частоты. Не складывать годы, категории и перекрывающиеся территории. Ни одна строка не является текущей клинически подходящей когортой N18 или G40.

## Локальный импорт

В папке данных RC3 создай official_statistics/manifest.json и размести рядом разрешённые статические XLSX. Для CLI используется cache/official_statistics/manifest.json. Манифест содержит явную операторскую привязку каждой записи к значениям ячеек, а не автоматическое понимание произвольной структуры официального файла. Минимальный синтетический пример (A1:G1 содержат соответственно Synthetic disease, Российская Федерация, All ages, 2000, Registered total, persons, 125):

```json
{
  "schema": "pharmaradar.official_statistics.v1",
  "files": [{
    "provider": "rosstat",
    "url": "https://rosstat.gov.ru/synthetic-fixture",
    "title": "Synthetic fixture (not real statistics)",
    "path": "source.xlsx",
    "sha256": "REPLACE_WITH_SHA256",
    "observed_on": "2001-01-01",
    "rights": {"local_processing_allowed": true, "basis": "synthetic fixture only", "reviewed_on": "2001-01-01"},
    "observations": [{
      "id": "synthetic", "disease": "Synthetic disease",
      "geography": "Российская Федерация", "geography_level": "national",
      "population": "All ages", "denominator_definition": "Reported population",
      "scope": "exact_icd", "codes": ["X00"], "aliases": ["Synthetic disease"],
      "metric": "registered_total", "metric_label": "Registered total",
      "unit": "persons", "unit_label": "persons", "year": 2000,
      "sheet": "Sheet", "cell": "G1",
      "anchors": {"disease": "A1", "geography": "B1", "population": "C1", "year": "D1", "metric": "E1", "unit": "F1"}
    }]
  }]
}
```

Поддерживаются registered_total, first_diagnosis, registered_stock, population с допустимыми единицами persons/cases/per_1000_population/per_100000_population. Пустые ячейки и тире остаются null; формулы и ошибки требуют отдельной статической выгрузки. Точное название диагноза, категория МКБ, знаменатель и единица задаются и проверяются оператором; совпадение шести ячеек с манифестом подтверждает структуру, не истинность медицинского сопоставления. Подлинность файла по сайту и разрешение не устанавливаются автоматически. Путь, SHA, дата, источник, права, границы ZIP и координаты проверяются. При некорректной записи весь локальный набор игнорируется, встроенные факты остаются. Реальные XLSX и манифесты не включаются в Git.

## Потребитель и приёмка

Отдельный official_statistics_index на уровне API, official_statistics в preliminary_potential.indication_funnel.cohort_estimate и CLI HTML. Сопоставление только по явно заданному коду или алиасу; для групп match_scope=related_group_not_exact. Нет автоматического наследования на подкоды, расчёта знаменателя, перехода в normalized_cohort_evidence или финансовую модель. Модуль не реализует запросы ЕМИСС, универсальный парсер PDF, автоматическую идентификацию паспортов или отображение в собранном веб-клиенте.

`python -m unittest discover -s tests -p 'test_official_statistics*.py' -v` — 11/11 локально.

`python -m unittest discover -s workspace_tests -p 'test_official_statistics_integration.py' -v` — добавлен, требует полноценного checkout RC3, не выполнен. Следующий шаг: полная приёмка RC3 и реальные разрешённые XLSX, паспорта ЕМИСС, отдельные N18/G40 национальные показатели и клинические фильтры.

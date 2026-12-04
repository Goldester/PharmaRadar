# Разрешённые источники рекомендаций JP/CN

## Граница использования

- Minds: условия от 25.11.2026, разделы 2–4: https://minds.jcqhc.or.jp/about-us/site-policy/
- MedNexus: https://cs.medjournals.cn/cn/about/copyright
- Сетевое согласие в RC3 не является разрешением правообладателя. Автоматический запрос и воспроизведение кеша Minds/MedNexus отключены по умолчанию. Нет переключателя в интерфейсе. Для разработки разрешены только синтетические фикстуры; аргумент catalogue_permissions предназначен для явно согласованного развёртывания/тестов, а не для обхода прав.
- NHC: остаётся ограниченный поиск метаданных; публикация текста не подтверждает разрешение на его перераспространение.
- Europe PMC JP/CN: отдельно проверяются PMID и явная лицензия статьи в JATS front/article-meta/permissions/license. Автоматическая полнотекстовая обработка допускает только CC BY (2.0–4.0) и CC0 1.0; неизвестные, NC, ND и противоречивые лицензии не принимаются. Это консервативная техническая политика, а не юридическое заключение. Метаданные/кандидаты реферата сохраняются по существующему контракту.

## Локальный импорт

В выбранной папке данных RC3 создай подкаталог authorized_guidelines с manifest.json и разрешёнными UTF-8 .txt документами. Не размещай реальные тексты или манифест в Git. В CLI укажи путь через --authorized-guidelines. Файл может быть разрешённым текстовым представлением документа, полученным оператором самостоятельно; SHA относится именно к этому тексту, а не автоматически к оригинальному PDF.

Синтетический пример структуры (не реальные медицинские данные и не разрешение):

```json
{
  "schema": "pharmaradar.authorized_guidelines.v1",
  "documents": [
    {
      "country": "JP",
      "icd10": "X00",
      "title": "SYNTHETIC guideline",
      "organization": "SYNTHETIC issuer",
      "edition": "2000",
      "publication_date": null,
      "url": "https://example.invalid/guideline",
      "path": "source.txt",
      "sha256": "REPLACE_WITH_SHA256_OF_TEXT",
      "observed_on": "2000-01-02",
      "rights": {
        "local_processing_allowed": true,
        "basis": "SYNTHETIC fixture; for real data record document-specific permission allowing local processing and storage of results",
        "reviewed_on": "2000-01-02"
      },
      "terms": {"AlphaDrug": "AlphaDrug"}
    }
  ]
}
```

Пример синтетического source.txt:

```text
CQ 1
SYNTHETIC?
Cohort: synthetic adults
AlphaDrug is recommended first-line.
```

SHA: `python -c "import hashlib,pathlib; print(hashlib.sha256(pathlib.Path('source.txt').read_bytes()).hexdigest())"`.

Манифест проверяет точный код МКБ и страну, обязательные сведения об источнике, дату наблюдения, основание обработки, SHA-256 и относительный путь внутри разрешённого каталога. Разрешение засвидетельствовано оператором и не проверяется юридически автоматически. Не указывай разрешение, если его нет.

CLI: `python -m radar.therapy_map N18 --authorized-guidelines /path/to/authorized_guidelines --out n18.json` (требуется разрешённый локальный/сетевой справочник МКБ). В RC3 при открытии карты поиск импортированных документов происходит автоматически. Существующий кеш результата не переиспользуется, пока присутствует manifest.json; версия кеша меняется при удалении манифеста.

## Результат

- documents: название, организация, редакция, URL, SHA-256 текста, дата наблюдения, права засвидетельствованы оператором.
- guideline_candidates: найденные упоминания препаратов/классов из явно заданного словаря; номер строки и хеш фрагмента; контекст когорты; кандидат линии; polarity=null; consumer_drug_projection_allowed=false; redistribution_allowed=false.
- Контекст клинического вопроса не считается подтверждённой когортой. Вопросы и список литературы не становятся рекомендациями. При смешанных линиях line=null.
- first_inclusion.status=known_only_supplied_edition; verified_edition=null; exact_date=null; interval=null. Дата первого включения требует отдельно подтверждённых редакций и совпадающей когорты.
- Это предварительные машинные кандидаты, не clinically reviewed evidence, не назначения, не регистрация и не коммерческие предпосылки. Автоматическое определение всех МНН, OCR/PDF и полная проверка применимости не входят в данный этап.
- Сохраняй локальный результат только в рамках разрешения; не передавай исходные фрагменты и локальный манифест третьим лицам.

## Приёмка

```sh
python -m unittest discover -s tests -p 'test_authorized_asia.py' -v
python -m unittest discover -s tests -p 'test_oa_guideline_rights.py' -v
python -m unittest discover -s tests -p 'test_rc3_asia_sources.py' -v
python -m unittest discover -s tests -p 'test_source_profile_patch.py' -v
```

Следующий интеграционный этап: полный набор RC3 и чистый профиль N18/G40 по названию и МКБ; отдельно проверить официальный доступ, настоящую редакцию и когорту, источник и ограничения; без прав на документ не подменять пробел синтетической записью. Реальные тексты и прежние индексы в этот PR не включены.

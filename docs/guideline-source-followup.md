# Рекомендации: источник, извлечение и клиническая проверка

## Новый официальный каталог США
https://www.healthquality.va.gov/guidelines/ — поиск по английскому названию семейства болезни, без списка диагнозов; только ссылки на разделы каталога на разрешённом HTTPS-хосте. Кеш и сетевое согласие наследуются от Network. Совпадение названия не подтверждает редакцию или терапию. Отсутствие совпадения не означает отсутствия клинических рекомендаций.
Политика VA: https://department.va.gov/copyright-policy/ — относится к материалам, созданным правительством США, не к произвольным сторонним материалам.

## Проверенные положения конкретных редакций
Не старый индекс, не автоматическая экстракция, не одобрение клиницистом. Проверены 2026-12-04, небольшие структурированные пересказы с источниками; оригинальные PDF и полные тексты не распространяются. SHA исходных документов не получены. Дата первого включения неизвестна.

- США, N18: VA/DoD CPG for the Primary Care Management of CKD, Provider Summary v5.0 (2025), рекомендации 15, 16, 18, страницы PDF 6–7 (печатные 3–4). https://www.healthquality.va.gov/HEALTHQUALITY/guidelines/CD/ckd/CKD-CPG_2025-Provider-Summary_final_20250509.pdf . Три классовых положения; отдельно сохранены диабет, альбуминурия, сердечная недостаточность, eGFR, калий, фоновая терапия и сила рекомендации.
- Япония, N18: Japanese Society of Nephrology, Essential points from evidence-based clinical practice guideline for chronic kidney disease 2023, Clinical and Experimental Nephrology 28, 473–495 (2024), published 2024-05-07, https://doi.org/10.1007/s10157-024-02497-4 , CQ 4-5 (1A) и 11-3 (1B, с ограничением None D). https://creativecommons.org/licenses/by/4.0/ . Проверены официальный журнал и лицензия. Пересказ PharmaRadar, не одобрение авторов. Английский дайджест, а не доказательство текущего состояния всех японских рекомендаций. Не распространяются иллюстрации и сторонние материалы.

Записи появляются только для разрешённого точного семейного кода N18, независимо от наличия старых индексов и сетевого ответа. Не наследуются на подкоды. Отдельная общая логика поиска VA применяется и к другим нозологиям. Статус source_checked_needs_clinical_review, поля consumer_drug_projection_allowed=false и redistribution_allowed=false (политика продукта, а не отрицание CC BY). Нет автоматической подстановки МНН, регистрации, факта лечения, количества пациентов или финансовой предпосылки.

## Раздельный учёт
guideline_coverage на уровне страны: indexed_reviewed, source_checked, machine_extracted, unreviewed_transcriptions, candidates, related_document_evidence, modality_evidence, regulatory_label_evidence. guideline_gap_reason отдельно от прежнего общего статуса. Регистрационные инструкции больше не могут интерпретироваться потребителем этого нового поля как подтверждённые рекомендации. Старый status сохранён для совместимости. Веб-клиент не пересобран; отображение нового поля нужно проверить отдельно.

## Полные тексты
В RC3 primary US loader теперь проверяет PMID, допустимый хост и статьевую лицензию CC BY/CC0 до принятия кеша; повторная проверка перед извлечением. Только при full_text=true. Убран скрытый fallback на NCBI в этом пути: нельзя записывать XML с другого URL под квитанцией EPMC. Старый CLI путь без checked_xml_loader ещё требует аудита. Это не утверждение о полной правовой проверке всех источников.

## Оставшиеся источники
- РФ: официальный PDF и заголовок/МКБ должны быть проверены; словарь МНН ГРЛС отсутствует на чистом профиле, автоматическая клиническая классификация ограничена. Потребуется независимое выделение классов и проверка клинической области. Новых подтверждённых положений РФ в этом изменении нет.
- G40 США: https://aesnet.org/clinical-care/clinical-guidance/guidelines (каталог AES); AAN/AES 2018 new-onset epilepsy, DOI 10.1212/WNL.0000000000005755, авторские права AAN, свободное чтение не означает разрешение массовой обработки.
- G40 Япония: https://www.neurology-jp.org/guidelinem/epilepsy/ , CQ3-2; издатель требует разрешение на дублирование. Не импортировано.
- G40 Китай: Sodium channel blockers for the treatment of focal epilepsy: A Chinese expert consensus, DOI 10.1016/j.seizure.2025.02.016, PMID 40121855, на сайте Seizure заявлена CC BY 4.0. Прямой полный текст не получен, утверждения и их когорты не импортированы. Это экспертный консенсус, не национальная рекомендация NHC. Ограничения Minds/MedNexus сохраняются.

## Приёмка
Шесть локальных модульных тестов на два новых модуля: пройдены 6/6, SHA файлов совпадают с GitHub. Полный RC3 и новый сетевой путь ещё не запускались. Добавлены два workspace acceptance tests для strict XML loader и VA catalogue, не выполнены. Проверить чистый профиль N18/G40, новые счётчики, состав поставки, весь набор CI и интеграцию с PR2/3. Не объединять PR до согласования.


## Full-text follow-up: N18 and G40 (2026-12-05)

- Japan N18: the English digest of the Japanese Society of Nephrology CKD 2023 guideline is PMID 38713253 / PMCID PMC11116248, published in the June 2024 issue (article date 2024-05-07), and listed as open access under CC BY 4.0. CQ 4-5 is SGLT2 inhibitor use in diabetic kidney disease (1A); CQ 11-3 is SGLT2 inhibitor use in non-diabetic CKD with proteinuria (1B). The latter explicitly records an evidence gap for initiation without proteinuria or at eGFR <20 mL/min/1.73 m². Neither CQ specifies a treatment line; do not infer first-line or sequence. These are source-checked class statements, not molecule-specific prescriptions or a complete regimen.
- The live N18 acceptance requests full text for this exact PMCID and must verify PMID, Europe PMC host, article-level CC BY/CC0 license, XML SHA-256, and source locator before reporting retrieval. Machine-extracted drug mentions remain candidates requiring clinical review; they do not become recommendations.
- Japan G40: Japanese Society of Neurology, *Clinical Practice Guidelines for Epilepsy 2018*, published 2018-03-15. CQ3-2 addresses adult new-onset partial epilepsy, but the publisher notice assigns reproduction rights to Igaku-Shoin and prohibits duplication without permission. Metadata only; no text extraction or projection to all G40 subtypes.
- China G40: *Sodium channel blockers for the treatment of focal epilepsy: A Chinese expert consensus* (PMID 40121855; DOI 10.1016/j.seizure.2025.02.016), published April 2025, describes nine Delphi consensus statements from 24 Chinese experts. It is a focal-epilepsy expert consensus, not an NHC national guideline. Full-text access and article-level reuse license are not verified; metadata only, no treatment rows extracted.
- The expanded clean-profile acceptance includes N18 and G40 by ICD code and disease name. No source with a permission restriction is sent through the derivative-extraction path.

"""Small factual observations transcribed from visually checked national rows.

No bulk statistical table, original PDF, or historical private index distributed.
"""
from urllib.parse import quote

PDF = ("https://www.niig.su/images/documents/sgm/regions/"
       + quote("02_Общая_заболеваемость_всего_населения_России_в_2023_году.pdf"))
FORM = "https://www.kontur-extern.ru/info/normativ/document/44/46608-forma-12"
GROUPS = (
    ("G40-G41", ["G40", "G41"], ["эпилепсия", "epilepsy", "эпилептический статус", "status epilepticus"],
     "Эпилепсия, эпилептический статус", "2.17", 38, "7.6.1",
     [(2022, 380973, 259.7), (2023, 392412, 268.0)]),
    ("N17-N19", ["N17", "N18", "N19"], ["хроническая болезнь почек", "chronic kidney disease", "ХБП", "CKD", "почечная недостаточность", "renal failure"],
     "Почечная недостаточность", "2.66", 136, "15.2",
     [(2022, 148608, 101.3), (2023, 182976, 124.9)]),
    ("E11", ["E11"], ["сахарный диабет II типа", "сахарный диабет 2 типа",
     "type 2 diabetes", "type 2 diabetes mellitus", "diabetes mellitus type 2", "T2DM", "СД2"],
     "Сахарный диабет II типа", "2.14", 32, "5.2.4",
     [(2022, 4897749, 3338.3), (2023, 5168374, 3529.2)]),
)


def records():
    out = []
    for group, codes, aliases, disease, table, page, form_row, years in GROUPS:
        for year, count, rate in years:
            for unit, v, column in (("persons", count, "абсолютные числа"),
                                    ("per_100000_population", rate, "на 100 000 всего населения")):
                out.append(dict(
                    id=f"CNIIIOIZ-2023:{group}:{year}:{unit}", disease=disease,
                    territory="RU", geography="Российская Федерация", geography_level="national",
                    population="Все население по охвату отчетного сборника", scope="reported_group",
                    codes=list(codes), aliases=list(aliases), metric="registered_total", year=year, value=v, unit=unit,
                    denominator_definition="Население, охваченное отчетным сборником; опубликованный знаменатель в лицах отдельно не восстановлен",
                    status="reference_only", source=dict(provider="minzdrav", url=PDF+"#page="+str(page),
                        title="Заболеваемость всего населения России в 2023 году. Часть II",
                        organization="ЦНИИОИЗ Минздрава России", publication_year=2024, checked_on="2026-12-04",
                        sha256=None, provenance="manual_visual_table_transcription",
                        classification_url=FORM, classification_locator="Форма 12, редакция 27.10.2023, строка "+form_row,
                        rights_status="limited_factual_observations_only_no_bulk_reuse_asserted"),
                    locator=dict(table=table, page=page, row="Российская Федерация", column=column, year=year),
                    limitations="Группа МКБ, не отдельная нозология. Не уникальная клинически пригодная когорта, не точечная распространенность, не первичная заболеваемость и не объем лечения. Отчет за 2023 год рассчитан на численность населения на 01.01.2023 и не включает ДНР, ЛНР, Запорожскую и Херсонскую области.",
                    eligible_population=None, usable_in_financial_model=False, usable_as_eligible_population=False,
                    extrapolation_allowed=False,
                ))
    return out

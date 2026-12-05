"""Small factual observations transcribed from public national statistical sources.

No bulk statistical table, original PDF, or historical private index distributed.
"""
from urllib.parse import quote

from .official_statistics import DIAREGISTRY_SOURCE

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
                    limitations="Группа МКБ, не отдельная нозология. Не уникальная клинически пригодная когорта, не точечная распространенность, не первичная заболеваемость и не объем лечения.",
                    eligible_population=None, usable_in_financial_model=False, usable_as_eligible_population=False,
                    extrapolation_allowed=False,
                ))
    # One dated public registry snapshot; the live adapter refreshes this record when reachable.
    registry_source = dict(
        provider=DIAREGISTRY_SOURCE["provider"], url=DIAREGISTRY_SOURCE["url"],
        title="Распространенность СД 2 типа в РФ на 01.01.2026",
        organization=DIAREGISTRY_SOURCE["organization"], source_date="2026-01-01",
        checked_on="2026-12-05", provenance="manual_transcription_from_public_registry_page",
        network_status="not_checked_at_runtime",
        rights_status="limited_factual_observations_only_no_bulk_reuse_asserted",
    )
    registry_population = ("Пациенты с СД2, зарегистрированные в базе клинико-эпидемиологического мониторинга; "
                           "89 регионов РФ")
    registry_definition = ("Число пациентов с СД2, внесённых в базу клинико-эпидемиологического мониторинга "
                          "на 01.01.2026; покрытие 89 регионов. Не включает невыявленных пациентов и не является "
                          "лекарственно-пригодной когортой.")
    for unit, value, column in (("persons", 5366995, "кол-во чел."),
                                ("per_100000_population", 3569.0, "на 100 тыс нас.")):
        out.append(dict(
            id=f"DIAREGISTRY:E11:2026:{unit}", disease="Сахарный диабет II типа",
            territory="RU", geography="Российская Федерация", geography_level="national",
            population=registry_population, denominator_definition=registry_definition,
            method=registry_definition,
            code_mapping_basis=("E11 is the ICD-10 mapping for the source-labelled T2D group; "
                                "the registry table labels the disease, not the code."),
            scope="reported_group", codes=list(DIAREGISTRY_SOURCE["codes"]),
            aliases=list(DIAREGISTRY_SOURCE["aliases"]), metric="registered_total",
            year=2026, source_date="2026-01-01", value=value, unit=unit,
            status="benchmark", source=registry_source,
            locator=dict(section="Распространенность СД 2 типа в РФ на 01.01.2026",
                         row="РФ 89 регионов", column=column),
            limitations=("Зарегистрированная популяция регистра, охват 89 регионов; "
                         "не оценка невыявленного диабета, не клиническая подгруппа и не eligible-когорта."),
            eligible_population=None, usable_in_financial_model=False,
            usable_as_eligible_population=False, extrapolation_allowed=False,
        ))
    return out

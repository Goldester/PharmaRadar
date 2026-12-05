"""Dated Russian atopic-dermatitis statistics; rates and incident counts stay distinct.

The adult series is a published analysis of federal statistical observations.
The child series is a direct transcription from the Ministry/TSNIIOIZ 2025
statistical collection. Neither series is a drug-eligible cohort.
"""

ADULT_SOURCE = {
    "provider": "gnc_dermatovenereology",
    "url": "https://vestnikdv.ru/jour/article/view/16795/ru_RU",
    "title": "Дерматовенерология в Российской Федерации: итоги 2023 г.",
    "organization": "ФГБУ «Государственный научный центр дерматовенерологии и косметологии» Минздрава России",
    "publication_year": 2024,
    "doi": "10.25208/vdv16795",
    "checked_on": "2026-12-05",
    "sha256": None,
    "provenance": "published_analysis_of_federal_statistical_observation",
    "rights_status": "limited_factual_observations_only_no_bulk_reuse_asserted",
}

CHILD_SOURCE = {
    "provider": "minzdrav_cniiioiz",
    "url": "https://mednet.ru/images/materials/statistika/2025/05_%D0%97%D0%B0%D0%B1%D0%BE%D0%BB%D0%B5%D0%B2%D0%B0%D0%B5%D0%BC%D0%BE%D1%81%D1%82%D1%8C%20%D0%B4%D0%B5%D1%82%D1%81%D0%BA%D0%BE%D0%B3%D0%BE%20%D0%BD%D0%B0%D1%81%D0%B5%D0%BB%D0%B5%D0%BD%D0%B8%D1%8F%20%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D0%B8%20%280-14%20%D0%BB%D0%B5%D1%82%29%20%D0%B2%202024%20%D0%B3%D0%BE%D0%B4%D1%83%20.pdf#page=169",
    "title": "Заболеваемость детского населения России (0–14 лет) в 2024 году",
    "organization": "Департамент мониторинга Минздрава России; ФГБУ «ЦНИИОИЗ» Минздрава России",
    "publication_year": 2025,
    "checked_on": "2026-12-05",
    "sha256": None,
    "coverage_note": "2024 population rates use population as of 2024-01-01; source excludes Donetsk People's Republic, Luhansk People's Republic, Zaporizhzhia and Kherson regions.",
    "provenance": "manual_transcription_from_public_statistical_table",
    "rights_status": "limited_factual_observations_only_no_bulk_reuse_asserted",
}

GUIDELINE_SOURCE = {
    "provider": "union_pediatricians_russia",
    "url": "https://www.pediatr-russia.ru/information/events/program/%D0%90%D1%82%D0%94%20%D0%9A%D0%A0-%D0%B4%D0%B5%D1%82%D0%B8_%D0%B2-%D0%9C%D0%97.pdf#page=10",
    "title": "Клинические рекомендации «Атопический дерматит у детей»",
    "organization": "Союз педиатров России и соразработчики клинических рекомендаций",
    "publication_year": None,
    "checked_on": "2026-12-05",
    "sha256": None,
    "source_kind": "secondary_guideline_transcription",
    "underlying_sources": [
        "ЦНИИОИЗ Минздрава России: Заболеваемость детского населения России (0–14 лет) в 2024 году, 2025",
        "ЦНИИОИЗ Минздрава России: Общая заболеваемость детского населения России (0–14 лет) в 2024 году, 2025",
        "ЦНИИОИЗ Минздрава России: Заболеваемость детского населения России (15–17 лет) в 2024 году, 2025",
        "ЦНИИОИЗ Минздрава России: Общая заболеваемость детского населения России (15–17 лет) в 2024 году, 2025",
    ],
    "source_locator": {"section": "1.3 Эпидемиология", "printed_page": 9, "references": [16, 17, 18, 19]},
    "provenance": "secondary_transcription_of_federal_statistical_observation",
    "rights_status": "limited_factual_observations_only_no_bulk_reuse_asserted",
}

ALIASES = ["атопический дерматит", "atopic dermatitis", "атд"]


def _row(*, identifier, population, year, metric, unit, value, source,
         locator, denominator_definition, limitation, method):
    return {
        "id": identifier,
        "disease": "Атопический дерматит",
        "territory": "RU",
        "geography": "Российская Федерация",
        "geography_level": "national",
        "population": population,
        "scope": "exact_icd",
        "codes": ["L20"],
        "aliases": list(ALIASES),
        "metric": metric,
        "year": year,
        "period": str(year),
        "value": value,
        "unit": unit,
        "denominator_definition": denominator_definition,
        "method": method,
        "status": "reference_only",
        "source": dict(source),
        "locator": dict(locator),
        "limitations": limitation,
        "eligible_population": None,
        "usable_in_financial_model": False,
        "usable_as_eligible_population": False,
        "extrapolation_allowed": False,
    }


def records():
    """Return age-scoped, source-attributed L20 observations without cohort promotion."""
    out = []
    adult_population = "Взрослое население 18 лет и старше"
    adult_denominator = (
        "Соответствующее взрослое население 18+; публикация сообщает частоту на "
        "100 000, но не даёт абсолютную численность случаев и точный знаменатель "
        "в лицах. Обратный расчёт из округлённой частоты не выполняется."
    )
    for metric, value, label in (
        ("registered_total", 131.4, "prevalence"),
        ("first_diagnosis", 41.4, "incidence"),
    ):
        out.append(_row(
            identifier=f"GNCDK-AD-L20-ADULT-2023:{metric}",
            population=adult_population,
            year=2023,
            metric=metric,
            unit="per_100000_population",
            value=value,
            source=ADULT_SOURCE,
            locator={
                "figure": "23",
                "printed_page": 23,
                "pdf_page_fragment": 19,
                "row": "Российская Федерация",
                "measure": label,
                "year": 2023,
            },
            denominator_definition=adult_denominator,
            method="Published age-specific prevalence/incidence rate per 100,000, transcribed from Figure 23; no conversion to persons.",
            limitation=(
                "Age-specific historical rate, not an absolute patient count or "
                "drug-eligible cohort. Adult severity, treatment line and other "
                "clinical filters are not quantified by this source."
            ),
        ))

    child_017_population = "Дети 0–17 лет"
    child_017_denominator = (
        "Детское население 0–17 лет; публикация сообщает распространённость и "
        "первичную заболеваемость на 100 000 соответствующего населения."
    )
    child_017_source = {
        **ADULT_SOURCE,
        "title": "Дерматовенерология в Российской Федерации: итоги 2023 г. — рисунок 22",
        "url": "https://vestnikdv.ru/jour/article/view/16795/ru_RU",
        "provenance": "published_analysis_of_federal_statistical_observation",
    }
    for metric, value, label in (
        ("registered_total", 1430.4, "prevalence"),
        ("first_diagnosis", 621.0, "incidence"),
    ):
        out.append(_row(
            identifier=f"GNCDK-AD-L20-CHILD-0-17-2023:{metric}",
            population=child_017_population,
            year=2023,
            metric=metric,
            unit="per_100000_population",
            value=value,
            source=child_017_source,
            locator={
                "figure": "22",
                "printed_page": 22,
                "pdf_page_fragment": 18,
                "row": "Российская Федерация",
                "measure": label,
                "year": 2023,
            },
            denominator_definition=child_017_denominator,
            method="Published age-specific prevalence/incidence rate per 100,000, transcribed from Figure 22; no conversion to persons.",
            limitation=(
                "Aggregate 0–17 rate overlaps the separately reported 0–14 series; "
                "do not add the two age groups or derive 15–17 values by subtraction. "
                "This is not a treatment-eligible cohort."
            ),
        ))

    # Secondary guideline values fill prevalence and the 15–17 age band while
    # the underlying primary statistical collections are not yet indexed here.
    for population, metric, value, label in (
        ("Дети 0–14 лет", "registered_total", 1464.9, "prevalence"),
        ("Подростки 15–17 лет", "registered_total", 1129.0, "prevalence"),
        ("Подростки 15–17 лет", "first_diagnosis", 364.9, "incidence"),
    ):
        out.append(_row(
            identifier=f"CLINREC-AD-L20-2024:{population}:{metric}",
            population=population,
            year=2024,
            metric=metric,
            unit="per_100000_population",
            value=value,
            source=GUIDELINE_SOURCE,
            locator={
                "section": "1.3",
                "printed_page": 9,
                "references": [16, 17] if population == "Дети 0–14 лет" else [18, 19],
                "row": "Российская Федерация",
                "measure": label,
                "year": 2024,
            },
            denominator_definition=(
                f"Соответствующее население: {population}; клинические рекомендации "
                "публикуют показатель на 100 000, абсолютное число не приводится."
            ),
            method=(
                "Secondary transcription from the pediatric clinical recommendation, "
                "section 1.3, citing Federal Statistical Observation and the listed "
                "Ministry/TSNIIOIZ statistical collections; underlying collections "
                "are not yet loaded as primary records in this adapter."
            ),
            limitation=(
                "Secondary source; rate only, no absolute patient count or treatment-eligible "
                "cohort. Do not combine age bands or infer an unreported age-specific count."
            ),
        ))

    child_population = "Дети 0–14 лет"
    child_denominator = (
        "Детское население 0–14 лет; таблица содержит число впервые "
        "диагностированных пациентов и частоту на 100 000 детского населения. "
        "Источник исключает ДНР, ЛНР, Запорожскую и Херсонскую области."
    )
    for year, count, rate in (
        (2023, 169659, 669.7),
        (2024, 159860, 636.3),
    ):
        for unit, value, column in (
            ("persons", count, "absolute_cases"),
            ("per_100000_population", rate, "rate_per_100000_children"),
        ):
            out.append(_row(
                identifier=f"CNIIIOIZ-AD-L20-CHILD-0-14-{year}:{unit}",
                population=child_population,
                year=year,
                metric="first_diagnosis",
                unit=unit,
                value=value,
                source=CHILD_SOURCE,
                locator={
                    "table": "5.82",
                    "printed_page": 169,
                    "pdf_page_fragment": 169,
                    "row": "Российская Федерация",
                    "column": column,
                    "year": year,
                },
                denominator_definition=(
                    child_denominator
                    + (" Для показателей 2024 года знаменатель рассчитан по населению на 01.01.2024."
                       if year == 2024 else
                       " Для показателей 2023 года дата среза знаменателя в примечании не указана.")
                ),
                method="Absolute first-diagnosis count and corresponding rate transcribed from table 5.82; not prevalence.",
                limitation=(
                    "Incident diagnoses only, not registered prevalent stock and "
                    "not a treatment-eligible cohort. For 2024 the source denominator is "
                    "population as of 01.01.2024 and excludes DNR, LNR, Zaporizhzhia and "
                    "Kherson regions. Do not combine with the adult 18+ series or infer adult counts."
                ),
            ))
    return out

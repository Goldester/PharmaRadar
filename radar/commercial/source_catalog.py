"""Explicit coverage and limitations of Russian sources used by Commercial Intelligence."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SOURCES = (
    {
        "id": "clinicaltrials_gov",
        "name": "ClinicalTrials.gov API v2",
        "role": "Trial protocol, eligibility criteria, age, sex, phases and interventions",
        "implementation": "adapter_present_not_live_tested",
        "coverage": "International protocols; not a Russian patient registry",
        "scope": "all_therapeutic_areas",
        "evidence_path": None,
        "url": "https://clinicaltrials.gov/api/v2/",
        "limitation": "Trial enrollment and protocol criteria do not measure the Russian addressable population.",
    },
    {
        "id": "europe_pmc",
        "name": "Europe PMC REST",
        "role": "Publication and abstract discovery for epidemiology and treatment patterns",
        "implementation": "adapter_present_not_live_tested",
        "coverage": "International literature index; bounded first-page abstract search",
        "scope": "all_therapeutic_areas",
        "evidence_path": None,
        "url": "https://www.ebi.ac.uk/europepmc/webservices/rest/",
        "limitation": "Search matches are candidates, not validated estimates; no full-text retrieval or universal Russian coverage.",
    },
    {
        "id": "moh_price_limits",
        "name": "Минздрав РФ · реестр предельных отпускных цен",
        "role": "Registered maximum manufacturer prices for matched INN and presentation",
        "implementation": "adapter_present_not_live_tested",
        "coverage": "Russian registered price rows; paginated search up to configured page cap",
        "scope": "all_therapeutic_areas",
        "evidence_path": "data/evidence/dossier_competitors/olaparib_ru_prices.html",
        "url": "https://pots.minzdrav.gov.ru/public_price_limits",
        "limitation": "Price ceiling excluding VAT is not tender price, net realized price or future product price. Exact dose and pack matching remain manual; page cap may truncate large result sets.",
    },
    {
        "id": "grls",
        "name": "ГРЛС · Государственный реестр лекарственных средств",
        "role": "Registered Russian products, registration details and instructions",
        "implementation": "frozen_snapshot_parser_present",
        "coverage": "Active-products workbook captured 2026-11-26; local parser checks workbook SHA and dated sheet marker",
        "scope": "all_therapeutic_areas",
        "evidence_path": "data/evidence/dossier_competitors/grls_active_20261126.xlsx",
        "url": "https://grls.minzdrav.gov.ru/GRLS.aspx",
        "limitation": "Snapshot is not a live adapter; registration or INN match does not prove a target indication, treatment-line fit or market volume.",
    },
    {
        "id": "eis_contracts",
        "name": "ЕИС · закупки",
        "role": "Public procurement contracts and observed contract terms",
        "implementation": "local_snapshot_parser_present_not_live",
        "coverage": "Local Gosplan mirror JSON snapshots of EIS contracts; no live EIS search",
        "scope": "all_therapeutic_areas",
        "evidence_path": "data/evidence/procurement/gosplan_moscow.json",
        "url": "https://zakupki.gov.ru/epz/contract/search/results.html",
        "limitation": "Only local Gosplan mirror snapshots are parsed; no live EIS SOAP/API access is configured. Contract prices require package, quantity, period and supply-condition normalization; they are not manufacturer net prices.",
    },
    {
        "id": "russian_oncology_statistics",
        "name": "МНИОИ им. П. А. Герцена · онкологическая статистика",
        "role": "Annual new cases and registered patient population for selected cancer sites",
        "implementation": "frozen_reference_only",
        "coverage": "2024 national oncology report; repository fact rows currently include prostate cancer C61",
        "scope": "oncology_only",
        "evidence_path": "reports/russia_evidence.json",
        "url": "https://glavonco.ru/upload/onco2024.pdf",
        "limitation": "Do not generalize oncology statistics to other diseases, or all-stage counts to a narrow treatment-line cohort.",
    },
    {
        "id": "clinical_guidelines",
        "name": "Рубрикатор клинических рекомендаций Минздрава РФ",
        "role": "Indication-specific treatment pathways and clinical eligibility context",
        "implementation": "reference_only_manual",
        "coverage": "Guideline references currently captured for selected indications, including prostate cancer",
        "scope": "indication_specific",
        "evidence_path": "reports/russia_evidence.json",
        "url": "https://cr.minzdrav.gov.ru/",
        "limitation": "No universal parser or automatic mapping from a protocol to a Russian treatment-line population.",
    },
    {
        "id": "rosstat",
        "name": "Росстат · официальная статистика",
        "role": "Potential source for population denominators and selected health statistics",
        "implementation": "not_mapped",
        "coverage": "No indication-specific table, denominator or stable extraction route approved in this module",
        "scope": "potentially_general",
        "evidence_path": None,
        "url": "https://rosstat.gov.ru/",
        "limitation": "Do not populate market estimates until the exact table, reporting period, population definition and retrieval method are documented.",
    },
)


def catalog(root=ROOT):
    root = Path(root)
    rows = []
    for source in SOURCES:
        row = dict(source)
        path = source.get("evidence_path")
        row["evidence_present"] = bool(path and (root / path).is_file())
        rows.append(row)
    return {
        "schema": "pharmaradar.commercial.source_catalog.v1",
        "generated_from": "repository source inventory; no live connectivity check",
        "sources": rows,
        "summary": {
            "adapter_present_not_live_tested": sum(x["implementation"] == "adapter_present_not_live_tested" for x in rows),
            "frozen_snapshot_only": sum(x["implementation"] == "frozen_snapshot_only" for x in rows),
            "frozen_snapshot_parser_present": sum(x["implementation"] == "frozen_snapshot_parser_present" for x in rows),
            "local_snapshot_parser_present_not_live": sum(x["implementation"] == "local_snapshot_parser_present_not_live" for x in rows),
            "reference_only_manual": sum(x["implementation"] == "reference_only_manual" for x in rows),
            "not_mapped": sum(x["implementation"] == "not_mapped" for x in rows),
        },
        "warning": "Source presence in this catalog does not establish live availability, data completeness, reuse rights or cohort applicability.",
    }

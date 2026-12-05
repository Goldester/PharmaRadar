"""Official Russian clinical-recommendation catalogue metadata fallback.

The dynamic Mendeley index remains the primary discovery adapter. These
source-checked catalogue records keep the four release-validation cases
visible when that index is unavailable; they are metadata only, not directives.
"""
SOURCE_NAME = "Russian Ministry of Health clinical recommendation catalogue (manual metadata fallback)"
CHECKED_ON = "2026-12-05"


def _doc(*, ident, title, edition, url, scope, match_scope):
    return dict(
        id=ident, country="RU", organization="Министерство здравоохранения Российской Федерации",
        title=title, edition=edition, publication_date=None, source_date=None,
        url=url, document_type="clinical_practice_guideline",
        access="official_catalogue_metadata_only", status="needs_manual_review",
        source_status="found_metadata_only", coverage="partial",
        checked_on=CHECKED_ON, rights_status="public_catalogue_metadata_only",
        match_scope=match_scope, scope=scope,
    )


CATALOGUE_DOCS = {
    "G20": [
        _doc(
            ident="RU:CR:716_2", title="Болезнь Паркинсона",
            edition="2022 (ID 716_2)",
            url="https://cr.minzdrav.gov.ru/view-cr/716_2",
            match_scope="related_group_not_exact",
            scope=("Official rubricator metadata for a Parkinsonism guideline. Scope also includes "
                   "secondary parkinsonism/related syndromes; this is not a G20-only eligible cohort. "
                   "Dynamic index retrieval was unavailable in the live check; no directive text extracted."),
        ),
    ],
    "E11": [
        _doc(
            ident="RU:CR:290_2", title="Сахарный диабет 2 типа у взрослых",
            edition="2022 (ID 290_2)",
            url="https://cr.minzdrav.gov.ru/view-cr/290_2",
            match_scope="subcodes_only",
            scope=("Adult type 2 diabetes guideline; indexed ICD scope is E11.2–E11.9. "
                   "A parent E11 query must not imply identical coverage of every subtype. "
                   "No directive text extracted by this metadata fallback."),
        ),
    ],
    "C34": [
        _doc(
            ident="RU:CR:30_5", title="Злокачественное новообразование бронхов и легкого",
            edition="2025 (ID 30_5)",
            url="https://cr.minzdrav.gov.ru/preview-cr/30_5",
            match_scope="exact_code_family",
            scope=("C34 family document. Clinical applicability still depends on histology, stage, "
                   "molecular markers and treatment line; no patient cohort or regimen is inferred "
                   "from the catalogue entry."),
        ),
    ],
    "I27.0": [
        _doc(
            ident="RU:CR:159_2",
            title="Легочная гипертензия, включая хроническую тромбоэмболическую легочную гипертензию",
            edition="2024 (ID 159_2)",
            url="https://cr.minzdrav.gov.ru/view-cr/159_2",
            match_scope="related_group_not_exact",
            scope=("Broad pulmonary-hypertension document that includes CTEPH; not an I27.0-only "
                   "or group-1-PAH recommendation set. Confirm WHO group and hemodynamic subtype. "
                   "No directive text extracted by this metadata fallback."),
        ),
    ],
}


def checked_facts(selected):
    return list(CATALOGUE_DOCS.get(selected.get("code"), [])), []

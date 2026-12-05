"""Source-checked US guideline metadata and AAN early-Parkinson directives.

Only paraphrased, source-checked AAN recommendations are represented as
guideline evidence. Other US records are metadata-only until their full
patient-stratum-specific recommendations are reviewed.
"""
SOURCE_NAME = "US clinical guideline catalogues (AAN/ADA/ASCO/CHEST)"
CHECKED_ON = "2026-12-05"
AAN_URL = "https://www.aan.com/Guidelines/Home/GetGuidelineContent/1048"
AAN_DOC_ID = "US:AAN:PD:2021"
AAN_HISTORY_URL = "https://pubmed.ncbi.nlm.nih.gov/11781398/"
AAN_HISTORY_DOC_ID = "US:AAN:PD:2002"


def _doc(*, ident, organization, title, edition, url, scope,
         publication_date=None, source_date=None, access="official_guideline_metadata_only",
         source_status="found_metadata_only", rights_status="metadata_only",
         document_type="clinical_practice_guideline"):
    return dict(
        id=ident, country="US", organization=organization, title=title,
        edition=edition, publication_date=publication_date, source_date=source_date,
        url=url, document_type=document_type, access=access,
        status="needs_manual_review", source_status=source_status,
        coverage="partial", checked_on=CHECKED_ON, rights_status=rights_status,
        scope=scope,
    )


AAN_DOC = _doc(
    ident=AAN_DOC_ID, organization="American Academy of Neurology",
    title="Dopaminergic Therapy for Motor Symptoms in Early Parkinson Disease",
    edition="2021", publication_date="2021-11-16", source_date="2021-11-16",
    url=AAN_URL, access="public_guideline_pdf_manual_source_check",
    source_status="found", rights_status="paraphrase_only_no_text_redistribution",
    scope=("Early Parkinson disease and initiation of symptomatic pharmacological treatment for motor "
           "symptoms only. It does not cover all stages or establish disease-modifying treatment. "
           "Currentness and clinical applicability require independent review."),
)


AAN_HISTORY_DOC = _doc(
    ident=AAN_HISTORY_DOC_ID, organization="American Academy of Neurology",
    title="Practice parameter: initiation of treatment for Parkinson's disease: an evidence-based review",
    edition="2002", publication_date="2002-01-08", source_date="2002-01-08",
    url=AAN_HISTORY_URL, access="PubMed_abstract",
    source_status="found", rights_status="abstract_metadata_only",
    scope=("Retired historical guideline; only PubMed abstract metadata was checked. The abstract "
           "states that the 1993 AAN parameter considered levodopa the most effective PD drug; "
           "the 2002 parameter states either levodopa or a dopamine agonist can be used to initiate "
           "symptomatic therapy and that selegiline has very mild symptomatic benefit. This is "
           "historical option evidence, not current prescribing advice or a full-text extraction."),
)


def _timing(*, first_date=None, precision=None, first_edition=None,
            status="edition_only_first_inclusion_unknown", basis=None, scope=None):
    evidence_ids = [AAN_HISTORY_DOC_ID, AAN_DOC_ID] if first_edition or scope else [AAN_DOC_ID]
    return dict(
        status=status, edition="2021",
        first_documented_inclusion_date=first_date,
        exact_date=first_date if precision == "day" else None,
        precision=precision, interval=None,
        first_inclusion_edition=first_edition, basis=basis, scope=scope,
        evidence_doc_ids=evidence_ids,
    )


def _row(*, section, locator_page, original, kind, inns, line, cohort,
         statement, polarity="positive", strength="Level B", form=None, timing=None):
    return dict(
        doc_id=AAN_DOC_ID, country="US", kind=kind, original=original,
        inns=list(inns), class_id=None, route=None, form=form, line=line,
        cohort=dict(cohort), statement=statement, polarity=polarity,
        strength=strength, section="Recommendation " + section,
        locator=dict(pdf_page=locator_page, recommendation=section),
        source_url=AAN_URL + "#page=" + str(locator_page),
        checked_on=CHECKED_ON, source_status="found",
        review_status="source_checked_needs_clinical_review",
        evidence_status="manual_source_checked_directive",
        consumer_drug_projection_allowed=False, registration=None, actual_use=None,
        complete_regimen_verified=False,
        subtype_applicability="early_PD_motor_symptoms_only",
        redistribution_allowed=False, timing=timing or _timing(),
    )


AAN_ROWS = [
    _row(
        section="1b", locator_page=85, original="levodopa", kind="drug",
        inns=["levodopa"], line="initial dopaminergic therapy",
        cohort={"disease_stage": "early", "symptoms": "motor", "treatment_needed": True},
        statement=("For early Parkinson disease with motor symptoms requiring treatment, "
                   "prefer levodopa as the initial dopaminergic therapy."),
        timing=_timing(
            first_date="1993", precision="year", first_edition="1993",
            status="first_documented_mention",
            basis="The 2002 AAN abstract states that the 1993 AAN practice parameter considered levodopa the most effective PD drug.",
            scope="Historical drug inclusion in an AAN PD treatment parameter; not proof that the 2021 preferential wording was present in 1993.",
        ),
    ),
    _row(
        section="1c", locator_page=85, original="dopamine agonists", kind="class",
        inns=[], line="initial dopaminergic therapy",
        cohort={"disease_stage": "early", "age_upper_exclusive": 60,
                "age_unit": "years", "dyskinesia_risk": "higher"},
        statement=("A dopamine agonist is an alternative initial option only for selected patients "
                   "younger than 60 years with higher risk of dyskinesia."),
        strength="Level C",
        timing=_timing(
            first_date="2002-01-08", precision="day", first_edition="2002",
            status="first_documented_initial_therapy_option",
            basis="The 2002 AAN practice parameter states either levodopa or a dopamine agonist can be used to initiate symptomatic therapy.",
            scope="Drug-class option in initial symptomatic therapy; not the same age/risk restrictions as the 2021 recommendation.",
        ),
    ),
    _row(
        section="1d", locator_page=85, original="dopamine agonists", kind="class",
        inns=[], line="initial dopaminergic therapy",
        cohort={"disease_stage": "early", "age_lower_exclusive": 70,
                "age_unit": "years", "risk_factors": [
                    "prior impulse-control disorder", "cognitive impairment",
                    "excessive daytime sleepiness", "hallucinations",
                ]},
        statement=("Avoid dopamine agonists in early Parkinson disease when medication-adverse-effect "
                   "risk is high, including older age or the listed neuropsychiatric/sleep risk factors."),
        polarity="negative", strength="Level B",
        timing=_timing(
            first_date="2002-01-08", precision="day", first_edition="2002",
            status="first_documented_initial_therapy_option",
            basis="The 2002 AAN practice parameter states either levodopa or a dopamine agonist can be used to initiate symptomatic therapy.",
            scope="Drug-class option in initial symptomatic therapy; not the same age/risk restrictions as the 2021 recommendation.",
        ),
    ),
    _row(
        section="2a", locator_page=86, original="levodopa immediate-release", kind="drug",
        inns=["levodopa"], line="initial levodopa formulation",
        cohort={"disease_stage": "early", "symptoms": "motor"},
        statement=("At initiation in early Parkinson disease, prefer immediate-release levodopa "
                   "over controlled-release levodopa or levodopa/carbidopa/entacapone."),
        form="immediate-release",
    ),
    _row(
        section="6b", locator_page=93, original="MAO-B inhibitors", kind="class",
        inns=[], line="initial dopaminergic therapy",
        cohort={"disease_stage": "early", "symptoms": "motor", "symptom_severity": "mild"},
        statement=("An MAO-B inhibitor is an optional initial dopaminergic therapy for mild motor "
                   "symptoms in early Parkinson disease."),
        strength="Level C",
    ),
]


US_CATALOGUE_DOCS = {
    "E11": [
        _doc(
            ident="US:ADA:STANDARDS:2026", organization="American Diabetes Association",
            title="Standards of Care in Diabetes—2026: Pharmacologic Approaches to Glycemic Treatment",
            edition="2026",
            url="https://diabetesjournals.org/care/article/49/Supplement_1/S183/163934",
            scope=("Pharmacologic treatment guidance for diabetes. Selection depends on comorbidity, "
                   "cardiovascular/renal profile and glycemic status. Metadata only in this fallback; "
                   "no drug-by-line recommendation was extracted."),
        ),
    ],
    "C34": [
        _doc(
            ident="US:ASCO:NSCLC:2026.3.4", organization="American Society of Clinical Oncology",
            title="Therapy for Stage IV NSCLC With Driver Alterations: Living Guideline",
            edition="2026.3.4", publication_date="2026-10-29", source_date="2026-10-29",
            url="https://www.asco.org/thoracic-cancer-guidelines",
            scope=("Stage IV non-small-cell lung cancer with driver alterations only. This is not a "
                   "complete C34 map; histology, stage, molecular alteration and line must match."),
        ),
    ],
    "I27.0": [
        _doc(
            ident="US:CHEST:PAH:2019", organization="American College of Chest Physicians",
            title="Therapy for Pulmonary Arterial Hypertension in Adults: Update of the CHEST Guideline and Expert Panel Report",
            edition="2019 update",
            url="https://pubmed.ncbi.nlm.nih.gov/30660783/",
            scope=("Adult PAH therapy guideline. It is not a guideline for every pulmonary-hypertension "
                   "subtype; verify group 1 PAH and hemodynamic classification. Metadata only in this fallback."),
        ),
    ],
    "K50": [
        _doc(
            ident="US:ACG:CD:2025", organization="American College of Gastroenterology",
            title="ACG Clinical Guideline: Management of Crohn's Disease in Adults",
            edition="2025", source_date="2025-06",
            url="https://gi.org/wp-content/uploads/2018/04/ACG_CrohnsHighight2025.pdf",
            scope=("Adult patients with suspected, newly diagnosed or established Crohn's disease, "
                   "including luminal, fistulizing and stricturing phenotypes. The 2025 ACG highlight "
                   "is catalogued as metadata only here; no treatment statements were extracted."),
        ),
        _doc(
            ident="US:AGA:CD:2025", organization="American Gastroenterological Association",
            title="Pharmacological Management of Moderate-to-Severe Crohn's Disease",
            edition="2025; living guideline reviewed 2026-03",
            publication_date="2025-11-20", source_date="2026-03",
            url="https://gastro.org/clinical-guidance/pharmacological-management-of-moderate-to-severe-crohns-disease/",
            scope=("Adult outpatients with moderate-to-severely active Crohn's disease; pharmacological "
                   "management only. The AGA living-guideline panel reviewed evidence in March 2026 "
                   "and issued no new or amended recommendations. Not applicable by default to "
                   "pediatric or mild disease. Metadata only here; no recommendations extracted."),
        ),
    ],
}


def checked_facts(selected):
    code = selected.get("code")
    if code == "G20":
        return [AAN_HISTORY_DOC, AAN_DOC], list(AAN_ROWS)
    return list(US_CATALOGUE_DOCS.get(code, [])), []

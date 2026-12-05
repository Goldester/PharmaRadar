"""Source-checked Chinese guideline catalogue metadata.

This module deliberately returns document metadata only. It does not copy
publisher text, infer drug recommendations from abstracts, or treat a related
subtype guideline as an exact whole-disease recommendation.
"""
CHECKED_ON = '2026-12-05'


def _doc(*, ident, title, edition, url, organization, scope,
         publication_date=None, source_date=None, document_type='clinical_practice_guideline',
         rights_status='metadata_and_abstract_only', match_scope='exact_disease_family',
         license_url=None, doi=None, pmid=None):
    doc = dict(
        id=ident, country='CN', organization=organization, title=title,
        edition=edition, publication_date=publication_date, source_date=source_date,
        url=url, document_type=document_type,
        access='publisher_metadata_only', status='needs_manual_review',
        source_status='found_metadata_only', coverage='partial',
        checked_on=CHECKED_ON, rights_status=rights_status,
        match_scope=match_scope, scope=scope,
    )
    if license_url:
        doc['license_url'] = license_url
    if doi:
        doc['doi'] = doi
    if pmid:
        doc['pmid'] = pmid
    return doc


CATALOGUE_DOCS = {
    'G40': [
        _doc(
            ident='CN:EXPERT_CONSENSUS:FOCAL_EPILEPSY:2025',
            organization='Chinese expert panel (24-member Delphi panel)',
            title='Sodium channel blockers for the treatment of focal epilepsy: A Chinese expert consensus',
            edition='2025',
            publication_date='2025-04',
            source_date='2025-03-12',
            url='https://pubmed.ncbi.nlm.nih.gov/40121855/',
            doi='10.1016/j.seizure.2025.02.016',
            pmid='40121855',
            document_type='expert_consensus',
            rights_status='publisher_license_not_verified_metadata_only',
            match_scope='related_subtype_not_all_epilepsy',
            scope=('Chinese expert consensus developed through a three-round modified Delphi process with 24 experts; '
                   'nine statements concern sodium-channel blockers for focal epilepsy. The abstract names '
                   'oxcarbazepine, lamotrigine, lacosamide, eslicarbazepine, topiramate, zonisamide and cenobamate. '
                   'This is not a national NHC guideline and applies to focal epilepsy only, not every G40 subtype. '
                   'Full text and article-level reuse license were not verified; metadata only, no regimen extracted.'),
        ),
    ],
    'K50': [
        _doc(
            ident='CN:CMA:CROHN:2023:2024',
            organization='Inflammatory Bowel Disease Group, Chinese Society of Gastroenterology, Chinese Medical Association; Inflammatory Bowel Disease Quality Control Center of China',
            title='2023 Chinese National Clinical Practice Guideline on Diagnosis and Management of Crohn’s Disease',
            edition='2023',
            publication_date='2024-07-20',
            source_date='2024-07-02',
            url='https://csg.cma.org.cn/csg/a/yz1zhd',
            rights_status='CC_BY_NC_ND_4.0_metadata_only_no_derivative_extraction',
            license_url='https://creativecommons.org/licenses/by-nc-nd/4.0/',
            scope=('Official Chinese Society of Gastroenterology page publishes the Crohn disease guideline in full; '
                   'the linked Chinese Medical Journal article identifies the Chinese CD population and 2023 guideline. '
                   'Journal online publication 2024-07-02; issue publication 2024-07-20. The article is CC BY-NC-ND 4.0; '
                   'only bibliographic metadata is retained here, with no recommendation text or drug-regimen extraction. '
                   'The official page remains the source for clinical consultation.'),
        ),
    ],
    'G20': [
        _doc(
            ident='CN:CMA:PD:2026:5', organization='Chinese Society of Parkinson’s Disease and Movement Disorders; Chinese Medical Doctor Association',
            title='Chinese Guidelines for the Treatment of Parkinson’s Disease (Fifth Edition)',
            edition='2026', publication_date='2026-06-08',
            url='https://doi.org/10.3760/cma.j.cn113694-20260101-00001',
            scope=('Fifth edition; the indexed abstract describes stage-specific treatment and coverage of '
                   'motor/non-motor symptoms plus pharmacological and non-pharmacological interventions. '
                   'No individual drug recommendation or first-inclusion date is extracted.'),
        ),
    ],
    'E11': [
        _doc(
            ident='CN:CDS:T2D:2024', organization='Chinese Diabetes Society',
            title='Guideline for the Prevention and Treatment of Diabetes Mellitus in China (2024 edition)',
            edition='2024', url='https://www.sinomed.ac.cn/article.do?ui=2025169706',
            scope=('The indexed record identifies a 2024 national diabetes guideline with chapters covering '
                   'type 2 diabetes and pharmacological treatment. The retrieved record does not provide '
                   'a verified drug-by-line recommendation; metadata only.'),
        ),
    ],
    'C34': [
        _doc(
            ident='CN:CMA:LUNG_CANCER:2026', organization='Oncology Society of Chinese Medical Association',
            title='Guideline for Clinical Diagnosis and Treatment of Lung Cancer (2026 edition)',
            edition='2026', publication_date='2026-09-23',
            url='https://doi.org/10.3760/cma.j.cn112152-20260511-00228',
            scope=('2026 edition; the abstract reports updates to perioperative and stage III NSCLC therapy '
                   'and molecularly stratified treatment for EGFR, ALK, KRAS G12C, HER2 and MET. '
                   'Exact regimens require the full guideline and stage/biomarker matching.'),
        ),
    ],
    'I27.0': [
        _doc(
            ident='CN:CMA:PH:2021', organization='Chinese Thoracic Society; Chinese Association of Chest Physicians',
            title='Chinese Guidelines for the Diagnosis and Treatment of Pulmonary Hypertension (2021 edition)',
            edition='2021', publication_date='2021-01-05',
            url='https://doi.org/10.3760/cma.j.cn112137-20201008-02778',
            scope=('General pulmonary-hypertension guideline that includes PAH. Confirm WHO group and '
                   'hemodynamic subtype before applying a recommendation to I27.0. Metadata only.'),
        ),
        _doc(
            ident='CN:CMA:CTEPH:2024', organization='Chinese Thoracic Society; Chinese Association of Chest Physicians',
            title='Guidelines for the Diagnosis and Treatment of Chronic Thromboembolic Pulmonary Hypertension (2024 edition)',
            edition='2024', publication_date='2024-06-25',
            url='https://doi.org/10.3760/cma.j.cn112137-20240116-00117',
            document_type='related_subtype_guideline',
            match_scope='related_group_not_exact',
            scope=('CTEPH is a distinct pulmonary-hypertension subgroup, not idiopathic/primary PAH. '
                   'Retain as a related document only; do not project its recommendations to all I27.0 patients.'),
        ),
        _doc(
            ident='CN:CMA:ACHD_PAH:2026', organization='Chinese Society of Cardiology; Chinese Medical Doctor Association',
            title='Guideline for Diagnosis and Treatment of Pulmonary Arterial Hypertension Associated with Adult Congenital Heart Disease',
            edition='2026', publication_date='2026-01-24',
            url='https://doi.org/10.3760/cma.j.cn112148-20251003-00690',
            document_type='related_subtype_guideline',
            match_scope='related_subtype_not_all_PAH',
            scope=('Applies to PAH associated with adult congenital heart disease only; it is not a general '
                   'PAH guideline and must not be projected to idiopathic or other PAH subtypes.'),
        ),
    ],
}


def checked_facts(selected):
    return list(CATALOGUE_DOCS.get(selected.get('code'), [])), []

"""Source-checked Japanese guideline metadata and narrowly scoped facts.

Metadata-only records are not recommendations. Copyright or licence restrictions
are preserved on each document and no protected guideline text is copied.
"""
TITLE = 'Essential points from evidence-based clinical practice guideline for chronic kidney disease 2023'
URL = 'https://doi.org/10.1007/s10157-024-02497-4'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'
DOC_ID = 'JP:JSN:CKD:2023:2024-english-digest'
CHECKED_ON = '2026-12-05'


def _catalogue_doc(*, ident, organization, title, edition, url, scope,
                   publication_date=None, source_date=None, rights_status='metadata_only',
                   license_url=None, rights_url=None, document_type='clinical_practice_guideline'):
    return dict(
        id=ident, country='JP', organization=organization, title=title,
        edition=edition, publication_date=publication_date, source_date=source_date,
        url=url, document_type=document_type,
        access='official_catalogue_metadata_only', status='needs_manual_review',
        source_status='found_metadata_only', coverage='partial',
        checked_on=CHECKED_ON, rights_status=rights_status, license_url=license_url,
        rights_url=rights_url, scope=scope,
    )


CATALOGUE_DOCS = {
    'K50': [
        _catalogue_doc(
            ident='JP:JSGE:IBD:CROHN:2020',
            organization='Japanese Society of Gastroenterology',
            title='Evidence-based Clinical Practice Guidelines for Inflammatory Bowel Disease 2020 (2nd Edition)',
            edition='2020',
            publication_date='2020-11-15',
            source_date='2021-04-22',
            url='https://www.jsge.or.jp/committees/guideline/guideline/ibd.html',
            rights_status='permission_required_no_derivative_extraction',
            scope=('Official JSGE guideline catalogue covers both ulcerative colitis and Crohn disease; '
                   'the second edition was issued 2020-11-15. An English journal version appeared online '
                   '2021-04-22 (DOI 10.1007/s00535-021-01784-1). The official PDF states that reprinting '
                   'or copying requires prior permission; only metadata is retained, no recommendation text extracted.'),
        ),
    ],
    'G40': [
        _catalogue_doc(
            ident='JP:JSN:EPILEPSY:2018',
            organization='Japanese Society of Neurology',
            title='Clinical Practice Guidelines for Epilepsy 2018',
            edition='2018',
            publication_date='2018-03-15',
            url='https://www.neurology-jp.org/guidelinem/epilepsy/index.html',
            rights_status='publisher_permission_required_no_derivative_extraction',
            rights_url='https://www.neurology-jp.org/guidelinem/epilepsy/documents/Preface.pdf',
            scope=('Official Japanese Society of Neurology guideline includes adult epilepsy drug therapy, '
                   'including CQ3-2 for new-onset partial epilepsy. The publisher notice states that '
                   'copyright and reproduction rights belong to Igaku-Shoin and duplication requires '
                   'permission. Metadata only; no recommendation text extracted or projected to every G40 subtype.'),
        ),
    ],
    'G20': [
        _catalogue_doc(
            ident='JP:JSN:PD:2018', organization='Japanese Society of Neurology',
            title="Parkinson's Disease Clinical Practice Guideline 2018", edition='2018',
            url='https://neurology-jp.org/guidelinem/parkinson_2018.html',
            rights_status='manual_permission_required',
            scope=('Official society page confirms the 2018 guideline and chapters on L-dopa, '
                   'dopamine agonists, MAO-B/COMT inhibitors, other medicines, surgery and rehabilitation. '
                   'The page prohibits printing/reproduction and limits AI reuse; no recommendation text '
                   'or first-inclusion date was extracted.'),
        ),
    ],
    'E11': [
        _catalogue_doc(
            ident='JP:JDS:T2D:PHARM:2024', organization='Japan Diabetes Society',
            title=('A consensus statement from the Japan Diabetes Society: A proposed algorithm '
                   'for pharmacotherapy in people with type 2 diabetes - 2nd edition'),
            edition='2024', publication_date='2024-09',
            url='https://doi.org/10.1111/jdi.14202',
            document_type='society_consensus_statement',
            scope=('Japanese type 2 diabetes pharmacotherapy algorithm. The indexed abstract notes '
                   'updates for safety, fatty liver comorbidity and tirzepatide; exact treatment placement '
                   'requires source-level review. Metadata/abstract only.'),
        ),
    ],
    'C34': [
        _catalogue_doc(
            ident='JP:JLCS:LUNG_CANCER:2026', organization='Japanese Lung Cancer Society',
            title='Lung Cancer Clinical Practice Guidelines 2026 edition', edition='2026',
            url='https://www.haigan.gr.jp/publication/guideline/examination/',
            scope=('Official society catalogue lists the 2026 web edition and 2025/2024 archives. '
                   'Treatment applicability must be resolved by histology, stage, biomarkers and line; '
                   'no regimen was extracted from the catalogue page.'),
        ),
    ],
    'I27.0': [
        _catalogue_doc(
            ident='JP:JCS_JPCPHS:PH:2025', organization='Japanese Circulation Society and Japanese Pulmonary Circulation and Pulmonary Hypertension Society',
            title=('JCS/JPCPHS 2025 Guideline on Pulmonary Hypertension and Pulmonary Embolism/Deep Vein Thrombosis'),
            edition='2025', publication_date='2026-09-25', source_date='2026-09-25',
            url='https://www.jstage.jst.go.jp/article/circj/90/10/90_CJ-25-1144/_article',
            license_url='https://creativecommons.org/licenses/by-nc-nd/4.0/',
            rights_status='CC_BY_NC_ND_metadata_only_no_derivative_extraction',
            scope=('Broad pulmonary-hypertension and PE/DVT guideline, not an I27.0-only PAH guideline. '
                   'The full-text page is marked CC BY-NC-ND 4.0; only bibliographic metadata is retained.'),
        ),
    ],
}


def checked_facts(selected):
    code = selected.get('code')
    if code in CATALOGUE_DOCS:
        return list(CATALOGUE_DOCS[code]), []
    if code != 'N18':
        return [], []
    attribution = dict(
        author='Japanese Society of Nephrology',
        title=TITLE,
        url=URL,
        citation='Clinical and Experimental Nephrology 28, 473–495 (2024)',
        doi='10.1007/s10157-024-02497-4',
        pmid='38713253',
        pmcid='PMC11116248',
        license_url=LICENSE,
        changes='Structured paraphrase by PharmaRadar; not endorsed by the authors.',
    )
    doc = dict(
        id=DOC_ID, country='JP', organization='Japanese Society of Nephrology', title=TITLE,
        edition='2023', publication_date='2024-06', source_date='2024-05-07', url=URL, license=LICENSE,
        license_url=LICENSE, doi=attribution['doi'], pmid=attribution['pmid'], pmcid=attribution['pmcid'],
        authors=attribution['author'], attribution=attribution,
        access='public_full_text_repository_cc_by', status='needs_manual_review', coverage='partial',
        checked_on=CHECKED_ON, full_text_status='public_full_text_available_pending_runtime_fetch',
        full_text_sha256=None, rights_status='CC_BY_4_0',
        scope='English digest of the 2023 Japanese CKD guideline; not the full Japanese original; currentness and clinical review not established',
    )
    items = [
        dict(
            cq='4-5',
            cohort={
                'disease': 'diabetic kidney disease',
                'population': 'patients with DKD',
                'diabetes_status': 'present; diabetes type not specified in this CQ',
                'status': 'source_explicit',
            },
            strength='1A',
            statement='SGLT2 inhibitor use is recommended for patients with diabetic kidney disease to improve renal prognosis and reduce cardiovascular disease onset.',
            limitations='The CQ does not state a diabetes subtype, eGFR threshold, albuminuria threshold or background regimen; do not infer these criteria.',
            place_in_therapy='Recommended treatment class for DKD; sequence and treatment line are not specified in the CQ.',
        ),
        dict(
            cq='11-3',
            cohort={
                'disease': 'chronic kidney disease',
                'population': 'patients with CKD without diabetes mellitus and with proteinuria',
                'diabetes_status': 'absent',
                'proteinuria': 'present',
                'evidence_boundary': 'No evidence for benefit when initiating without proteinuria or at eGFR below 20 mL/min/1.73 m2',
                'status': 'source_explicit',
            },
            strength='1B',
            statement='SGLT2 inhibitor administration is recommended for patients with non-diabetic CKD and proteinuria to slow kidney-function decline and reduce cardiovascular events and death.',
            limitations='No evidence of improvement is stated for initiation without proteinuria or at eGFR below 20 mL/min/1.73 m2; this is an evidence gap, not a stated absolute contraindication.',
            place_in_therapy='Recommended treatment class for the stated non-diabetic proteinuric CKD cohort; sequence and treatment line are not specified in the CQ.',
        ),
    ]
    rows = []
    for item in items:
        cq = item['cq']
        rows.append(dict(
            doc_id=DOC_ID, country='JP', kind='class', original='SGLT2 inhibitors', inns=[],
            class_id=None, route=None, form=None, line=None, line_status='not_stated_in_source',
            place_in_therapy=item['place_in_therapy'], polarity='positive', strength=item['strength'],
            cohort=item['cohort'], statement=item['statement'], limitations=item['limitations'],
            section='CQ '+cq, locator=dict(cq=cq, chapter='Pharmacotherapy' if cq == '11-3' else 'Diabetic kidney disease'),
            source_url=URL, attribution=attribution, checked_on=CHECKED_ON, source_status='found',
            review_status='source_checked_needs_clinical_review', evidence_status='manual_source_checked_directive',
            consumer_drug_projection_allowed=False, registration=None, actual_use=None,
            complete_regimen_verified=False, subtype_applicability='not_established', redistribution_allowed=False,
            timing=dict(status='already_recommended_in_edition', edition='2023', exact_date=None,
                        precision=None, interval=None, evidence_doc_ids=[DOC_ID]),
        ))
    return [doc], rows

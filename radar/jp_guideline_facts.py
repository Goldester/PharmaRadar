"""Attributed source-checked facts from the JSN English digest, not an approved map."""
TITLE = 'Essential points from evidence-based clinical practice guideline for chronic kidney disease 2023'
URL = 'https://doi.org/10.1007/s10157-024-02497-4'
LICENSE = 'https://creativecommons.org/licenses/by/4.0/'
DOC_ID = 'JP:JSN:CKD:2023:2024-english-digest'


def checked_facts(selected):
    if selected.get('code') != 'N18':
        return [], []
    attribution = dict(author='Japanese Society of Nephrology', title=TITLE, url=URL,
                       citation='Clinical and Experimental Nephrology 28, 473–495 (2024)',
                       license_url=LICENSE, changes='Structured paraphrase by PharmaRadar; not endorsed by the authors.')
    doc = dict(id=DOC_ID, country='JP', organization='Japanese Society of Nephrology', title=TITLE,
               edition='2023', publication_date='2024-05-07', url=URL, license=LICENSE,
               authors=attribution['author'], attribution=attribution,
               access='manual_source_check_of_cc_by_article', status='needs_manual_review', coverage='partial',
               checked_on='2026-12-04', full_text_sha256=None,
               scope='English digest of 2023 guideline; currentness and clinical review not established')
    items = [
        ('4-5', 'Diabetic kidney disease', '1A',
         'The class is recommended for renal and cardiovascular benefit.', None),
        ('11-3', 'Nondiabetic CKD with proteinuria', '1B',
         'The class is recommended to improve kidney and cardiovascular outcomes.',
         'The same CQ reports insufficient evidence for benefit from initiation without proteinuria or at eGFR <20 mL/min/1.73 m2 (None D); not a contraindication claim.'),
    ]
    rows = []
    for cq, cohort, strength, statement, limit in items:
        rows.append(dict(doc_id=DOC_ID, country='JP', kind='class', original='SGLT2 inhibitors', inns=[],
                         class_id=None, route=None, form=None, line=None, polarity='positive', strength=strength,
                         cohort=dict(other=cohort), statement=statement, limitations=limit,
                         section='CQ '+cq, locator=dict(cq=cq), source_url=URL, attribution=attribution,
                         checked_on='2026-12-04', source_status='found',
                         review_status='source_checked_needs_clinical_review', evidence_status='manual_source_checked_directive',
                         consumer_drug_projection_allowed=False, registration=None, actual_use=None,
                         complete_regimen_verified=False, subtype_applicability='not_established', redistribution_allowed=False,
                         timing=dict(status='already_recommended_in_edition', edition='2023', exact_date=None,
                                     precision=None, interval=None, evidence_doc_ids=[DOC_ID])))
    return [doc], rows

"""Official VA/DoD catalogue metadata and separately checked edition facts."""
from html.parser import HTMLParser
from hashlib import sha256
import re
from urllib.parse import urljoin, urlsplit

CATALOG = 'https://www.healthquality.va.gov/guidelines/'
RIGHTS = 'https://department.va.gov/copyright-policy/'
HOSTS = {'www.healthquality.va.gov', 'healthquality.va.gov'}
SUMMARY = ('https://www.healthquality.va.gov/HEALTHQUALITY/guidelines/CD/ckd/'
           'CKD-CPG_2025-Provider-Summary_final_20250509.pdf')
DOC_ID = 'US:VA-DOD:CKD:2025:provider-summary'


def permitted(url):
    p = urlsplit(url)
    return p.scheme == 'https' and p.netloc.lower() in HOSTS and not p.query and not p.fragment


class Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.current = [dict(attrs).get('href') or '', []]

    def handle_data(self, data):
        if self.current is not None:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            href, text = self.current
            self.links.append((href, ' '.join(''.join(text).split())))
            self.current = None


def catalogue(raw, family_name):
    if not isinstance(raw, bytes) or not raw or len(raw) > 2_000_000:
        raise ValueError('invalid catalogue response')
    parser = Links()
    parser.feed(raw.decode('utf-8', errors='replace'))
    term = ' '.join(str(family_name or '').split())
    # A disease name, never a medicine or a preselected catalogue entry.
    if not term or len(term) > 200:
        raise ValueError('invalid disease title')
    if not parser.links or not any('guideline' in label.casefold() for _, label in parser.links):
        raise ValueError('catalogue identity not established')
    docs = {}
    for href, title in parser.links:
        if not re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', title, re.I):
            continue
        url = urljoin(CATALOG, href)
        path = urlsplit(url).path.lower()
        if not permitted(url) or not re.fullmatch(r'/(?:healthquality/)?guidelines/(?:[a-z0-9_-]+/)+(?:(?:index\.asp)?)', path):
            continue
        docs[url.casefold().removesuffix('index.asp')] = dict(
            id='US:VA:' + sha256(url.casefold().removesuffix('index.asp').encode()).hexdigest()[:24],
            country='US', organization='VA/DoD', title=title, edition=None,
            url=url, status='needs_manual_review', access='official_catalog_metadata',
            scope='Disease title match only; edition and therapy not verified', coverage='partial')
    return list(docs.values())


def checked_facts(selected):
    """Manual source observations, not an index of approved recommendations."""
    if selected.get('code') != 'N18':
        return [], []
    doc = dict(id=DOC_ID, country='US', title='VA/DoD CPG: Primary Care Management of Chronic Kidney Disease — Provider Summary',
               organization='VA/DoD', edition='2025, version 5.0', url=SUMMARY,
               access='manual_visual_source_check', status='needs_manual_review', coverage='partial',
               rights_policy=RIGHTS, rights_scope='government-produced factual recommendation context; no third-party material reproduced',
               checked_on='2026-12-04', full_text_sha256=None,
               scope='Three source-checked recommendations; no clinical approval, currentness or full-edition coverage asserted')
    items = (
        (15, 6, 'SGLT2 inhibitors', 'class', 'CKD with at least one of: type 2 diabetes, UACR >200 mg/g, heart failure',
         'Add to maximally tolerated ACE inhibitor or ARB; continue until dialysis starts.', 'Strong for'),
        (16, 6, 'GLP-1 receptor agonists', 'class', 'Type 2 diabetes and albuminuric CKD',
         'Add to ACE inhibitor or ARB.', 'Strong for'),
        (18, 7, 'Nonsteroidal mineralocorticoid receptor antagonists (example: finerenone)', 'class',
         'Type 2 diabetes; albuminuria >30 mg/g; eGFR >=25 mL/min/1.73 m2; potassium <4.8 mEq/L (all required)',
         'Add to maximally tolerated ACE inhibitor or ARB.', 'Weak for'),
    )
    rows = []
    for number, page, name, kind, cohort, action, strength in items:
        rows.append(dict(doc_id=DOC_ID, country='US', original=name, kind=kind, inns=[],
                         class_id=None, line=None, route=None, form=None,
                         cohort=dict(other=cohort), statement=action, polarity='positive', strength=strength,
                         section='Recommendation '+str(number), locator=dict(pdf_page=page, recommendation=number),
                         source_url=SUMMARY+'#page='+str(page), checked_on='2026-12-04',
                         review_status='source_checked_needs_clinical_review', source_status='found',
                         evidence_status='manual_source_checked_directive', consumer_drug_projection_allowed=False,
                         registration=None, actual_use=None, complete_regimen_verified=False,
                         subtype_applicability='not_established', redistribution_allowed=False,
                         timing=dict(status='already_recommended_in_edition', edition='2025', exact_date=None,
                                     precision=None, interval=None, evidence_doc_ids=[DOC_ID])))
    return [doc], rows


def coverage(page):
    """Independent counters: labels and candidates are not reviewed guidelines."""
    recommendations = page.get('recommendations', [])
    evidence = page.get('guideline_evidence', [])
    return dict(
        indexed_reviewed=sum(r.get('review_status') == 'indexed_verified' and r.get('source_status') == 'found' for r in recommendations),
        source_checked=sum(r.get('review_status') == 'source_checked_needs_clinical_review' for r in evidence),
        machine_extracted=sum(r.get('review_status') == 'machine_extracted_needs_clinical_review' for r in evidence),
        unreviewed_transcriptions=sum(r.get('review_status') == 'needs_manual_review' for r in recommendations),
        candidates=len(page.get('guideline_candidates', [])),
        related_document_evidence=len(page.get('related_document_evidence', [])),
        modality_evidence=len(page.get('modality_evidence', [])),
        regulatory_label_evidence=len(page.get('therapy_evidence', [])),
    )

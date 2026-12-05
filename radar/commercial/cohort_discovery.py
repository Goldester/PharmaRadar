"""Bounded epidemiology search; numeric candidates are never model inputs."""
from hashlib import sha256
import re
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from .sources import source_failure_kind

API = 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'
GROUPS = {
    'epidemiology': ('prevalence', 'incidence', 'epidemiology', 'population-based', 'распространенность', 'заболеваемость'),
    'clinical_subgroups': ('severity', 'subgroup', 'stage', 'phenotype', 'comorbidity', 'тяжесть', 'подгруппа', 'стадия'),
    'treatment_access': ('treated', 'treatment coverage', 'utilization', 'access to treatment', 'prescribing', 'untreated', 'охват лечением', 'доступность терапии', 'получали лечение'),
}
GEO = ('Russia', 'Russian Federation', 'Russian', 'Россия', 'России', 'Российская Федерация', 'Российской Федерации')
NUM = r'(?:\d{1,9}(?:[.,]\d{1,6})?)'
PERCENT = re.compile(r'\b(prevalence|incidence|treatment coverage|proportion of treated patients|proportion of untreated patients|распространенность|заболеваемость)\s*(?:was|were|of|:|=|составила|составил)\s*(' + NUM + r')\s*%', re.I)
RATE = re.compile(r'\b(incidence(?: rate)?|prevalence)\s*(?:was|of|:|=)\s*(' + NUM + r')\s*(?:per|/)\s*(1[ ,]?000|100[ ,]?000)\s*(person[- ]years?|persons?|population|people)\b', re.I)
PAIR = re.compile(r'\b(\d{1,9})\s+(?:of|out of)\s+(\d{1,9})\s+(?:participants|respondents|patients|subjects)\b', re.I)
COUNT = re.compile(r'\b(?:registered|diagnosed|incident|prevalent|eligible|treated)\s+(?:cases|patients)\s*(?:numbered|count\s*(?:was|:|=))\s*(\d{1,3}(?:[ ,]\d{3})+|\d{1,9})\b(?![.,]\d|\s*(?:%|/|per\b|of\b|out of\b|years?\b|months?\b))', re.I)
RU_COUNT = re.compile(r'\b(?:число|количество)\s+(?:зарегистрированных|диагностированных|больных|пациентов|случаев)\s*(?:составило|составил|равно|:|=)\s*(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,9})\b(?![.,]\d|\s*(?:%|/|на\s+\d+|в\s+год|за\s+год))', re.I)
INTERNAL = re.compile(r'\b(?:M|ct)-[a-f0-9]{16,}\b', re.I)


def terms(condition, aliases=()):
    if isinstance(aliases, (str, bytes)) or len(aliases) > 4:
        raise ValueError('up to four explicit aliases required')
    out = []
    for s in (condition, *aliases):
        if not isinstance(s, str) or INTERNAL.search(s) or not re.fullmatch(r"[\w\s.,()'\-/–—]{1,160}", s):
            raise ValueError('invalid disease search term')
        s = ' '.join(s.split())
        if not s or not any(c.isalnum() for c in s):
            raise ValueError('empty disease search term')
        if s.casefold() not in {x.casefold() for x in out}:
            out.append(s)
    return out


def clause(items):
    return '(' + ' OR '.join('TITLE_ABS:"' + x + '"' for x in items) + ')'


def queries(condition, aliases=()):
    names = terms(condition, aliases)
    return {kind: clause(names) + ' AND ' + clause(GEO) + ' AND ' + clause(words)
            for kind, words in GROUPS.items()}


def text(node):
    return ' '.join(''.join(node.itertext()).split())


def fragments(root):
    # Abstract and explicitly labelled Results sections only; never references.
    for i, node in enumerate(root.findall('./front/article-meta/abstract//p'), 1):
        yield 'abstract', i, text(node)
    for i, sec in enumerate(root.findall('./body//sec'), 1):
        head = text(sec.find('title')) if sec.find('title') is not None else ''
        if sec.get('sec-type', '').lower() != 'results' and head.casefold() != 'results':
            continue
        for j, node in enumerate(sec.findall('./p'), 1):
            yield 'results_section_' + str(i), j, text(node)


def extract(root, source, names):
    rows = []
    for section, paragraph, body in fragments(root):
        if not body or len(body) > 20000:
            continue
        # Require disease mention in the same paragraph. No inference from title alone.
        if not any(re.search(r'(?<!\w)' + re.escape(n) + r'(?!\w)', body, re.I) for n in names):
            continue
        anchor = sha256(body.encode()).hexdigest()
        for pattern in (PERCENT, RATE, PAIR, COUNT, RU_COUNT):
            for m in pattern.finditer(body):
                if pattern is PAIR:
                    n, d = map(int, m.groups())
                    if not 0 <= n <= d or not d:
                        continue
                    fields = dict(metric_hint='sample_ratio', raw_value=None, unit_hint=None, numerator_candidate=n, denominator_candidate=d)
                elif pattern in (COUNT, RU_COUNT):
                    fields = dict(metric_hint='reported_count', raw_value=m[1], unit_hint='persons_or_cases_unverified', numerator_candidate=None, denominator_candidate=None)
                else:
                    v = m[2].replace(',', '.')
                    if pattern is PERCENT:
                        if float(v) > 100:
                            continue
                        unit = 'percent'
                    else:
                        scale = re.sub(r'[ ,]', '', m[3])
                        unit = 'per_' + scale + ('_person_years' if 'year' in m[4].lower() else '_persons')
                    fields = dict(metric_hint=m[1].casefold(), raw_value=v, unit_hint=unit, numerator_candidate=None, denominator_candidate=None)
                rows.append(dict(**fields, source=source, locator=dict(section=section, paragraph=paragraph,
                                 paragraph_sha256=anchor, span=[m.start(), m.end()]),
                                 status='needs_manual_review', territory=None, observation_period=None,
                                 cohort=None, national_extrapolation_allowed=False,
                                 usable_as_eligible_population=False, usable_in_financial_model=False))
                if len(rows) >= 30:
                    return rows
    return rows


def discover(client, condition, *, aliases=(), article_loader=None, page_size=20, full_text_limit=3):
    """Metadata via existing cache; loader must verify identity and reuse rights."""
    if not 1 <= page_size <= 30 or not 0 <= full_text_limit <= 5:
        raise ValueError('search bounds')
    names = terms(condition, aliases)
    out = dict(schema='pharmaradar.cohort_discovery.v1', condition=condition, search_terms=names,
               coverage='bounded_first_pages', searches=[], documents=[], candidates=[],
               status='needs_manual_review', usable_in_financial_model=False)
    docs = {}
    for kind, query in queries(condition, aliases).items():
        receipt = dict(kind=kind, query=query, status='source_unavailable', hit_count=None, scanned=0)
        out['searches'].append(receipt)
        try:
            snap = client.get(API + '?' + urlencode(dict(query=query, format='json', resultType='lite', pageSize=page_size)))
            payload = snap.payload
            hits = payload['hitCount']
            records = payload['resultList']['result']
            if type(hits) is not int or hits < 0 or not isinstance(records, list) or len(records) > page_size or hits < len(records) or (hits and not records):
                raise ValueError('invalid search response')
            receipt.update(status='found' if records else 'not_found_in_checked_search', hit_count=hits,
                           scanned=len(records), truncated=hits>len(records), source=snap.reference())
            for a in records:
                if not isinstance(a, dict) or not re.fullmatch(r'\d+', str(a.get('pmid', ''))):
                    continue
                pmid = str(a['pmid'])
                if pmid not in docs:
                    docs[pmid] = dict(pmid=pmid, pmcid=a.get('pmcid'), title=a.get('title'), authors=a.get('authorString'),
                                      publication_year=a.get('pubYear'), doi=a.get('doi'), url='https://pubmed.ncbi.nlm.nih.gov/'+pmid+'/',
                                      open_access=a.get('isOpenAccess') == 'Y', query_kinds=[], search_sources=[],
                                      status='needs_manual_review', full_text_status='not_checked')
                doc = docs[pmid]
                doc['query_kinds'].append(kind)
                doc['search_sources'].append(snap.reference())
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError) as exc:
            receipt.update(status='source_unavailable', reason=type(exc).__name__,
                           source_outcome=source_failure_kind(exc), error=str(exc)[:180])
    out['documents'] = list(docs.values())
    attempts = 0
    for doc in out['documents']:
        if not article_loader or not doc['open_access'] or not re.fullmatch(r'PMC\d+', str(doc['pmcid'])) or attempts >= full_text_limit:
            continue
        attempts += 1
        try:
            root, license_url, ref = article_loader(doc['pmid'], doc['pmcid'])
            source = dict(url=doc['url'], pmid=doc['pmid'], pmcid=doc['pmcid'], publication_year=doc['publication_year'],
                          license_url=license_url, receipt=ref)
            candidates = extract(root, source, names)
            doc.update(full_text_status='checked_permitted_article', license_url=license_url,
                       full_text_source=ref, candidate_count=len(candidates))
            out['candidates'].extend(candidates)
        except (OSError, ValueError, TypeError, KeyError, ET.ParseError, RuntimeError) as exc:
            doc.update(full_text_status='unavailable_or_rights_unconfirmed', reason=type(exc).__name__)
    states = {r['status'] for r in out['searches']}
    if states == {'source_unavailable'}:
        out['status'] = 'source_unavailable'
    elif states == {'not_found_in_checked_search'}:
        out['status'] = 'not_found_in_checked_search'
    out['full_text_attempts'] = attempts
    out['coverage_summary'] = dict(
        metadata_documents=len(out['documents']),
        permitted_full_texts=sum(d['full_text_status']=='checked_permitted_article' for d in out['documents']),
        rights_or_access_blocked=sum(d['full_text_status']=='unavailable_or_rights_unconfirmed' for d in out['documents']),
        full_text_not_checked=sum(d['full_text_status']=='not_checked' for d in out['documents']),
        numeric_candidates=len(out['candidates']), full_text_enabled=article_loader is not None,
        truncated_queries=sum(bool(s.get('truncated')) for s in out['searches']),
        unavailable_queries=sum(s['status']=='source_unavailable' for s in out['searches']))
    out['gap_reason'] = 'Verify geography, cohort, observation period, denominator and endpoint; no national or drug-specific estimate inferred.'
    return out

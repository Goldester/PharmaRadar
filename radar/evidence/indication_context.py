"""Extract literal indication qualifiers without changing the registered condition."""

import re


TITLE_FIELDS = ('briefTitle', 'officialTitle')
ELIGIBILITY_FIELD = 'protocolSection.eligibilityModule.eligibilityCriteria'
VOLUNTEERS_FIELD = 'protocolSection.eligibilityModule.healthyVolunteers'
INCLUSION = re.compile(r'(?im)^\s*(?:key |main )?inclusion criteria\s*:\s*')
EXCLUSION = re.compile(r'(?im)^\s*(?:key |main )?exclusion criteria(?:[ \t]*:|[ \t]*$)')
POSITIVE_CRITERION = re.compile(r'\b(?:diagnos\w*|confirmed|documented|required|must have|'
                                r'(?:participants?|patients?|subjects?|individuals?) with)\b', re.I)
UNSAFE_CRITERION = re.compile(r'\b(?:exclud\w*|not (?:eligible|required|allowed)|prior history|history of|absence of|'
                             r'no evidence of|regardless of|irrespective of)\b', re.I)
NEGATED_PREFIX = re.compile(r'\b(?:with or without|without|without evidence of|regardless of|irrespective of|not|no)\s+$', re.I)

STAGE_UNIT = r'(?:IV|III|II|I|[1-4])(?:[ABC][1-3]?)?'
GENE = r'(?:EGFR|KRAS|NRAS|BRAF|TP53|BRCA(?:1/2|[12])?|ALK|ROS1|RET|NTRK[1-3]?|IDH[12]?)'
PATTERNS = {
    'stage': rf'\bstages?\s+{STAGE_UNIT}(?:\s*(?:[-–—/]|to|or)\s*{STAGE_UNIT})?(?![\w-])',
    'extent': r'\b(?:non[- ]metastatic|locally advanced|metastatic|localized|early[- ]stage|advanced|unresectable|resectable)\b',
    'course': r'\b(?:relapsed/refractory|recurrent|relapsed|treatment[- ]refractory|refractory)\b',
    'hormone_sensitivity': r'\b(?:castration|hormone|androgen)[- ](?:sensitive|resistant|refractory)\b',
    'hormone_receptor': r'\b(?:(?:hormone receptor|HR|ER|PR)[- ](?:positive|negative)|(?:HR|ER|PR)[+-](?!\w))',
    'line': r'\b(?:first|second|third|fourth|later|[1-4](?:st|nd|rd|th))[- ]line\b',
    'setting': r'\b(?:neoadjuvant|adjuvant|perioperative|maintenance therapy)\b',
    'biomarker': (rf'\b(?:(?:HER2|PD[- ]?L1)[- ](?:positive|negative|low|ultralow|expressing)\b'
                  rf'|(?:HER2|PD[- ]?L1)[+-](?!\w)'
                  rf'|{GENE}[- ](?:mutated|mutation[- ]positive|mutant|mutation|rearranged|fusion[- ]positive|'
                  rf'wild[- ]type|altered)\b|{GENE}\s+(?:p\.)?[A-Z]\d{{1,4}}[A-Z]\b)'),
    'healthy_population': r'\b(?:healthy|normal)(?:[- ](?:adults?|females?|males?|young|older)){0,2}[- ]'
                          r'(?:volunteers?|participants?|subjects?|controls?|adults?)\b',
    'broad_solid_tumors': r'\bsolid (?:tumou?rs?|malignanc(?:y|ies))\b',
    'tumor_agnostic': r'\b(?:tumou?r|histology)[- ]agnostic\b',
}
COMPILED = {kind: re.compile(pattern, re.I) for kind, pattern in PATTERNS.items()}
ELIGIBILITY_KINDS = {'stage', 'extent', 'course', 'hormone_sensitivity', 'hormone_receptor', 'biomarker'}
NORMAL_STAGE = re.compile(r'\b(IV|III|II|I)([ABC][1-3]?)?\b', re.I)
ROMAN = {'i': '1', 'ii': '2', 'iii': '3', 'iv': '4'}


def normalize(kind, value):
    value = re.sub(r'[‐‑–—]', '-', ' '.join(value.casefold().split()))
    if kind == 'stage':
        value = NORMAL_STAGE.sub(lambda m: ROMAN[m[1]] + (m[2] or ''), value)
    return value


def inclusion_lines(criteria):
    start = INCLUSION.search(criteria)
    if not start:
        return []
    remaining = criteria[start.end():]
    end = EXCLUSION.search(remaining)
    block = remaining[:end.start()] if end else remaining
    return [line for line in block.splitlines() if POSITIVE_CRITERION.search(line) and not UNSAFE_CRITERION.search(line)]


def add_matches(profiles, source, text, kinds, use):
    for kind in kinds:
        for match in COMPILED[kind].finditer(text):
            if NEGATED_PREFIX.search(text[max(0, match.start() - 40):match.start()]):
                continue
            quote = match.group()
            value = normalize(kind, quote)
            group = profiles.setdefault((kind, value), dict(kind=kind, value=value, evidence=[]))
            ref = dict(field=source, quote=quote, use=use)
            if ref not in group['evidence']:
                group['evidence'].append(ref)


def extract_indication_context(protocol):
    """Return source-supported attributes with verbatim quotes and source semantics."""
    profiles = {}
    identification = protocol.get('identificationModule') or {}
    for field in TITLE_FIELDS:
        text = identification.get(field) or ''
        add_matches(profiles, f'protocolSection.identificationModule.{field}', text, COMPILED, 'title')

    eligibility = protocol.get('eligibilityModule') or {}
    if eligibility.get('healthyVolunteers') is True:
        ref = dict(field=VOLUNTEERS_FIELD, quote=True, use='registry_flag')
        profiles['accepts_healthy_volunteers', 'true'] = dict(kind='accepts_healthy_volunteers', value='true', evidence=[ref])
    for line in inclusion_lines(eligibility.get('eligibilityCriteria') or ''):
        add_matches(profiles, ELIGIBILITY_FIELD, line, sorted(ELIGIBILITY_KINDS), 'inclusion_text')
    return sorted(profiles.values(), key=lambda item: (item['kind'], item['value']))

"""Small evidence-backed alias dictionary used in both the pilot and historical linkage."""

import re
import unicodedata


# Both regulatory reviews predate the first historical cohort (September 2021).
INGREDIENTS = {
    'selumetinib': (
        ('selumetinib', 'selumetinib sulfate', 'selumetinib hydrogen sulfate', 'AZD6244', 'ARRY-142886'),
        'https://www.accessdata.fda.gov/drugsatfda_docs/nda/2020/213756Orig1s000AdminCorres.pdf'),
    'nivolumab': (
        ('nivolumab', 'Opdivo', 'BMS-936558', 'MDX-1106', 'ONO-4538'),
        'https://www.accessdata.fda.gov/drugsatfda_docs/nda/2015/125527Orig1s000MedR.pdf'),
}

# The links establish names as of these dates. The historical pilot retains
# its original dictionary so that its previously published cohort can be reproduced.
REGISTRY_INGREDIENTS = {
    'selumetinib': (*INGREDIENTS['selumetinib'], '2020-12-31'),
    'nivolumab': (*INGREDIENTS['nivolumab'], '2015-12-31'),
    'enzomenib': (
        ('enzomenib', 'DSP-5336'),
        'https://clinicaltrials.gov/study/NCT07914855', '2026-11-04'),
}


def name_key(name):
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())


def alias_key(name):
    return re.sub(r'[\s\-‐‑–]+', '', name_key(name))


ALIASES = {alias_key(alias): ingredient for ingredient, (aliases, _) in INGREDIENTS.items() for alias in aliases}
REGISTRY_ALIASES = {alias_key(alias): name for name, (aliases, _, _) in REGISTRY_INGREDIENTS.items() for alias in aliases}
TRAILING_STRENGTH = re.compile(r'\s+\d+(?:[.,]\d+)?\s*(?:mg|mcg|μg|g)(?:\s*/\s*m[lL])?'
                              r'(?:\s+(?:(?:oral|film-coated)\s+)?(?:tablets?|capsules?|solution))?\s*$', re.I)
LEADING_UNIT_COUNT = re.compile(r'^\d+\s+(?:tablets?|capsules?)\s+of\s+', re.I)
MASS_DOSE = r'\d+(?:[.,]\d+)?\s*(?:mg|mcg|μg|g)'
DOSE_ALTERNATIVES = rf'(?:doses?\s+)?{MASS_DOSE}\s+or\s+{MASS_DOSE}'
TRAILING_DOSE_ALTERNATIVES = re.compile(rf'\s+(?:\({DOSE_ALTERNATIVES}\)|{DOSE_ALTERNATIVES})\s*$', re.I)
DEVELOPMENT_CODE = re.compile(r'[a-z]{2,8}[- ]?\d{3,10}(?:-[a-z0-9]+)?', re.I)
FORMATTED_CODE = re.compile(r'([a-z]{2,8})[- ‐‑–]+(\d{3,10})(-[a-z0-9]+)?', re.I)


def curated_ingredient(name):
    parts = [part.strip() for part in re.split(r'\s*[()]\s*', name) if part.strip()]
    matches = {ALIASES.get(alias_key(part)) for part in parts}
    return matches.pop() if len(matches) == 1 else None


def ingredient_display_name(name):
    unitless = LEADING_UNIT_COUNT.sub('', unicodedata.normalize('NFKC', name.strip()))
    dose_choices = TRAILING_DOSE_ALTERNATIVES.sub('', unitless)
    display = TRAILING_STRENGTH.sub('', dose_choices)
    if re.search(r'\b(?:or|and)\s*$', display, re.I):
        return dose_choices
    return display


def resolve_ingredient(name, aliases=(), as_of=None, sponsor=None):
    """Return an auditable registry identity. Keep unverified aliases as raw evidence."""
    display = ingredient_display_name(name)
    base = name_key(display)
    parts = [part.strip() for part in re.split(r'\s*[()]\s*', base) if part.strip()]
    matches = {REGISTRY_ALIASES.get(alias_key(part)) for part in parts}
    known = next(iter(matches)) if len(matches) == 1 else None
    if known is not None:
        _, source, source_date = REGISTRY_INGREDIENTS[known]
        if as_of is None or source_date <= as_of:
            conflicts = {REGISTRY_ALIASES.get(alias_key(alias)) for alias in aliases} - {None, known}
            if conflicts:
                return dict(key=None, name=name.strip(), basis='conflicting_registry_aliases',
                            source_url=source, source_date=source_date)
            return dict(key=known, name=known, basis='verified_alias', source_url=source, source_date=source_date)
    code = FORMATTED_CODE.fullmatch(base)
    if code:
        base = f'{code[1]}-{code[2]}{code[3] or ""}'
    if DEVELOPMENT_CODE.fullmatch(base) and sponsor:
        base = f'{base}@{name_key(sponsor)}'
    return dict(key=base or None, name=display or None,
                basis='exact_registry_spelling' if base else 'unknown', source_url=None, source_date=None)


def investigational_groups(items):
    groups = {}
    for item in items:
        if item['role'] != 'investigational':
            continue
        name, arm = item['name'], item['arm']
        ingredient = curated_ingredient(name)
        key = (arm, ingredient or name_key(name))
        group = groups.setdefault(key, dict(arm=arm, name=ingredient or name, spellings=[],
                                            identity_source=INGREDIENTS[ingredient][1] if ingredient else None))
        supported_aliases = [s for s in item.get('aliases', []) if ingredient and curated_ingredient(s) == ingredient]
        for spelling in [name, *supported_aliases]:
            if spelling not in group['spellings']:
                group['spellings'].append(spelling)
    return list(groups.values())

"""Normalize registry intervention labels while preserving substance-defining text."""

import html
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from radar.catalog.build_molecule_crosswalk import TYPE_PREFIX
from radar.catalog.ingredient_names import LEADING_UNIT_COUNT
from radar.catalog.unii_cards import CONTROL
from radar.catalog.unii_dictionary import code_key


TRANSLATE = str.maketrans({
    **dict.fromkeys("‐‑‒–—−", "-"), **dict.fromkeys("‘’ʼ", "'"),
    **dict.fromkeys("\u200b\ufeff\u00ad", None), "®": "", "™": "", "℠": "",
})
GREEK = dict(zip("αβγδεκλμω", ("alpha", "beta", "gamma", "delta", "epsilon", "kappa", "lambda", "mu", "omega")))
GREEK_CHAR = re.compile("[αβγδεκλμω]")
NUMBER = r"\d+(?:[.,]\d+)?"
UNIT = r"(?:mcg|[μu]g|mg|ng|kg|g|ml|iu|i\.u\.|units?|mmol|meq|%)"
DOSE = rf"{NUMBER}(?:\s*[-–]\s*{NUMBER})?\s*{UNIT}(?:\s*/\s*(?:{NUMBER}\s*)?(?:ml|dl|l|kg|m2|day|h|hr))?"
SCHEDULE = r"(?:q\d+[hdw]|q\.?[di]\.?(?:d\.?)?|b\.?i\.?[dw]\.?|t\.?i\.?d\.?|weekly|daily|(?:once|twice|three times) (?:a |per )?(?:day|week|daily|weekly))"
ROUTE = r"(?:oral(?:ly)?|intravenous(?:ly)?|subcutaneous(?:ly)?|intramuscular(?:ly)?|epidural|intrathecal|intranasal|topical(?:ly)?|inhaled|i\.v\.|i\.m\.|s\.c\.|iv|po|sc|im)"
FORM = r"(?:(?:film[- ]coated|oral)\s+)?(?:tablets?|capsules?|injections?|oral solutions?|solution for injection|solution for infusion)"
QUALIFIER = rf"(?:{DOSE}|{SCHEDULE}|{ROUTE}|{FORM})"
DOSE_LIST = rf"{DOSE}(?:\s*(?:,|/|or|and|to)\s*{DOSE})+"
TAIL = re.compile(rf"(?:\s+|,\s*|\s*\(\s*)(?:{DOSE_LIST}|{QUALIFIER})\s*\)?[.,]?\s*$", re.I)
HEAD = re.compile(rf"^(?:(?:{ROUTE})\s+(?:administration of\s+)?|{DOSE}\s+(?:of\s+)?)", re.I)
PREFIX = re.compile(r"^(?:(?:experimental|active comparator|comparator|intervention|treatment)\s*(?:arm|group)?\s*[:：]|(?:arm|group|cohort)\s+[a-z0-9]+\s*[:：]|\d{1,2}\s*[:：](?!\d))\s*", re.I)
WRAPPERS = re.compile(r"</?(?:sub|sup|b|i|strong|em)>", re.I)
PARENS = re.compile(r"^([^()]+?)\s*\(([^()]+)\)$")
SEP = re.compile(r"\s*(?:\bin combination with\b|\bcombined with\b|\bco-administered with\b|\bplus\b|\band\b|\bwith\b|\bversus\b|\bvs\.?\s+|\bor\b|(?<=\s)&(?=\s)|(?<=\w)\s*\+\s*(?=[^\W\d_])|/|;)\s*", re.I)
TARGET = re.compile(r"(?:anti[- ]?)?(?:cd\d+[a-z]?|il[- ]?\d+[a-z]?|pd[- ]?l?[- ]?\d|her[- ]?\d|ctla[- ]?4|egfr|vegfr?\d?|bcma|fgfr\d?|claudin[- ]?[\d.]+|trop[- ]?2)\b", re.I)
CHEM_PAIR = re.compile(r"^(?:r|s|d|l|e|z|cis|trans|alpha|beta|i|ii|iii|iv|mg|ml|kg|day|hr|h|m2|w|o|n|a)$")
MODIFIER = re.compile(r"\b(?:hydrochloride|hydrobromide|hcl|hbr|sulfate|sulphate|phosphate|acetate|citrate|mesylate|besylate|sodium|potassium|calcium|maleate|tartrate|fumarate|succinate|tosylate|hydrate|monohydrate|liposomal|pegylated|conjugate|liposome|nanoparticle|modified[- ]release|extended[- ]release|delayed[- ]release|controlled[- ]release|sustained[- ]release|xr|er|sr)\b")
GENERIC = re.compile(r"^(?:(?:active|usual|standard|conventional|best|supportive|routine|study|investigational|background|control|experimental|no|additional|medical|normal|systemic|other|high dose|low dose)\s+)*(?:of care|care|therap(?:y|ies)|treatments?|agents?|medications?|medicines?|drugs?|procedures?|study product|products?|interventions?|arms?|groups?|controls?|dose|chemotherapy|radiotherapy|immunotherapy|cells?|vaccines?|inhibitors?|antibodies|antibiotics?|surgery|exercise|diet|anesthesia|anaesthesia|observation|education|counseling|none|vehicle|sham|saline placebo)$", re.I)
NO_NAME = {"", "na", "n/a", "n.a.", "not applicable", "not available", "not specified", "unknown", "soc", "bsc", "drug a", "drug b", "given po", "observation only", "physician's choice", "investigator's choice", "no intervention", "standard of care"}
NO_NAME.update({"none", "usual care", "no treatment", "placebo group", "control group", "experimental group",
                "baseline", "not provided", "nil", "not applicable.", "others", "other", "nothing", "test",
                "normal treatment", "routine treatment", "double dummy", "neither", "n.a", "no", "yes",
                "once daily", "low dose", "high dose", "dose escalation", "dose expansion", "po", "iv", "sc",
                "given iv", "saline placebo", "drug", "medical device", "active comparator", "healthy volunteers"})
CLASS = re.compile(r"^(?:[a-z0-9 -]+ (?:inhibitors?|antagonists?|blockers?|agonists?)|(?:targeted|antiviral|antibiotic|hormonal|hormone|cell|immune|physical) therap(?:y|ies)|chemotherapy(?: regimen)?|(?:mesenchymal stem|stem|car t|car-t) cells?|monoclonal antibod(?:y|ies)|corticosteroids?|anticoagulants?|antihypertensives?|antidepressants?|aminoglycosides|anthracyclines|steroids|statins|vaccination)$")
NARRATIVE = re.compile(r"[\r\n<>]|https?://|\b(?:participants?|patients?|randomi[sz]ed|subjects?|receiv(?:e|es|ed|ing)|administer(?:ed|ing)|will (?:be|take|use)|weeks? (?:before|after)|study (?:aims?|visits?)|taking|followed by assessment|instructions?)\b", re.I)
NONDRUG = re.compile(r"\b(?:exercise|counsel[l]?ing|radiotherap\w*|radiation|surgery|surgical|biopsy|rehabilitation|questionnaires?|physiotherapy|physical therapy|behavioral|education|ultrasound|randomization|assessment|catheterization|imaging|angiography)\b|安慰[剂劑]|手[术術]|運動|运动|针灸|鍼灸", re.I)
REGIMEN = re.compile(r"\b(?:m?folfox(?:iri|\d*)?|folfiri(?:nox)?|xelox|capeox|r[- ]?chop|chop|abvd|beacopp|gemox|[a-z0-9-]+ regimen)\b", re.I)
CODE = re.compile(r"[a-z]{1,8}(?:[- ]?[a-z]{1,3})?[- ]?\d{2,9}[a-z]?(?:[- ]?[a-z0-9]{1,5})?")
NONCODE = re.compile(r"(?:vitamin|omega|interleukin|cd|pd|her|il|covid|sars|coenzyme|folfox|hiv|hpv)[ -]?\d", re.I)
DRUG_STEM = re.compile(r"(?:mab|nib|parib|ciclib|caine|platin|mycin|cillin|glutide|statin|pril|sartan|vir|cycline|prazole|zumab|cept|cel|xaban)\b|注射[液劑剤剂]|胶囊|膠囊|カプセル|ワクチン|[錠片丸]$", re.I)
EAST_ASIAN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
MEDICINAL_FORM = re.compile(r"注射[液劑剤剂]|胶囊|膠囊|カプセル|ワクチン|颗粒|顆粒|疫苗|抗体药物|錠剤|[錠片丸]$")


def unsupported_reported(key):
    return bool(EAST_ASIAN.search(key) and not MEDICINAL_FORM.search(key) and not CODE.fullmatch(key))


def nonspecific_name(key):
    """A treatment class, procedure or vehicle is not an individually named drug."""
    k=re.sub(r"\s*\([a-z0-9 -]{1,12}\)\s*$","",key).strip(" .")
    k=re.sub(r"^(?:a|an|the|adjuvant|conventional|standard|usual)\s+","",k)
    if re.fullmatch(r"(?:matching |matched |inert )?(?:sugar pills?|dummy (?:tablets?|capsules?)|"
                    r"vehicle(?: only|[- ]controlled| cream| gel| solution| ointment)?|cream vehicle)",k):
        return "control"
    if re.fullmatch(r"(?:(?:general|local|regional|spinal|inhalation) an(?:ae|e)sthe(?:sia|tic)(?: procedure)?|"
                    r"(?:fecal|faecal) microbiota (?:transplantation|transplant)|transplantation of fecal microbiota|"
                    r"(?:androgen[- ]deprivation|androgen suppression|hormone replacement|hormonal|antiretroviral) therapy|"
                    r"(?:anti[- ]?)?(?:pd[- ]?l?[- ]?[12]|ctla[- ]?4|cd\d+|vegf[r]?|egfr)(?: monoclonal)? (?:antibod(?:y|ies)|inhibitors?)|"
                    r"(?:live |oral )?(?:prebiotics?|probiotics?)|(?:g[- ]?csf|adt|bsc|soc|fmt)|"
                    r"convalescent plasma|platelet[- ]rich plasma|(?:natural killer|dendritic|mesenchymal stromal|stem) cells?|"
                    r"(?:standard |usual |best )?(?:supportive care|medical therapy)|(?:targeted|immune checkpoint|endocrine) therapy)",k):
        return "unspecified_class"
    return ""


@lru_cache(60000)
def surface(raw):
    # Remove trademark signs before NFKC turns ™ into the letters TM.
    value = html.unescape(raw) if "&" in raw else raw
    value = unicodedata.normalize("NFKC", WRAPPERS.sub("", value).translate(TRANSLATE)).casefold()
    # Protect microgram units before expanding Greek letters. Keep charge, stereochemistry and isotopes.
    value = re.sub(r"(?<=\d)\s*μg\b|\bμg\b", " ug", value)
    value = GREEK_CHAR.sub(lambda m: (" " if m.start() and value[m.start()-1].isalnum() else "")
                           + GREEK[m[0]] + (" " if m.end()<len(value) and value[m.end()].isalpha() else ""), value)
    return " ".join(value.split()).strip()


def label(raw):
    value = surface(raw)
    for _ in range(3):
        value = TYPE_PREFIX.sub("", PREFIX.sub("", value)).strip()
    return value


@lru_cache(80000)
def normalize(raw):
    value = LEADING_UNIT_COUNT.sub("", label(raw))
    original = value
    while value:
        nxt = TAIL.sub("", value).strip()
        if nxt == value or not nxt or re.search(r"\b(?:of|or|and|plus|with)$|[+/]$", nxt):
            break
        value = nxt
    for _ in range(2):
        value = HEAD.sub("", value).strip() or value
    if value != original and not any(c.isalpha() for c in value):
        value = original
    return (code_key(value) if not NONCODE.match(value) else None) or value


def scoped(key):
    return (bool(CODE.fullmatch(key)) and not NONCODE.match(key)) or len("".join(c for c in key if c.isalnum())) <= 3


def generic(key):
    return (key in NO_NAME or GENERIC.fullmatch(key) or re.fullmatch(rf"(?:{DOSE}|{SCHEDULE}|{FORM})",key,re.I)
            or re.fullmatch(r"(?:arm|cohort|dose|level|group)\s*[- ]?[a-z0-9]+", key) or not any(c.isalpha() for c in key))


def description(text):
    return len(text) > 175 or len(text.split()) > 19 or bool(NARRATIVE.search(text))


def segments(value):
    """Split only outside parentheses. Do not turn units, receptor targets or cell markers into drugs."""
    depth, start, parts = 0, 0, []
    prev = 0
    for match in SEP.finditer(value):
        for c in value[prev:match.start()]:
            depth = max(0, depth + (c == "(") - (c == ")"))
        prev = match.end()
        if depth:
            continue
        sep = match[0].strip()
        left, right = value[start:match.start()].strip(), value[match.end():].strip()
        if not left or not right:
            continue
        if sep in {"/", "+"} and (re.search(r"\d\s*(?:mg|ug|mcg|g|iu|ml)$", left)
                or (sep == "/" and (CHEM_PAIR.fullmatch(left) or CHEM_PAIR.fullmatch(right.split()[0])
                                     or re.match(r"\d",right)))
                or TARGET.search(left) and TARGET.search(right)
                or sep == "+" and (TARGET.fullmatch(left) or re.match(r"(?:t|b|nk)\s*cells?\b", right))):
            continue
        parts.append((left, sep))
        start = match.end()
    if parts:
        parts.append((value[start:].strip(), ""))
    return parts


@dataclass(frozen=True)
class Part:
    key: str
    ref: str = ""
    basis: str = "registry"
    kind: str = "single"


def identify(value, lookup):
    # Literal identity has priority over presentation stripping. Separate namespaces on conflict.
    for key in dict.fromkeys((label(value), normalize(value))):
        ref, basis = lookup(key)
        if basis:
            return Part(key, ref, basis)
    key = normalize(value)
    par = PARENS.fullmatch(key)
    if par:
        left, right = map(str.strip, par.groups())
        a, b = lookup(left), lookup(right)
        if a[1]=="dictionary_short" and b[0]:
            a=lookup(left,allow_short=True)
        if b[1]=="dictionary_short" and a[0]:
            b=lookup(right,allow_short=True)
        if a[0] and a[0] == b[0]:
            return Part(left, a[0], "corroborated_parenthesis")
        if a[0] and b[0]:
            return Part(key, basis="dictionary_conflict")
        # An embedded acronym can confirm a spelling even if it is unsafe in isolation.
        if a[0] and not b[1] and re.fullmatch(r"[a-z][a-z0-9]{1,4}", right) and not MODIFIER.search(right):
            it = iter(left)
            if right[0] == left[:1] and all(c in it for c in right) and len(left) > len(right) + 2:
                return Part(left, a[0], "full_name_with_abbreviation")
    return Part(key)


def parse(raw, lookup, typed):
    value = label(raw)
    screen=nonspecific_name(value)
    if screen:
        return screen,[]
    if generic(value) or not value:
        return "generic", []
    whole = identify(value, lookup)
    prepared = re.sub(r"\s*\(\s*(?:\+|plus\b)\s*([^()]+)\)\s*$", r" + \1", normalize(value))
    split = segments(prepared) if not description(raw) else []
    inside=PARENS.fullmatch(prepared)
    if not split and inside and not description(raw):
        nested=segments(inside[2])
        if len(nested)>=2 and all(identify(w,lookup).ref for w,_ in nested):
            split=nested
    if not description(raw) and "," in prepared:
        expanded=[]
        for piece,separator in split or [(prepared,"")]:
            pieces=re.split(r",\s+(?=[^\W\d_])",piece)
            if len(pieces)>1 and all(identify(w,lookup).ref for w in pieces):
                expanded.extend((w,",") for w in pieces[:-1])
                expanded.append((pieces[-1],separator))
            else:
                expanded.append((piece,separator))
        if len(expanded)>1:
            split=expanded
    if split:
        components = []
        incomplete = False
        alternative = any(s in {"or", "vs", "vs.", "versus"} for _, s in split)
        for word, _ in split:
            part = identify(word, lookup)
            if CONTROL.search(word) or generic(part.key) or nonspecific_name(part.key) or (NONDRUG.search(word) or CLASS.fullmatch(part.key)) and not part.ref:
                continue
            if not part.ref and (description(word) or not plausible(part.key, typed)):
                incomplete=True
                continue
            if part not in components:
                components.append(part)
        if components:
            return ("partial_combination" if incomplete else "alternatives" if alternative else "combination"), components
        if incomplete:
            return "complex_regimen", [Part(normalize(value),kind="regimen")] if typed else []
    if CONTROL.search(value):
        return "control", []
    if CLASS.fullmatch(whole.key):
        return "unspecified_class", []
    if whole.ref and not (len(value) > 175):
        return ("named_regimen", [Part(whole.key, whole.ref, whole.basis, "regimen")]) if REGIMEN.search(value) else ("single", [whole])
    if description(raw):
        return "description", []
    if NONDRUG.search(value) or generic(whole.key):
        return "generic_or_procedure", []
    if REGIMEN.search(value):
        return "named_regimen", [Part(whole.key, kind="regimen")]
    if plausible(whole.key, typed):
        return ("single" if typed else "reported_name"), [whole]
    return "unclassified_text", []


def plausible(key, typed):
    if generic(key) or description(key) or len(key) > 145 or len(key.split()) > 13 or not typed and unsupported_reported(key):
        return False
    return bool(typed or scoped(key) and len(key) > 3 or DRUG_STEM.search(key)
                or re.fullmatch(r"[^\W\d_][^\W_'-]{3,35}",key) and not NONDRUG.search(key))

"""Conservative ICD attribution of individual RU guideline directives.

An explicit cohort code can establish document-local scope, not clinical
eligibility. Heading-only and ambiguous mentions remain document evidence.
Optional exact reference labels; no inferred subtypes or prescription mappings.
"""
from hashlib import sha256
import re
import unicodedata

CODE = r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?"
CODES = re.compile(r"(?<![\w.])(" + CODE + r")(?!\w|\.[A-Z0-9])")
VERB = re.compile(r"\b(?:не\s+)?(?:рекоменду(?:ется|ются|ем)|рекомендован(?:о|а|ы)?)\b", re.I)
PATIENT = r"(?:(?:всем|у|для)\s+)?(?:пациентам|пациентов|пациентами|больным|больных|взрослым|детям|подросткам)\s+с\s+"
MARKER = r"(?:код(?:ом)?\s+)?МКБ\s*[-‑–]?\s*10\s*[:=]?\s*"
# Require a direct code, a labelled code, or a short diagnosis phrase followed
# by a labelled code. The name is NOT interpreted as an ICD synonym.
COHORT = re.compile(r"^"+PATIENT+r"(?:диагнозом\s+)?(?:"+MARKER+r"(?P<label>"+CODE+r")|(?P<direct>"+CODE+r")|(?P<name>[А-Яа-яЁё][А-Яа-яЁё\s-]{0,95})\s*\(\s*"+MARKER+r"(?P<parenthetical>"+CODE+r")\s*\))", re.I)
ACTION = re.compile(r"^\s*(?:назнач\w+|примен\w+|использ\w+|провод\w+|проведен\w+|добав\w+|начат\w+|начин\w+|выполн\w+|предлаг\w+)\b", re.I)
AMBIGUOUS = re.compile(r"\b(?:без|не|или|либо|кроме|исключ\w+|отсутств\w+|профилактик\w+|подозрен\w+|риск\w+|анамнез\w+|возможн\w+|дифференциал\w+|сопутствующ\w+|вместо|после|до|при|против|и)\b", re.I)


def norm(s):
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).replace("\xad", "").split())


def codes(s):
    return sorted(set(CODES.findall(norm(s).upper())))


def explicit_cohort(statement, *, include_label=False):
    s = norm(statement).strip(" •●▪·*–—-\uf0b7")
    verbs = list(VERB.finditer(s))
    if len(verbs) != 1:
        return None
    v = verbs[0]
    before, after = s[:v.start()].strip(), s[v.end():].strip()
    before = re.sub(r"\s+мы$", "", before, flags=re.I).rstrip()
    for area, text in (("before_directive", before), ("after_directive", after)):
        m = COHORT.match(text)
        if not m or AMBIGUOUS.search(m["name"] or ""):
            continue
        tail = text[m.end():]
        # A code prefix of a subtype, range or another expression is not exact.
        if tail and tail[0] not in " ,":
            continue
        if area == "before_directive" and tail.strip(" ,"):
            continue
        if area == "after_directive" and not ACTION.match(tail):
            continue
        hit = ((m["label"] or m["direct"] or m["parenthetical"]).upper(), area)
        return (*hit, m["name"]) if include_label else hit
    return None


def name_cohort(statement, name_index):
    """Resolve an entire patient clause, never a disease-name substring."""
    if name_index is None:
        return None
    s = norm(statement).strip(" •●▪·*–—-\uf0b7")
    verbs = list(VERB.finditer(s))
    if len(verbs) != 1:
        return None
    v = verbs[0]
    before = re.sub(r"\s+мы$", "", s[:v.start()].strip(), flags=re.I)
    after = s[v.end():].strip()
    for area, text in (("before_directive", before), ("after_directive", after)):
        m = re.match(PATIENT, text, re.I)
        if not m:
            continue
        phrase = text[m.end():].strip()
        exact = bool(re.match(r"^диагнозом\s+", phrase, re.I))
        if exact:
            phrase = re.sub(r"^диагнозом\s+", "", phrase, flags=re.I)
        if area == "after_directive":
            # Enumerate boundaries and require exactly one whole-clause match.
            # No arbitrary cut at a disease-name prefix before a qualifier.
            boundaries = [a.start() for a in re.finditer(r"\b(?:назнач\w+|примен\w+|использ\w+|провод\w+|добав\w+|начат\w+|начин\w+|выполн\w+|предлаг\w+)\b", phrase, re.I)]
            if len(boundaries) != 1:
                continue
            phrase = phrase[:boundaries[0]].strip()
        phrase = phrase.rstrip(", ")
        if exact and ((phrase.startswith("«") and phrase.endswith("»")) or (phrase.startswith('"') and phrase.endswith('"'))):
            phrase = phrase[1:-1].strip()
        if not phrase or len(phrase) > 160 or codes(phrase) or AMBIGUOUS.search(phrase) or not re.fullmatch(r"[а-яёА-ЯЁ0-9 -]+", phrase):
            continue
        result = name_index.lookup(phrase, exact=exact)
        return dict(result, cohort_location=area, reference=name_index.receipt)
    return None


def assess(statement, section, doc, receipt, locator, *, name_index=None):
    """Call only while the actual normalized source block is available."""
    st, head = norm(statement), norm(section)
    sc, hc = codes(st), codes(head)
    matched = explicit_cohort(st, include_label=True)
    allowed = set(doc.get("matched_codes") or [])
    digest = sha256(st.encode()).hexdigest()
    anchored = (digest == locator.get("statement_sha256") and bool(re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("sha256", ""))))
                and locator.get("document_sha256") == receipt.get("sha256")
                and locator.get("code_version") == doc.get("locator", {}).get("code_version"))
    status, reason = "unresolved", "no_explicit_cohort_code"
    code, area, label = matched or (None, None, None)
    name = name_cohort(st, name_index) if not sc else None
    labelled = name_index.lookup(label.strip()) if label and name_index is not None else None
    heading = None
    if name_index is not None:
        heading_label = re.sub(r"^\s*3(?:\.\d+){0,3}[.\s]+", "", head).strip()
        heading_label = re.sub(r"^лечени[ея]\s+", "", heading_label, flags=re.I)
        heading = name_index.lookup(heading_label) if heading_label else None
    inferred = code or (name["codes"][0] if name and name["status"] == "unique_reference_name" else None)
    conflict = bool(inferred and any(h and h.get("codes") and h["codes"] != [inferred] for h in (labelled, heading)))
    if not anchored:
        status, reason = "unresolved", "source_anchor_mismatch"
    elif len(set(sc + hc)) > 1:
        status, reason = "ambiguous", "multiple_or_conflicting_codes"
    elif conflict:
        status, reason = "ambiguous", "reference_name_conflicts_with_code_or_heading"
    elif code and code in allowed and sc == [code] and (not hc or hc == [code]):
        status, reason = "explicit_cohort_code", "single_exact_catalog_code_in_patient_clause"
    elif code and code not in allowed:
        status, reason = "unresolved", "code_not_in_document_catalog"
    elif sc:
        status, reason = "code_mention_candidate", "code_not_in_strict_patient_clause"
    elif name and name["status"] == "unique_reference_name":
        code = name["codes"][0]
        area = name["cohort_location"]
        if code not in allowed:
            status, reason = "unresolved", "name_code_not_in_document_catalog"
        elif hc and hc != [code]:
            status, reason = "ambiguous", "reference_name_conflicts_with_section_code"
        else:
            status, reason = "explicit_cohort_reference_name", "unique_versioned_reference_name_in_patient_clause"
    elif name and name["status"] == "ambiguous_reference_name":
        status, reason = "ambiguous", "reference_name_has_multiple_codes"
    elif hc:
        status, reason = "heading_code_candidate", "heading_alone_not_cohort_evidence"
    elif heading and heading.get("codes"):
        status, reason = "heading_name_candidate", "heading_name_alone_not_cohort_evidence"
    return dict(status=status, reason=reason, cohort_code=code, cohort_location=area,
                statement_codes=sc, section_codes=hc, document_codes=sorted(allowed),
                statement_sha256=digest, section_sha256=sha256(head.encode()).hexdigest(),
                document_sha256=receipt.get("sha256"), code_version=locator.get("code_version"),
                name_evidence=name, labelled_name_evidence=labelled, heading_name_evidence=heading,
                clinical_applicability_verified=False, subtype_applicability_verified=False)


def matches_query(row, doc, selected, extraction):
    """Recheck binding before routing a multi-family record. Fail closed."""
    s, loc = row.get("directive_scope"), row.get("locator")
    if not isinstance(s, dict) or not isinstance(loc, dict) or not isinstance(extraction, dict):
        return False
    code = selected.get("code")
    sha = extraction.get("sha256")
    name = s.get("name_evidence") or {}
    reference = extraction.get("directive_name_reference") or {}
    name_ok = (s.get("status") == "explicit_cohort_reference_name" and s.get("statement_codes") == []
               and name.get("status") == "unique_reference_name" and name.get("codes") == [code]
               and name.get("reference") == reference and reference.get("status") == "found"
               and all(re.fullmatch(r"[0-9a-f]{64}", str(reference.get(k, ""))) for k in ("nsi_sha256", "who_sha256")))
    code_ok = s.get("status") == "explicit_cohort_code" and s.get("statement_codes") == [code]
    return bool(code and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)
                and extraction.get("title_identity", {}).get("status") == "found"
                and (code_ok or name_ok)
                and s.get("cohort_code") == code
                and s.get("section_codes") in ([], [code])
                and s.get("document_codes") == sorted(set(doc.get("matched_codes") or []))
                and code in s["document_codes"]
                and row.get("doc_id") == doc.get("id")
                and loc.get("code_version") == s.get("code_version") == doc.get("locator", {}).get("code_version")
                and loc.get("document_sha256") == s.get("document_sha256") == sha
                and isinstance(loc.get("statement_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", loc["statement_sha256"])
                and loc["statement_sha256"] == s.get("statement_sha256")
                and s.get("section_sha256") == sha256(norm(row.get("section")).encode()).hexdigest())

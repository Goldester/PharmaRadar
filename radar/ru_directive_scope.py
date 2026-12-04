"""Conservative ICD attribution of individual RU guideline directives.

An explicit cohort code can establish document-local scope, not clinical
eligibility. Heading-only and ambiguous mentions remain document evidence.
No disease aliases, inferred subtypes or prescription mappings.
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


def explicit_cohort(statement):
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
        return (m["label"] or m["direct"] or m["parenthetical"]).upper(), area
    return None


def assess(statement, section, doc, receipt, locator):
    """Call only while the actual normalized source block is available."""
    st, head = norm(statement), norm(section)
    sc, hc = codes(st), codes(head)
    matched = explicit_cohort(st)
    allowed = set(doc.get("matched_codes") or [])
    digest = sha256(st.encode()).hexdigest()
    anchored = (digest == locator.get("statement_sha256") and bool(re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("sha256", ""))))
                and locator.get("document_sha256") == receipt.get("sha256")
                and locator.get("code_version") == doc.get("locator", {}).get("code_version"))
    status, reason = "unresolved", "no_explicit_cohort_code"
    code, area = matched or (None, None)
    if not anchored:
        status, reason = "unresolved", "source_anchor_mismatch"
    elif len(set(sc + hc)) > 1:
        status, reason = "ambiguous", "multiple_or_conflicting_codes"
    elif code and code in allowed and sc == [code] and (not hc or hc == [code]):
        status, reason = "explicit_cohort_code", "single_exact_catalog_code_in_patient_clause"
    elif code and code not in allowed:
        status, reason = "unresolved", "code_not_in_document_catalog"
    elif sc:
        status, reason = "code_mention_candidate", "code_not_in_strict_patient_clause"
    elif hc:
        status, reason = "heading_code_candidate", "heading_alone_not_cohort_evidence"
    return dict(status=status, reason=reason, cohort_code=code, cohort_location=area,
                statement_codes=sc, section_codes=hc, document_codes=sorted(allowed),
                statement_sha256=digest, section_sha256=sha256(head.encode()).hexdigest(),
                document_sha256=receipt.get("sha256"), code_version=locator.get("code_version"),
                clinical_applicability_verified=False, subtype_applicability_verified=False)


def matches_query(row, doc, selected, extraction):
    """Recheck binding before routing a multi-family record. Fail closed."""
    s, loc = row.get("directive_scope"), row.get("locator")
    if not isinstance(s, dict) or not isinstance(loc, dict) or not isinstance(extraction, dict):
        return False
    code = selected.get("code")
    sha = extraction.get("sha256")
    return bool(code and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)
                and extraction.get("title_identity", {}).get("status") == "found"
                and s.get("status") == "explicit_cohort_code"
                and s.get("cohort_code") == code and s.get("statement_codes") == [code]
                and s.get("section_codes") in ([], [code])
                and s.get("document_codes") == sorted(set(doc.get("matched_codes") or []))
                and code in s["document_codes"]
                and row.get("doc_id") == doc.get("id")
                and loc.get("code_version") == s.get("code_version") == doc.get("locator", {}).get("code_version")
                and loc.get("document_sha256") == s.get("document_sha256") == sha
                and isinstance(loc.get("statement_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", loc["statement_sha256"])
                and loc["statement_sha256"] == s.get("statement_sha256")
                and s.get("section_sha256") == sha256(norm(row.get("section")).encode()).hexdigest())

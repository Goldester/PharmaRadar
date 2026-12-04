"""Conservative numeric sidecar for the existing official RU PDF extractor."""
from datetime import date
from hashlib import sha256
import re
from urllib.parse import urlsplit
from .regimen_candidates import digest
from .regimen_exposure import decimal_text, number, stamp, key

HOSTS = {"apicr.minzdrav.gov.ru", "cr.minzdrav.gov.ru"}
DOSE = r"(?<![\w.,+\-–])(?P<dose>\d+(?:[.,]\d+)?)\s*(?P<unit>мкг|мг|г|МЕ)\s+"
ROUTE = r"(?P<route>внутрь|перорально|подкожно|внутривенно)"
FREQ = r"(?P<freq>[12]\s+раз(?:а)?\s+в\s+(?:сутки|день)|ежедневно|каждые\s+\d{1,3}\s+(?:час(?:а|ов)?|дн(?:я|ей)|недел(?:ю|и|ь)))"
DURATION = r"(?:\s+в\s+течение\s+(?P<duration>\d{1,4})\s+(?P<duration_unit>дн(?:я|ей)|недел(?:ю|и|ь)))?(?!\w)"
PATTERNS = [re.compile(DOSE + ROUTE + r"\s+" + FREQ + DURATION, re.I),
            re.compile(DOSE + FREQ + r"\s+" + ROUTE + DURATION, re.I)]
CAUTION = re.compile(r"\b(?:или|либо|не|максимальн\w*|минимальн\w*|начальн\w*|нагрузочн\w*|титра\w*|"
                     r"повыш\w*|сниж\w*|коррекц\w*|увелич\w*|уменьш\w*|при необходимости|детям|"
                     r"почечн\w*|печеночн\w*|массы тела|площади поверхности|инфуз\w*)\b|"
                     r"\d\s*[-–—]\s*\d|(?:мг|мкг|МЕ)\s*/\s*(?:кг|м2|м²)", re.I)


def official(url):
    try:
        u = urlsplit(url)
        return u.scheme == "https" and u.hostname in HOSTS and not u.username and not u.password
    except (TypeError, ValueError):
        return False


def extract(statement, row, doc, receipt, *, as_of=None):
    """Use the locally read directive, not a public index or a free-text summary."""
    as_of = as_of or date.today()
    names = row.get("regimen_mentions") or []
    loc = row.get("locator") or {}; ref = receipt.get("source") or {}
    if (row.get("regimen_scope") != "single_named_medicine_not_monotherapy_claim"
            or row.get("evidence_status") != "machine_extracted_directive" or row.get("polarity") != "positive"
            or len(names) != 1 or not isinstance(names[0], str) or "+" in names[0]
            or not official(doc.get("url")) or not official(ref.get("url"))
            or (receipt.get("title_identity") or {}).get("status") != "found"
            or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("sha256", "")))
            or loc.get("document_sha256") != receipt["sha256"]
            or loc.get("statement_sha256") != sha256(statement.encode()).hexdigest()
            or ref.get("sha256") != receipt["sha256"]):
        return []
    # A version number is not a date. Keep the cover's approval year, if verified.
    year = (receipt.get("edition_metadata") or {}).get("approval_year")
    observed = str(year) if stamp(str(year), as_of) else None
    source = {k:ref[k] for k in ("url", "sha256", "receipt", "retrieved_at") if k in ref}
    out = []
    matches = sorted([m for p in PATTERNS for m in p.finditer(statement)], key=lambda m:m.start())
    for m in matches:
        flags = ["multiple_schedules_in_directive"] if len(matches) != 1 else []
        if CAUTION.search(statement) or re.search(r"(?:[-–—+<>≤≥~±]|\b(?:до|от))\s*$", statement[max(0,m.start()-30):m.start()], re.I):
            flags.append("complex_or_conditional_schedule")
        if re.search(r"\d(?:[.,]\s*|\s+)$", statement[max(0,m.start()-30):m.start()]):
            flags.append("incomplete_numeric_token")
        if re.match(r"\s*(?:в течение|до|затем|далее|с последующ|/|и\b)", statement[m.end():], re.I):
            flags.append("unparsed_continuation")
        freq = m["freq"].lower().split()
        if freq[0] == "ежедневно": hours = 24
        elif freq[0] in {"1", "2"}: hours = 24 // int(freq[0])
        else: hours = int(freq[1]) * (1 if freq[2].startswith("час") else 24 if freq[2].startswith("дн") else 168)
        days = int(m["duration"])*(7 if m["duration_unit"].lower().startswith("недел") else 1) if m["duration"] else None
        try:
            dose = number(m["dose"].replace(",", "."))
            if not 1 <= hours <= 87600 or (days is not None and not 1 <= days <= 3660): continue
        except ValueError:
            continue
        if doc.get("match_basis") != "exact_code" or len(doc.get("matched_code_families") or []) != 1:
            flags.append("indication_scope_unverified")
        if not observed: flags.append("undated_edition")
        result = dict(jurisdiction="RU", active_ingredients=names, dose=decimal_text(dose),
            dose_unit={"мг":"mg", "мкг":"mcg", "г":"g", "ме":"IU"}[m["unit"].lower()],
            route={"внутрь":"oral", "перорально":"oral", "подкожно":"subcutaneous", "внутривенно":"intravenous"}[m["route"].lower()],
            interval_hours=hours, explicit_duration_days=days, source=source, source_date=observed,
            source_date_precision="year" if observed else None, url=row.get("source_url"), edition=doc.get("edition"),
            code_version=loc.get("code_version"), document_id=doc.get("id"), catalog_status=doc.get("catalog_status"),
            stated_end_year=(receipt.get("edition_metadata") or {}).get("stated_end_year"), currentness_verified=False,
            cohort=row.get("cohort"), locator=dict(loc, start=m.start(), end=m.end(), section=row.get("section")),
            flags=flags, status="source_candidate", indication_confirmed=False, usable_in_financial_model=False)
        result["id"] = digest(result); out.append(result)
        if len(out) >= 12: break
    return out


def from_report(report, target):
    """Only same-ingredient directives from the official extraction channel."""
    rows = []
    for field in ("guideline_evidence", "related_document_evidence"):
        for row in report.get(field, []):
            for c in row.get("regimen_candidates", []):
                if (c.get("jurisdiction") == "RU" and len(c.get("active_ingredients") or []) == 1
                        and key(c["active_ingredients"][0]) == key(target)):
                    rows.append(c)
    return list({c["id"]:c for c in rows}.values())

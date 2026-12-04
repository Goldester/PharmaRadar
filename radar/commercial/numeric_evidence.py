"""Unit-bearing numerical source candidates and an explicit reviewed import bridge.

No abstract sentence is redistributed by this sidecar. Locators refer to the
whitespace-normalized abstract in the cached, SHA-256-receipted response.
"""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from urllib.parse import urlparse

from .cohort_evidence import CRITERIA, MEASURES, SCHEMA, dated_record
from .indication_funnel import DEMAND_BASES, MARKET_FIELDS
from .market_reference import key

NUMBER = r"(?:\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)"
ANNUAL = r"(?:\s*(?:/|per\s+)\s*(?:year|yr|год)|\s+в\s+год|\s+annually|\s+ежегодно)"
UNITS = {
    "patients_per_year": r"(?:patients?|persons?|people|пациент(?:ов|а|ы)?|человек)" + ANNUAL,
    "episodes_per_year": r"(?:episodes?|эпизод(?:ов|а|ы)?)" + ANNUAL,
    "courses_per_year": r"(?:courses?|курс(?:ов|а|ы)?)" + ANNUAL,
    "percent": r"%",
    "patients": r"patients?|persons?|people|пациент(?:ов|а|ы)?|человек",
    "episodes": r"episodes?|эпизод(?:ов|а|ы)?",
    "courses": r"courses?|курс(?:ов|а|ы)?",
    "months": r"months?|месяц(?:ев|а|ы)?",
    "weeks": r"weeks?|недел(?:ь|и|я)",
    "days": r"days?|дн(?:ей|я|и)|день",
    "dose_mass": r"mg|mcg|µg|мг|мкг",
    "packs": r"packs?|packages?|упаков(?:ок|ка|ки)",
    "currency": r"RUB|USD|EUR|JPY|CNY|руб(?:лей|ля|ль|\.)?",
}
UNIT_PATTERN = "|".join("(?P<" + name + ">" + pattern + ")" for name, pattern in UNITS.items())
TOKEN = re.compile(r"(?<![\w.,+\-−])(?P<number>" + NUMBER + r")\s*(?:" + UNIT_PATTERN + r")(?!\w)", re.I)
RANGE_PREFIX = re.compile(r"\d\s*(?:[-–—−]|to|and|до|и)\s*$", re.I)
CAUTION = re.compile(r"confidence interval|hazard ratio|odds ratio|relative risk|"
                     r"\bCI\b|доверительн|отношение шансов|"
                     r"\b(?:approximately|about|at least|up to|more than|less than)\b|"
                     r"примерно|около|не менее|не более", re.I)
RU = re.compile(r"(?<!\w)(?:Russia|Russian|Росс[ияией]+|РФ)(?!\w)", re.I)


def _digest(value):
    return sha256(value.encode("utf-8")).hexdigest()


def _number(raw):
    value = raw.replace(" ", "").replace("\u00a0", "")
    # 1,234 or 1.234 may be a grouped integer or decimal. Never choose.
    if re.fullmatch(r"\d{1,3}[.,]\d{3}", value):
        return None
    try:
        n = Decimal(value.replace(",", "."))
    except InvalidOperation:
        return None
    if not n.is_finite() or n < 0 or n > Decimal("1000000000000000"):
        return None
    return n


def extract_numbers(abstract, publication, task, receipt, *, limit=12):
    if not isinstance(abstract, str) or not abstract or not 1 <= limit <= 30:
        return []
    # Skip oversized text rather than truncating a numerical token or locator.
    if len(abstract) > 100000:
        return []
    abstract_sha = _digest(abstract)
    rows = []
    for m in TOKEN.finditer(abstract):
        unit = next(k for k in UNITS if m.group(k) is not None)
        raw = m.group("number")
        value = _number(raw)
        before = abstract[max(0, m.start()-35):m.start()]
        after = abstract[m.end():m.end()+35]
        left = max(abstract.rfind(". ", 0, m.start()), abstract.rfind("! ", 0, m.start()),
                   abstract.rfind("? ", 0, m.start()))
        left = left + 2 if left >= 0 else 0
        ends = [abstract.find(x, m.end()) for x in (". ", "! ", "? ")]
        right = min((x+1 for x in ends if x >= 0), default=len(abstract))
        context = abstract[left:right]
        flags = []
        if value is None:
            flags.append("ambiguous_number")
        if RANGE_PREFIX.search(before) or re.match(r"\s*(?:[-–—−]|to|до)\s*\d", after, re.I):
            flags.append("range_or_signed_context")
        if re.search(r"(?:[+\-−<>≤≥~±]|\b(?:minus|менее|более))\s*$", before, re.I):
            flags.append("signed_or_inequality_context")
        if CAUTION.search(context):
            flags.append("statistical_or_approximate_context")
        if re.match(r"\s*(?:/|per\b|на\s+\d)", after, re.I):
            flags.append("rate_or_compound_unit")
        if re.search(r"\d(?:[.,]\s*|\s+)$", before):
            flags.append("incomplete_numeric_token")
        if unit == "percent" and value is not None and value > 100:
            flags.append("outside_fraction_range")
        if unit in {"patients", "episodes", "courses", "packs", "patients_per_year",
                    "episodes_per_year", "courses_per_year"} and value is not None and value != value.to_integral_value():
            flags.append("fractional_count")
        # A decimal string is a lexical hint, not a chosen model value.
        stable = json.dumps([publication["url"], receipt["sha256"], task["metric"],
                             abstract_sha, m.start(), m.end()], ensure_ascii=False, separators=(",", ":"))
        rows.append(dict(id=_digest(stable), publication=publication["url"],
            publication_date=publication.get("publication_date") or publication.get("publication_year"),
            metric=task["metric"], search_scope=task["scope"], query=task["query"],
            raw_value=m.group(), numeric_hint=str(value) if value is not None else None,
            unit_family=unit, raw_unit=m.group(unit), flags=flags,
            source=receipt, locator=dict(kind="normalized_abstract_chars", start=m.start(), end=m.end(),
                abstract_sha256=abstract_sha, context_sha256=_digest(context)),
            russia_text_signal=bool(RU.search(context)), population=None, observation_period=None,
            denominator=None, status="candidate", usable_in_financial_model=False))
        if len(rows) >= limit:
            break
    return rows


def _text(obj, name):
    value = obj.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError("Required nonempty reviewed field: " + name)
    return value.strip()


def prepare_import(research, decision, *, today=None):
    """Prepare one preliminary normalized observation from REPLAYED search.

    The workspace caller rebuilds research from the offline source cache. This
    pure function never trusts a candidate submitted by the client and does not
    create a target definition, write a file, or grant either financial approval.
    """
    today = today or date.today()
    if not isinstance(decision, dict) or not isinstance(research, dict):
        raise ValueError("Expected replayed research and review decision")
    candidate_id = _text(decision, "candidate_id")
    matches = [c for p in research.get("publications", []) for c in p.get("numeric_candidates", [])
               if c.get("id") == candidate_id]
    if len(matches) != 1:
        raise ValueError("Candidate unavailable or nonunique in replayed source")
    hit = matches[0]
    if (hit.get("status") != "candidate" or hit.get("usable_in_financial_model") is not False
            or hit.get("flags") or hit.get("search_scope") != "RU_SEARCH"):
        raise ValueError("Ambiguous or non-Russian candidate cannot be imported by this bridge")
    receipt = hit.get("source") or {}
    u = urlparse(receipt.get("url") or "")
    if (u.scheme != "https" or u.hostname != "www.ebi.ac.uk"
            or not u.path.startswith("/europepmc/")
            or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("sha256") or ""))
            or not receipt.get("retrieved_at")):
        raise ValueError("Invalid source receipt")
    if decision.get("source_sha256") != receipt["sha256"]:
        raise ValueError("Source revision changed; regenerate review")
    for field in ("source_checked", "identity_confirmed", "cohort_match", "national_ru_scope",
                  "unit_confirmed", "period_confirmed", "denominator_confirmed"):
        if decision.get(field) is not True:
            raise ValueError("Missing explicit confirmation: " + field)
    for field in ("reviewer", "method", "source_locator", "population_evidence",
                  "geography_evidence", "denominator_evidence", "period_evidence",
                  "metric_definition"):
        _text(decision, field)
    reviewed = date.fromisoformat(_text(decision, "reviewed_at"))
    if reviewed > today:
        raise ValueError("Review date is in the future")
    inn = _text(decision, "inn")
    if key(inn) not in {key(t) for t in research.get("molecule_terms", [])}:
        raise ValueError("Review substance must match replayed search terms")
    if key(_text(decision, "indication")) != key(research.get("indication")):
        raise ValueError("Review indication must match replayed search")
    period = _text(decision, "period")
    if not re.fullmatch(r"\d{4}", period) or not 1900 <= int(period) <= today.year:
        raise ValueError("Explicit valid observation year required")
    source_date = hit.get("publication_date")
    if not dated_record({"source_date": source_date}, today) or int(period) > int(source_date[:4]):
        raise ValueError("Observation year must not follow the dated source")
    criteria = decision.get("criteria")
    if not isinstance(criteria, dict) or set(criteria) != set(CRITERIA):
        raise ValueError("Explicit drug-specific clinical criteria required")
    for k in CRITERIA:
        if _text(criteria, k).casefold() in {"unknown", "unresolved", "not known"}:
            raise ValueError("Unknown clinical criterion")
    population = _text(decision, "population_id")
    metric = _text(decision, "metric")
    if metric not in MEASURES:
        raise ValueError("Unknown population measure")
    try:
        value = Decimal(hit["numeric_hint"])
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Invalid replayed numeric candidate") from exc
    if not value.is_finite() or not 0 <= value <= Decimal("1000000000000000"):
        raise ValueError("Invalid replayed numeric candidate")
    row = dict(inn=inn, indication=research["indication"], territory="RU", period=period,
               population_id=population, criteria=criteria, status="estimate",
               source_date=source_date, method=decision["method"],
               source=dict(url=hit["publication"], locator=decision["source_locator"],
                           numeric_candidate_id=hit["id"], snapshot=receipt,
                           abstract_locator=hit["locator"], raw_value=hit["raw_value"]),
               review={k: v for k, v in decision.items() if k not in {"candidate_id"}})
    field = _text(decision, "field")
    if field == "eligible_count":
        families = {"eligible_prevalent_patients": {"patients"},
                    "eligible_new_starts": {"patients", "patients_per_year"},
                    "eligible_episodes": {"episodes", "episodes_per_year"},
                    "eligible_courses": {"courses", "courses_per_year"}}
        if (hit["metric"] != "clinical_eligibility" or hit["unit_family"] not in families[metric]
                or value != value.to_integral_value() or decision.get("direct_eligible_count") is not True
                or (metric != "eligible_prevalent_patients" and decision.get("annual_flow_confirmed") is not True)):
            raise ValueError("Count is not a confirmed direct eligible population in the required unit")
        row.update(kind="direct", metric=metric, unit=MEASURES[metric], value=int(value))
    elif field == "population_count":
        if (metric != "eligible_prevalent_patients" or hit["metric"] != "clinical_eligibility"
                or hit["unit_family"] != "patients" or value != value.to_integral_value()
                or decision.get("prevalent_stock_confirmed") is not True
                or not _text(decision, "stock_definition")):
            raise ValueError("Need a reviewed prevalent patient stock, not incidence, trial enrollment or treatment flow")
        row.update(kind="population_count", metric="population_count", unit="patients",
                   population_basis="prevalent_patient_stock", value=int(value))
    elif field == "clinical_filter":
        if (metric != "eligible_prevalent_patients" or hit["metric"] != "clinical_eligibility"
                or hit["unit_family"] != "percent" or not 0 <= value <= 100
                or decision.get("conditional_clinical_eligibility_confirmed") is not True
                or decision.get("not_access_or_prescribing") is not True):
            raise ValueError("Expected reviewed conditional clinical percentage, not access/share or flow")
        denominator = _text(decision, "denominator_population_id")
        numerator = _text(decision, "numerator_population_id")
        if denominator == numerator or numerator != population:
            raise ValueError("Explicit distinct denominator and numerator matching this population required")
        row.update(kind="clinical_filter", metric="clinical_eligibility_filter", unit="fraction",
                   filter_basis="conditional_clinical_eligibility", low=str(value/100), high=str(value/100),
                   denominator_population_id=denominator, numerator_population_id=numerator)
    elif field in {"access_fraction", "share_fraction"}:
        if hit["metric"] != "access_and_share" or hit["unit_family"] != "percent" or not 0 <= value <= 100:
            raise ValueError("Expected reviewed access/share percentage")
        basis = _text(decision, "basis")
        if basis not in DEMAND_BASES[metric]:
            raise ValueError("Incompatible exposure basis")
        denominator = _text(decision, "denominator_population_id")
        numerator = _text(decision, "numerator_population_id")
        if denominator == numerator or (field == "access_fraction" and denominator != population):
            raise ValueError("Invalid population transition")
        row.update(kind="commercial_input", field=field, unit=MARKET_FIELDS[field],
                   basis=basis, value=float(value/100), denominator_population_id=denominator,
                   numerator_population_id=numerator)
    else:
        raise ValueError("Only reviewed eligible counts, population stock, clinical filters and access/share percentages are supported")
    return dict(schema=SCHEMA, records=[row], review_status="prepared_for_local_import",
                target_definition_required=True, usable_in_financial_model=False,
                warning="Human-classified preliminary estimate. Import beside a matching source-defined cohort. Both finance approvals remain required.")

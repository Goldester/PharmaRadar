"""Bridge source candidates to calculator inputs only after explicit source review."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urlparse

from .market import COMMON, COSTS, FRACTIONS, REQUIRED, number

COUNT_PARAMETER = {
    "existing_eligible": "prevalence",
    "new_eligible_annual": "annual_incidence",
}
COUNT_FIELDS = set(COUNT_PARAMETER)
DURATION = re.compile(r"^([\d., ]+)\s+(months?|месяц(?:а|ев)?)$", re.I)
COUNT = re.compile(r"^([\d., \u00a0]+)\s+(patients|cases|people|persons|пациент(?:ов|а)?|случа(?:ев|я|й))$", re.I)
PERCENT = re.compile(r"^([−+-]?[\d., \u00a0]+)\s*%$")


def decimal_token(token, *, integer):
    token = token.strip().replace("\u00a0", " ")
    sign = ""
    if token.startswith(("−", "-", "+")):
        sign = "-" if token[0] == "−" else token[0]
        token = token[1:].strip()
    if re.fullmatch(r"\d{1,3}(?: \d{3})+", token):
        token = token.replace(" ", "")
    if integer and re.fullmatch(r"\d{1,3}(?:,\d{3})+", token):
        raise ValueError("Ambiguous comma in count; consult the source")
    if not re.fullmatch(r"\d+(?:[.,]\d+)?", token):
        raise ValueError("Unsupported or ambiguous number format")
    try:
        value = Decimal(sign + token.replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal") from exc
    if integer and value != value.to_integral_value():
        raise ValueError("Non-integer count or duration")
    return value


def normalize(raw, field):
    if not isinstance(raw, str):
        raise ValueError("Candidate value must be text")
    if field in COUNT_FIELDS:
        match = COUNT.fullmatch(raw.strip())
        if not match:
            raise ValueError("Expected an absolute count with an explicit unit")
        return float(decimal_token(match[1], integer=True))
    if field in {"access_fraction", "share_fraction"}:
        match = PERCENT.fullmatch(raw.strip())
        if not match:
            raise ValueError("Expected an explicit percentage")
        value = decimal_token(match[1], integer=False) / 100
        if value < 0:
            raise ValueError("Percentage cannot be negative")
        if value > 1:
            raise ValueError("Percentage exceeds 100")
        return float(value)
    if field == "duration_months":
        match = DURATION.fullmatch(raw.strip())
        if not match:
            raise ValueError("Expected explicit duration in months")
        return float(decimal_token(match[1], integer=True))
    raise ValueError("No automatic numerical mapping for " + field)


def _text(review, key):
    value = review.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Review requires {key}")
    return value.strip()


def _validate_candidate(hit):
    if hit.get("status") != "candidate" or hit.get("usable_in_model") is not False:
        raise ValueError("Only unapproved discovery candidates can enter this review")
    raw = hit.get("raw_value")
    quote = hit.get("quote")
    if not isinstance(raw, str) or not isinstance(quote, str) or raw not in quote:
        raise ValueError("Extracted number must occur in the retained source sentence")
    url = urlparse(hit.get("url", ""))
    if url.scheme != "https" or url.hostname != "europepmc.org":
        raise ValueError("Candidate must link to its Europe PMC source record")
    source = hit.get("source")
    if not isinstance(source, dict):
        raise ValueError("Missing source snapshot")
    if not re.fullmatch(r"[0-9a-f]{64}", str(source.get("sha256", ""))):
        raise ValueError("Missing valid SHA-256 for source snapshot")
    snapshot_url = urlparse(source.get("url", ""))
    if snapshot_url.scheme != "https" or snapshot_url.hostname != "www.ebi.ac.uk":
        raise ValueError("Unexpected source snapshot host")
    try:
        datetime.fromisoformat(source.get("retrieved_at", ""))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid source snapshot retrieval timestamp") from exc


def reviewed_inputs(discovery, decisions):
    if not isinstance(discovery, dict) or not isinstance(decisions, dict):
        raise ValueError("Discovery and review must be JSON objects")
    kind = decisions.get("kind")
    if kind not in REQUIRED:
        raise ValueError("Select a known demand kind")
    cohort = discovery.get("cohort") or {}
    nct = cohort.get("nct")
    if not nct or decisions.get("nct") != nct:
        raise ValueError("Review must refer to the same NCT")
    candidates = discovery.get("evidence_candidates")
    if not isinstance(candidates, list):
        raise ValueError("Discovery has no candidate list")
    by_id = {hit.get("id"): hit for hit in candidates if isinstance(hit, dict) and hit.get("id")}
    allowed = set(REQUIRED[kind] + COMMON + COSTS)
    reviews = decisions.get("reviews", {})
    assumptions = decisions.get("assumptions", {})
    if not isinstance(reviews, dict) or not isinstance(assumptions, dict):
        raise ValueError("Reviews and assumptions must be JSON objects")
    inputs = {}

    for field, review in reviews.items():
        if field not in allowed:
            raise ValueError(f"{field}: not an input for the selected model")
        if not isinstance(review, dict):
            raise ValueError(f"{field}: review must be an object")
        hit = by_id.get(review.get("candidate_id"))
        if hit is None:
            raise ValueError(f"{field}: unknown candidate ID")
        _validate_candidate(hit)

        try:
            date.fromisoformat(_text(review, "reviewed_at"))
        except ValueError as exc:
            raise ValueError(f"{field}: reviewed_at must be YYYY-MM-DD") from exc
        for key in ("reviewer", "population", "geography", "period", "denominator",
                    "unit", "method", "source_locator", "metric_definition",
                    "cohort_evidence", "geography_evidence", "denominator_evidence",
                    "period_evidence"):
            _text(review, key)
        if review.get("source_checked") is not True:
            raise ValueError(f"{field}: reviewer must confirm the source was checked")
        if review.get("cohort_match") is not True:
            raise ValueError(f"{field}: target cohort correspondence not confirmed")

        geography = review["geography"].strip().upper()
        if geography != "WORLD" and not re.fullmatch(r"[A-Z]{2}", geography):
            raise ValueError(f"{field}: geography must be an ISO alpha-2 code or WORLD")
        parameter = hit.get("parameter")

        if field in COUNT_FIELDS:
            if parameter != COUNT_PARAMETER[field] or geography != "RU":
                raise ValueError(f"{field}: only direct Russian {COUNT_PARAMETER[field]} counts are eligible")
            if review.get("direct_eligible_count") is not True:
                raise ValueError(f"{field}: general disease count is not an eligible cohort count")
            if field == "new_eligible_annual" and review.get("annual_period") is not True:
                raise ValueError(f"{field}: annual flow not established")
            expected_unit = "persons" if field == "existing_eligible" else "persons/year"
            if review["unit"] != expected_unit:
                raise ValueError(f"{field}: expected unit {expected_unit}")
        elif field == "access_fraction":
            if parameter != "treatment_access" or review["unit"] != "fraction":
                raise ValueError("access_fraction requires a reviewed treatment-access percentage")
        elif field == "duration_months":
            if parameter != "treatment_duration" or review["unit"] != "months":
                raise ValueError("duration_months requires a reviewed treatment-duration value")
        else:
            # Share, net price, royalties and costs are commercial assumptions,
            # not epidemiological values. They must remain scenario inputs.
            raise ValueError(f"{field}: cannot be promoted from literature candidates")

        if geography != "RU" and not _text(review, "transfer_rationale"):
            raise ValueError(f"{field}: foreign estimate requires a transfer rationale")

        inputs[field] = {
            "value": normalize(hit["raw_value"], field),
            "status": "estimate",
            "source": {"candidate_id": hit["id"], "publication": hit["url"],
                       "source_snapshot": hit["source"], "quote": hit["quote"],
                       "locator": review["source_locator"]},
            "method": review["method"],
            "review": {k: v for k, v in review.items() if k != "candidate_id"},
        }

    for field, assumption in assumptions.items():
        if field not in allowed or field in inputs:
            raise ValueError(f"{field}: invalid or duplicate assumption")
        if not isinstance(assumption, dict) or assumption.get("status") != "scenario":
            raise ValueError(f"{field}: assumption must be labelled scenario")
        # Reuse the calculator's validation so bad assumptions fail at review time.
        number({field: assumption}, field,
               field in FRACTIONS | {"royalty_fraction"},
               field in {"duration_months", "units_per_month" })
        inputs[field] = assumption

    # Validate the assembled partial input set; missing values remain explicitly missing.
    from .market import calculate
    calculate(kind, inputs)
    return {"kind": kind, "nct": nct, "inputs": inputs,
            "warning": "Numbers are copied deterministically only after a human source, geography, denominator, period and cohort review."}

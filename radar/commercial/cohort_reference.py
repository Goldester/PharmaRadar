"""Dated research context, isolated from all eligible-population calculations."""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from urllib.parse import urlsplit

SCHEMA = "pharmaradar.commercial.cohort_reference.v1"
UNITS = {
    "prevalence": {"percent", "per_1000", "per_100000"},
    "incidence": {"per_100000_person_years", "per_1000_person_years"},
    "treatment_fraction": {"percent", "fraction"},
    "observed_count": {"patients", "persons"},
}
LICENSES = {"https://creativecommons.org/licenses/by/4.0/", "https://creativecommons.org/publicdomain/zero/1.0/"}


def required_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 1000:
        raise ValueError("missing or excessive text field")
    return value.strip()


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("invalid numeric value")
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid numeric value") from None
    if not n.is_finite() or n < 0 or n > 10**12:
        raise ValueError("nonfinite or out-of-range value")
    return n


def validate(record, *, today=None):
    today = today or date.today()
    if not isinstance(record, dict):
        raise ValueError("expected reference record")
    # Whitelist fields: never forward user-supplied approval or model flags.
    r = {k: required_text(record.get(k)) for k in ("id", "territory", "geography", "population", "outcome", "method", "limitations")}
    aliases = record.get("indications")
    if not isinstance(aliases, list) or not 1 <= len(aliases) <= 30:
        raise ValueError("exact indication aliases required")
    r["indications"] = [required_text(x) for x in aliases]
    if r["territory"] != "RU":
        raise ValueError("reference adapter currently limited to Russia")
    period = record.get("observation_years")
    if (not isinstance(period, list) or len(period) != 2 or any(type(y) is not int for y in period)
            or not 1900 <= period[0] <= period[1] <= today.year):
        raise ValueError("invalid observation period")
    r["observation_years"] = period[:]
    metric, unit = record.get("metric"), record.get("unit")
    if not isinstance(metric, str) or unit not in UNITS.get(metric, set()):
        raise ValueError("incompatible metric/unit")
    v = number(record.get("value"))
    bound = {"percent": 100, "fraction": 1, "per_1000": 1000, "per_100000": 100000}.get(unit, 10**12)
    if v > bound or (metric == "observed_count" and v != v.to_integral_value()):
        raise ValueError("value outside unit range")
    r.update(metric=metric, unit=unit, value=float(v))
    d = record.get("denominator")
    if not isinstance(d, dict):
        raise ValueError("denominator definition required")
    kind = d.get("kind")
    if kind not in ("observed_sample", "standardized_population", "person_time", "count_scope"):
        raise ValueError("unknown denominator kind")
    if metric == "incidence" and kind != "person_time":
        raise ValueError("incidence requires person-time denominator")
    if metric != "incidence" and kind == "person_time":
        raise ValueError("person-time is not a prevalence denominator")
    if kind == "count_scope" and metric != "observed_count":
        raise ValueError("count scope is not a rate denominator")
    denom = dict(kind=kind, definition=required_text(d.get("definition")), count=None,
                 sample_count=None, numerator_count=None)
    for k in ("count", "sample_count", "numerator_count"):
        n = d.get(k)
        if n is not None:
            n = number(n)
            if n != n.to_integral_value() or (k != "numerator_count" and n == 0):
                raise ValueError("invalid denominator count")
            denom[k] = int(n)
    if kind == "standardized_population" and (denom["count"] is not None or denom["numerator_count"] is not None):
        raise ValueError("standardized rates cannot be reconstructed from sample counts")
    if kind in ("observed_sample", "person_time") and denom["count"] is None:
        raise ValueError("observed denominator missing")
    if denom["numerator_count"] is not None:
        if kind != "observed_sample" or denom["numerator_count"] > denom["count"]:
            raise ValueError("inconsistent numerator")
        scale = {"percent": 100, "fraction": 1, "per_1000": 1000, "per_100000": 100000}.get(unit)
        if scale is None:
            raise ValueError("numerator not compatible with unit")
        places = record.get("reported_decimals")
        if type(places) is not int or not 0 <= places <= 6:
            raise ValueError("reported rounding precision required")
        if abs(Decimal(denom["numerator_count"]) * scale / denom["count"] - v) > Decimal(5).scaleb(-places-1):
            raise ValueError("reported rate inconsistent with numerator and denominator")
        r["reported_decimals"] = places
    r["denominator"] = denom
    ci = record.get("confidence_interval_95")
    if ci is not None:
        if not isinstance(ci, list) or len(ci) != 2:
            raise ValueError("invalid confidence interval")
        lo, hi = map(number, ci)
        if not lo <= v <= hi <= bound:
            raise ValueError("invalid confidence bounds")
        r["confidence_interval_95"] = [float(lo), float(hi)]
    source = record.get("source")
    if not isinstance(source, dict):
        raise ValueError("source required")
    s = {k: required_text(source.get(k)) for k in ("url", "title", "authors", "locator", "publication_date", "license_url", "checked_on")}
    url = urlsplit(s["url"])
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("invalid source URL")
    if not period[1] <= date.fromisoformat(s["publication_date"]).year or not date.fromisoformat(s["publication_date"]) <= date.fromisoformat(s["checked_on"]) <= today:
        raise ValueError("inconsistent source dates")
    if s["license_url"] not in LICENSES:
        raise ValueError("explicit permitted article license required")
    r.update(source=s, status="reference_only", usable_as_eligible_population=False,
             usable_in_financial_model=False, national_extrapolation_allowed=False)
    return r


def parse(raw, *, today=None):
    if len(raw) > 2_000_000:
        raise ValueError("reference bundle too large")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema") != SCHEMA or not isinstance(data.get("records"), list) or not 1 <= len(data["records"]) <= 500:
        raise ValueError("invalid reference bundle")
    rows = [validate(r, today=today) for r in data["records"]]
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("duplicate reference id")
    return rows, sha256(raw).hexdigest()


def matching(rows, indication, normalize):
    return [r for r in rows if normalize(indication) in {normalize(a) for a in r["indications"]}]

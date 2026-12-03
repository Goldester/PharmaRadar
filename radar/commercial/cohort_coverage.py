"""Partial-identification bounds for incompletely measured cohorts.

A measured fraction and a conditional outcome may be combined only in the
same population and time window. Unverified relationships yield a clearly
conditional fraction scenario, never a population count or eligible input.
"""
from datetime import date
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING
from .cohort_evidence import matching_publications, source_ok
from .cohort_estimate import number


def fraction_interval(record):
    if not isinstance(record, dict) or not source_ok(record):
        return None
    v, step = number(record.get("value")), number(record.get("rounding_step"))
    if v is None or step is None or v > 1 or step > 1 or record.get("unit") != "fraction":
        return None
    return max(Decimal(0), v-step/2), min(Decimal(1), v+step/2)


def measurement_bounds(record, as_of, denominators=()):
    """Return scoped result and rejection reason, never estimate eligibility.

    For coverage c and positive share p in measured patients, the positive
    fraction in the whole population lies in [c*p, c*p+(1-c)].
    With rounded inputs, both extremes occur at the smallest feasible c.
    No assumption about the unmeasured patients' outcomes is made.
    """
    try:
        date_ok = date.fromisoformat(record["observation_date"]) <= date.fromisoformat(as_of)
        period_ok = (len(record["period"]) == 4 and record["period"].isdigit()
                     and int(record["period"]) <= date.fromisoformat(record["observation_date"]).year)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None, "Missing or invalid observation date/measurement year"
    coverage, outcome = record.get("coverage"), record.get("outcome")
    c, p = fraction_interval(coverage), fraction_interval(outcome)
    dims = ("territory", "period", "population_id")
    relation = record.get("relationship_status")
    if not (date_ok and period_ok and record.get("territory") == "RU"
            and record.get("population_id") and source_ok(record)
            and c is not None and p is not None
            and coverage.get("metric") == "measurement_coverage_fraction"
            and outcome.get("metric") == "positive_fraction_among_measured"
            and all(coverage.get(k) == record.get(k) == outcome.get(k) for k in dims)
            and coverage.get("measured_population_id")
            and relation in {"verified", "unconfirmed"}
            and record.get("relationship_reason")):
        return None, "Incompatible population, year, metric, units, source or measurement fraction"
    measured_id = coverage["measured_population_id"]
    if (relation == "verified" and outcome.get("measured_population_id") != measured_id
            or relation == "unconfirmed" and outcome.get("measured_population_id") not in (None, measured_id)):
        return None, "Outcome denominator does not match measured population"
    lo, hi = c[0]*p[0], 1-c[0]*(1-p[1])
    base = None
    if relation == "verified" and record.get("denominator_id"):
        matches = [d for d in denominators if d.get("id") == record["denominator_id"]]
        if len(matches) != 1:
            return None, "Missing or ambiguous exact measurement denominator"
        base = matches[0]
        n = number(base.get("value"))
        if not (n is not None and n == n.to_integral_value()
                and all(base.get(k) == record.get(k) for k in dims)
                and base.get("observation_date") == record["observation_date"]
                and base.get("measurement_window") == record["period"]
                and base.get("kind") == "measurement_denominator"
                and base.get("metric") == "measurement_population_count"
                and base.get("unit") == "patients" and source_ok(base)):
            return None, "Count denominator not compatible with measurement window/population"
    count = None
    if base is not None:
        count = {"value": None, "low": int((n*lo).to_integral_value(rounding=ROUND_FLOOR)),
                 "high": int((n*hi).to_integral_value(rounding=ROUND_CEILING)), "unit": "patients"}
    return {"id": record["id"], "scope": {k:record[k] for k in (*dims,"observation_date","metric","unit")},
            "status": "scoped_measurement_bounds" if relation == "verified" else "conditional_scenario_only",
            "relationship_status": relation, "relationship_reason": record["relationship_reason"],
            "coverage": {**coverage,"fraction_low":float(c[0]),"fraction_high":float(c[1])},
            "outcome": {**outcome,"fraction_low":float(p[0]),"fraction_high":float(p[1])},
            "frequency": record.get("frequency"), "denominator": base,
            "fraction_bounds": {"value": None, "low": float(lo), "high": float(hi), "unit": "fraction",
                                "formula": "[c_low × p_low, 1 − c_low × (1 − p_high)]",
                                "method": "worst_case_missingness_with_reported_rounding",
                                "status": "estimate_range" if relation == "verified" else "conditional_scenario"},
            "count_bounds": count, "source": record["source"],
            "limitations": record.get("limitations", []), "usable_as_eligible_population": False,
            "usable_as_eligibility_filter": False, "usable_in_financial_model": False}, None


def coverage_estimates(bundle, target, denominators):
    results, audit = [], []
    records = list(matching_publications(bundle, target["inn_terms"], target["indication"]))
    # Measurement-window cohorts are not point-in-time prevalence stocks. A
    # 2025 annual population can have a 2026 extraction date without becoming
    # a 2026 prevalence denominator. Only explicit linked count records qualify.
    bases = [r for r in records if r.get("kind") == "measurement_denominator"]
    for r in records:
        if r.get("kind") != "measurement_coverage":
            continue
        result, reason = measurement_bounds(r, target["as_of"], bases)
        audit.append({"kind": "measurement_coverage", "candidate": r,
                      "decision": "reference_only" if result else "rejected",
                      "reason": reason or "Separate missing-measurement bounds; no drug eligibility"})
        if result:
            results.append(result)
    return results, audit

"""Reviewed age-dependent dispensing, reconciled to the longitudinal forecast."""
from copy import deepcopy
from decimal import Decimal, localcontext
from math import fsum, isclose, isfinite
from .market_reference import concept
from .regimen_exposure import evidence, key, text

BASIS = "active_patient_months"
UNIT = "expected_packs_per_active_patient_month"


def nonnegative(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
        raise ValueError("Invalid longitudinal forecast quantity")
    return float(value)


def input_value(forecast, field):
    raw = (forecast.get("input_evidence") or {}).get(field)
    if not isinstance(raw, dict):
        raise ValueError("Retained forecast evidence required: " + field)
    value = nonnegative(raw.get("value"))
    if raw.get("status") == "missing" and value is None:
        return None
    if raw.get("status") not in {"verified", "estimate", "scenario"} or value is None:
        raise ValueError("Invalid forecast evidence: " + field)
    return value


def reconcile(actual, expected):
    actual = nonnegative(actual)
    if actual is None or expected is None:
        if actual is not expected:
            raise ValueError("Longitudinal exposure does not reconcile to forecast")
    elif not isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-8):
        raise ValueError("Longitudinal exposure does not reconcile to forecast")


def age_schedule(forecast):
    """Same uniform starts, month-end retention and cap as patient_forecast."""
    if forecast.get("kind") != "chronic":
        raise ValueError("Age-based SKU mode supports chronic forecasts only; stage transitions need separate evidence")
    duration = input_value(forecast, "duration_months")
    drop = input_value(forecast, "monthly_discontinuation_fraction")
    if duration is not None and (duration <= 0 or not duration.is_integer()):
        raise ValueError("Expected positive whole duration months")
    if drop is not None and drop > 1:
        raise ValueError("Invalid discontinuation fraction")
    schedule = forecast.get("annual_schedule")
    metadata = forecast.get("metadata") or {}
    base, horizon = metadata.get("base_year"), metadata.get("horizon_years")
    if (not isinstance(schedule, list) or any(isinstance(v, bool) or not isinstance(v, int) for v in (base, horizon))
            or not 1 <= horizon <= 30 or len(schedule) != horizon + 1):
        raise ValueError("Complete longitudinal calendar schedule required")
    cohorts, result = [], []
    for i, row in enumerate(schedule):
        if row.get("year_index") != i or row.get("calendar_year") != base+i:
            raise ValueError("Longitudinal calendar schedule mismatch")
        starts = nonnegative(row.get("treatment_starts"))
        if cohorts is None or any(v is None for v in (starts, duration, drop)):
            cohorts = None
            ages, total, active = None, None, None
        else:
            values = {}
            totals = []
            for _ in range(12):
                cohorts.append((1, starts/12))
                totals.append(fsum(n for _, n in cohorts))
                for age, n in cohorts:
                    values.setdefault(age, []).append(n)
                cohorts = [(age+1, n*(1-drop)) for age,n in cohorts if age < duration and n > 0 and drop < 1]
            ages = {age:fsum(v) for age,v in values.items()}
            total, active = fsum(totals), fsum(n for _, n in cohorts)
            reconcile(fsum(ages.values()), total)
        reconcile(row.get("patient_months"), total)
        reconcile(row.get("active_patients_year_end"), active)
        result.append(dict(calendar_year=base+i, treatment_starts=starts, patient_months=total,
                           active_patients_year_end=active, age_months=ages))
    return result


def volumes(config, forecast, candidate, as_of):
    from .sku_finance import amount
    plan = config.get("dispensing_plan")
    if (config.get("exposure_basis") != BASIS or any(k in config for k in ("allocation_record", "reference_anchors", "approved_phase_allocations", "course_completion_confirmed"))
            or not evidence(plan, as_of) or not all(plan.get(k) is True for k in (
                "clinical_scope_confirmed", "dispensing_policy_confirmed", "pack_rounding_included", "no_double_counting_confirmed", "constant_age_profile_confirmed"))):
        raise ValueError("Independent reviewed monthly dispensing plan required")
    identity = candidate.get("identity_resolution") or {}
    names = [candidate.get("label"), identity.get("russian_inn_candidate"), *identity.get("clinical_search_terms", [])]
    if (key(plan.get("inn")) not in {key(n) for n in names if n} or plan.get("territory") != "RU"
            or concept(plan.get("indication")) != concept(candidate.get("indication")) or not plan.get("population_id")
            or config.get("population_id") != plan["population_id"] or not isinstance(plan.get("criteria"),dict) or not plan["criteria"]):
        raise ValueError("Dispensing plan must match approved identity, indication and Russian population")
    text(plan,"regimen_id"); text(plan,"dispensing_plan_id")
    presentations = plan.get("presentations")
    if not isinstance(presentations,list) or not 1 <= len(presentations) <= 20:
        raise ValueError("Expected 1..20 reviewed presentations")
    ids, exact = [], set()
    for p in presentations:
        if (not evidence(p,as_of) or p.get("presentation_verified") is not True or key(p.get("inn")) != key(plan["inn"])):
            raise ValueError("Reviewed exact same-ingredient presentation required")
        ident = text(p,"presentation_id")
        signature = tuple(text(p,k) for k in ("registration","registry_id","presentation"))
        if ident in ids or signature in exact:
            raise ValueError("Duplicate dispensing presentation")
        ids.append(ident); exact.add(signature)
    bands = plan.get("age_bands")
    if not isinstance(bands,list) or not 1 <= len(bands) <= 60:
        raise ValueError("Expected 1..60 age bands")
    first, checked = 1, []
    for i, b in enumerate(bands):
        if (not evidence(b,as_of) or isinstance(b.get("start_month"),bool) or not isinstance(b.get("start_month"),int)
                or b["start_month"] != first):
            raise ValueError("Age bands must start at month one and be contiguous")
        last = b.get("end_month")
        if (i == len(bands)-1 and last is not None) or (i < len(bands)-1 and (isinstance(last,bool) or not isinstance(last,int) or not first <= last <= 372)):
            raise ValueError("Final age band must be open-ended; no gaps or overlap")
        coefficients = b.get("packs_per_patient_month")
        if not isinstance(coefficients,dict) or set(coefficients) != set(ids):
            raise ValueError("Every age band needs explicit coefficients for all presentations, including zero or missing")
        checked.append((first,last,{ident:amount(coefficients[ident],UNIT,as_of) for ident in ids},b))
        if last is not None: first=last+1
    schedule = age_schedule(forecast)
    if plan.get("first_calendar_year") != schedule[0]["calendar_year"] or plan.get("last_calendar_year") != schedule[-1]["calendar_year"]:
        raise ValueError("Dispensing plan must cover the exact forecast years")
    result = []
    for year in schedule:
        ages=year.pop("age_months")
        rows=[]
        for first,last,coeff,source in checked:
            exposure = None if ages is None else fsum(v for k,v in ages.items() if k>=first and (last is None or k<=last))
            rows.append(dict(start_month=first,end_month=last,patient_months=exposure,coefficients=coeff,evidence=source))
        total={}
        with localcontext() as ctx:
            ctx.prec=50
            for ident in ids:
                pieces=[(r["patient_months"],r["coefficients"][ident]) for r in rows]
                total[ident]=None if any(n is None or c is None for n,c in pieces) else sum((Decimal(str(n))*c for n,c in pieces),Decimal(0))
        traces=[{k:v for k,v in r.items() if k != "coefficients"} for r in rows]
        result.append(dict(**year,pack_volumes=total,age_band_exposures=traces))
    return ids,result,deepcopy(plan)

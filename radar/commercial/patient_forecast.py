"""Deterministic monthly cohort and annual revenue forecast."""
from math import fsum, isfinite

from .market import COMMON, COSTS, FRACTIONS, REQUIRED, number


_LONGITUDINAL = {"chronic", "staged"}
_COURSE_UNITS = {"one_time": "patients", "acute": "episodes", "prevention": "courses"}
_POPULATION = ("existing_eligible", "new_eligible_annual")
_PROFILES = ("access_fraction_by_year", "share_fraction_by_year")
_DISCONTINUATION = "monthly_discontinuation_fraction"
_MISSING = {"value": None, "status": "missing"}


def _read_number(raw, key, *, fraction=False, positive=False, bounds=None):
    if not isinstance(raw, dict):
        raise ValueError(f"{key}: expected an evidence object")
    if raw.get("status") == "missing":
        if raw.get("value") is not None:
            raise ValueError(f"{key}: missing evidence must have a null value")
        return None
    status = raw.get("status")
    provenance = ("source", "method") if status in ("verified", "estimate") else ("assumption",)
    if any(not isinstance(raw.get(field), str) or not raw[field].strip() for field in provenance):
        raise ValueError(f"{key}: required provenance: {', '.join(provenance)}")
    try:
        value = number({key: raw}, key, fraction=fraction, positive=positive)
    except OverflowError as exc:
        raise ValueError(f"{key}: expected a finite number") from exc
    if bounds and (not value.is_integer() or not bounds[0] <= value <= bounds[1]):
        raise ValueError(f"{key}: expected an integer in [{bounds[0]}, {bounds[1]}]")
    return value


def _read_inputs(kind, inputs):
    specialist = REQUIRED[kind]
    distinct_people = kind not in {"acute", "prevention"}
    if not distinct_people and specialist[0] in inputs and any(key in inputs for key in _POPULATION):
        raise ValueError("Use either the annual episode/course field or the two population fields")
    # Acute and prevention retain the market.py convention when no cohort inputs are supplied.
    population = _POPULATION if distinct_people or any(key in inputs for key in _POPULATION) else specialist
    required = ("base_year", "horizon_years", *population, *COMMON)
    if kind in _LONGITUDINAL:
        required += (_DISCONTINUATION,)
    unknown = inputs.keys() - set(required + COSTS + _PROFILES)
    if unknown:
        raise ValueError("Unknown forecast inputs: " + ", ".join(sorted(map(str, unknown))))
    evidence, values = {}, {}
    fractions = FRACTIONS | {"royalty_fraction", _DISCONTINUATION}
    for key in required + COSTS:
        raw = inputs.get(key, _MISSING)
        bounds = {"base_year": (1900, 2200), "horizon_years": (1, 30)}.get(key)
        value = _read_number(raw, key, fraction=key in fractions, bounds=bounds,
                             positive=key in {"units_per_month", "duration_months"})
        values[key] = int(value) if bounds and value is not None else value
        evidence[key] = {**raw, "value": value}

    duration = values["duration_months"]
    if duration is not None:
        if not duration.is_integer():
            raise ValueError("duration_months: use whole months")
        if kind in _COURSE_UNITS and duration != 1:
            raise ValueError("For a single course use duration_months=1 and units_per_month=units per course")

    horizon = values["horizon_years"]
    missing = [key for key in required + COSTS if values[key] is None]
    for profile in _PROFILES:
        if profile not in inputs:
            continue
        raw = inputs[profile]
        if not isinstance(raw, list) or not 2 <= len(raw) <= 31 or (horizon is not None and len(raw) != horizon + 1):
            raise ValueError(f"{profile}: supply one evidence object per year (indexes 0 through horizon)")
        scalar = profile.removesuffix("_by_year")
        if scalar in missing:
            missing.remove(scalar)
        evidence[profile], values[profile] = [], []
        for index, item in enumerate(raw):
            name = f"{profile}[{index}]"
            value = _read_number(item, name, fraction=True)
            evidence[profile].append({**item, "value": value})
            values[profile].append(value)
            if value is None:
                missing.append(name)
    return values, population, missing, evidence


def _product(*values):
    if any(value is None for value in values):
        return None
    result = 1.0
    for value in values:
        result *= value
    return result


def _sum(*values):
    return sum(values) if all(value is not None for value in values) else None


def _profile_value(values, key, year):
    profile = values.get(f"{key}_by_year")
    return profile[year] if profile is not None else values[key]


def _exposure(cohorts, starts, duration, retention):
    """Count dispensing months, then age/reduce cohorts for the next month."""
    months = []
    for _ in range(12):
        cohorts.append((0, starts / 12))
        months.append(fsum(count for _, count in cohorts))
        cohorts = [(age + 1, count * retention) for age, count in cohorts
                   if age + 1 < duration and count > 0 and retention > 0]
    return cohorts, fsum(months)


def calculate_forecast(kind, inputs):
    """Return a versioned JSON-compatible annual schedule and input provenance."""
    if not isinstance(kind, str) or kind not in REQUIRED:
        raise ValueError("Unknown demand model")
    if not isinstance(inputs, dict):
        raise ValueError("Model inputs must be an object")
    values, population, missing, evidence = _read_inputs(kind, inputs)
    base, horizon = (values[key] for key in ("base_year", "horizon_years"))
    longitudinal = kind in _LONGITUDINAL
    carry_unstarted = kind in _LONGITUDINAL | {"one_time"}
    cohort_fields = population == _POPULATION
    initial = values.get("existing_eligible")
    new = values.get("new_eligible_annual")
    new_backlog = 0.0
    cohorts = []
    schedule = []
    for year in range(horizon + 1) if horizon is not None else ():
        fraction = _product(*(_profile_value(values, key, year) for key in ("access_fraction", "share_fraction")))
        starts_initial = starts_new = None
        if cohort_fields:
            entering_pool = _sum(new_backlog, new)
            eligible = _sum(initial, entering_pool)
            starts_initial = _product(fraction, initial)
            starts_new = _product(fraction, entering_pool)
            starts = _sum(starts_initial, starts_new)
            if carry_unstarted:
                initial = _product(initial, None if fraction is None else 1 - fraction)
                new_backlog = _product(entering_pool, None if fraction is None else 1 - fraction)
            else:
                initial = 0.0  # This opening episode/course pool applies to year 0 only.
        else:
            eligible = values[population[0]]
            starts = _product(fraction, eligible)

        duration = values["duration_months"]
        patient_months = active = courses = None
        if longitudinal:
            drop = values[_DISCONTINUATION]
            if cohorts is not None and all(value is not None for value in (starts, duration, drop)):
                cohorts, patient_months = _exposure(cohorts, starts, int(duration), 1 - drop)
                active = fsum(count for _, count in cohorts)
            else:
                cohorts = None
            units = _product(patient_months, values["units_per_month"])
        else:
            courses = starts if duration is not None else None
            if kind == "one_time" and courses is not None:
                active = 0.0  # Single accounting period, with no continuing therapy.
            units = _product(courses, values["units_per_month"])

        revenue = _product(units, values["net_price_per_unit"])
        variable = _product(units, values["variable_cost_per_unit"])
        royalty = _product(revenue, values["royalty_fraction"])
        fixed = values["fixed_annual_cost"]
        operating_cost = _sum(variable, royalty, fixed)
        contribution = revenue - operating_cost if revenue is not None and operating_cost is not None else None
        row = {
            "year_index": year, "calendar_year": base + year if base is not None else None,
            "eligible_population": eligible, "treatment_starts": starts,
            "starts_from_initial_cohort": starts_initial, "starts_from_new_cohorts": starts_new,
            "active_patients_year_end": active, "patient_months": patient_months,
            "treatment_courses": courses, "treatment_units": units, "gross_net_price_revenue": revenue,
            "variable_manufacturing_cost": variable, "royalty": royalty, "fixed_annual_cost": fixed,
            "operating_contribution": contribution,
        }
        if any(value is not None and not isfinite(value) for value in row.values()):
            raise ValueError("Forecast exceeded the supported numeric range")
        schedule.append(row)

    unit = _COURSE_UNITS.get(kind, "patients")
    assumptions = [
        "Year 0 is the base calendar year and first modeled treatment year.",
        "Access and share are explicit annual inputs. Starts are spread evenly across 12 months.",
        "Quantities are expected volumes. Fractional patients, episodes, courses and units are permitted.",
    ]
    if carry_unstarted:
        assumptions.append("Untreated eligible patients carry forward and can start later. A person starts at most once. New cohorts must be disjoint.")
    else:
        assumptions.append("Each episode or course due is modeled once in its year. No eligible episode or course carries forward.")
    if longitudinal:
        assumptions.append("Starts receive the first month. Discontinuation and the duration cap apply at month-end, before the closing census.")
    if kind in _COURSE_UNITS:
        assumptions.append("One fulfilled course per modeled start. Course accounting does not measure patient-months.")
    if kind == "staged":
        assumptions.append("Clinical stage transitions are not modeled. Staged uses the chronic mechanics.")
    return {
        "schema_version": 1, "kind": kind, "status": "partial" if missing else "complete",
        "metadata": {
            "base_year": base, "horizon_years": horizon,
            "eligible_population_unit": unit, "treatment_starts_unit": unit,
            "treatment_courses_unit": "courses" if kind in _COURSE_UNITS else None,
            "population_input_fields": list(population),
        },
        "missing_inputs": missing, "input_evidence": evidence, "annual_schedule": schedule,
        "assumptions": assumptions,
    }

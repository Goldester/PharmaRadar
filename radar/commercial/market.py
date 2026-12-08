"""Deterministic planning models; no hidden defaults for commercial inputs."""
from math import isfinite, ceil

# chronic/staged/one_time: distinct untreated eligible people at launch plus
# new eligible people entering during the year. acute: episodes, not people.
# prevention: people due for a course during the year.
REQUIRED = {
    "chronic": ("existing_eligible", "new_eligible_annual"),
    "staged": ("existing_eligible", "new_eligible_annual"),
    "one_time": ("existing_eligible", "new_eligible_annual"),
    "acute": ("eligible_episodes_annual",),
    "prevention": ("eligible_due_annual",),
}
FRACTIONS = {"access_fraction", "share_fraction"}
COMMON = ("access_fraction", "share_fraction", "units_per_month",
          "duration_months", "net_price_per_unit")
COSTS = ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost")


def number(inputs, key, fraction=False, positive=False):
    if not isinstance(inputs, dict):
        raise ValueError("Model inputs must be an object")
    raw = inputs.get(key)
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(f"{key}: expected value, status and source/assumption")
    value = raw.get("value")
    # Explicitly missing / unavailable inputs are a normal partial-model state.
    # Validate provenance only when a numeric value could enter the calculation.
    if value is None:
        return None
    status = raw.get("status")
    if raw.get("usable_in_financial_model") is False:
        raise ValueError(f"{key}: input is explicitly marked unusable in the financial model")
    if status not in {"verified", "estimate", "scenario"}:
        raise ValueError(f"{key}: candidate or unverified inputs cannot be used")
    if status in {"verified", "estimate"}:
        if not raw.get("source") or not raw.get("method"):
            raise ValueError(f"{key}: source and method required")
    elif not raw.get("assumption"):
        raise ValueError(f"{key}: explicit scenario rationale required")
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not isfinite(value) or value < 0
            or (fraction and value > 1) or (positive and value <= 0)):
        raise ValueError(f"{key}: invalid value")
    return float(value)


def calculate(kind, inputs):
    if kind not in REQUIRED:
        raise ValueError("Unknown demand model; explicitly select one")
    if not isinstance(inputs, dict):
        raise ValueError("Model inputs must be an object")
    keys = REQUIRED[kind] + COMMON + COSTS
    v = {key: number(inputs, key, key in FRACTIONS | {"royalty_fraction"},
                     key in {"duration_months", "units_per_month"})
         for key in keys}
    missing = [key for key in REQUIRED[kind] + COMMON if v[key] is None]
    unit = {"acute": "episodes", "prevention": "courses", "chronic": "patients",
            "staged": "patients", "one_time": "patients"}[kind]
    result = {"kind": kind, "missing": missing, "missing_optional": [key for key in COSTS if v[key] is None], "monthly": [],
              "eligible_annual": None, "eligible_annual_unit": unit,
              "starts_annual": None, "starts_annual_unit": unit,
              "units_annual": None, "units_annual_unit": "treatment_units",
              "revenue_annual": None, "operating_balance_annual": None,
              "operating_break_even_units": None,
              "assumptions": ["Launch at start of year; new entrants uniformly distributed.",
                              "No carry-in treated patients, attrition or repeat courses.",
                              "Existing untreated eligible stock starts evenly over 12 months.",
                              "Monthly units approximate expected dispensing; not exact pack rounding."]}
    if v["duration_months"] is not None and not v["duration_months"].is_integer():
        raise ValueError("Use whole months; for a course use duration_months=1 and course units")
    if kind in {"one_time", "acute", "prevention"} and v["duration_months"] not in (None, 1):
        raise ValueError("Use a single course accounting period, units_per_month = units/course")
    if all(v[key] is not None for key in REQUIRED[kind]):
        result["eligible_annual"] = sum(v[key] for key in REQUIRED[kind])
    price, variable, royalty, fixed = (v["net_price_per_unit"], v["variable_cost_per_unit"],
                                       v["royalty_fraction"], v["fixed_annual_cost"])
    margin = None
    if all(x is not None for x in (price, variable, royalty)):
        margin = price * (1 - royalty) - variable
        if fixed is not None and margin > 0:
            result["operating_break_even_units"] = ceil(fixed / margin)
    if missing:
        return result
    starts = result["eligible_annual"] * v["access_fraction"] * v["share_fraction"] / 12
    duration = int(v["duration_months"])
    for month in range(1, 13):
        active = starts * min(month, duration)
        units = active * v["units_per_month"]
        result["monthly"].append({"month": month, "starts": starts, "active": active,
                                  "units": units, "revenue": units * price})
    result["starts_annual"] = starts * 12
    result["units_annual"] = sum(row["units"] for row in result["monthly"])
    result["revenue_annual"] = sum(row["revenue"] for row in result["monthly"])
    if margin is not None and fixed is not None:
        result["operating_balance_annual"] = result["units_annual"] * margin - fixed
    return result

"""Traceable three-scenario ranges for Russian commercial assumptions.

This module selects evidence in strict order: exact target evidence, a
scope-compatible analogue, then a sourced broad benchmark. A separate
stress-only tier is allowed for sensitivity testing but is never described as
an industry benchmark or promoted to an observed fact.

It does not calculate revenue/NPV, approve evidence, or assert route feasibility.
"""
from copy import deepcopy
from datetime import date
import math


SCHEMA = "pharmaradar.commercial.scenario_ranges.v1"
POLICY_VERSION = "2026-12-06"
SCENARIOS = ("pessimistic", "base", "optimistic")
ROUTES = ("development", "licensing", "localization", "rights_acquisition")

FIELD_UNITS = {
    "eligible_patients": "patients_RU",
    "new_eligible_annual": "patients_per_year",
    "eligible_episodes_annual": "episodes_per_year",
    "eligible_due_annual": "courses_per_year",
    "units_per_course": "packs_per_course",
    "monthly_discontinuation_fraction": "fraction",
    "access_fraction": "fraction_of_eligible",
    "share_fraction": "fraction_of_accessible",
    "duration_months": "months_per_patient_course",
    "packs_per_treated_patient_year": "pack_equivalents_per_patient_52_weeks",
    "manufacturer_net_rub_per_pack": "RUB_per_pack_manufacturer_net",
    "comparator_annual_cost_rub": "RUB_per_patient_52_weeks_comparator_reference",
    "variable_cost_per_unit": "RUB_per_treatment_unit",
    "royalty_fraction": "fraction_of_net_sales",
    "fixed_annual_cost": "RUB_per_year",
    "regulatory": "RUB_total",
    "development.clinical_development": "RUB_total",
    "development.regulatory": "RUB_total",
    "development.product_cogs": "RUB_per_treatment_unit",
    "development.commercialization": "RUB_per_year",
    "development.working_capital": "RUB_total",
    "licensing.license_upfront": "RUB_total",
    "licensing.license_advance": "RUB_total",
    "licensing.license_milestone": "RUB_per_milestone",
    "licensing.royalty": "fraction_of_net_sales",
    "localization.technology_transfer_fee": "RUB_total",
    "localization.transfer_advance": "RUB_total",
    "localization.transfer_milestone": "RUB_per_milestone",
    "localization.manufacturing_service": "RUB_per_treatment_unit",
    "localization.capex": "RUB_total",
    "localization.production_cogs": "RUB_per_treatment_unit",
    "rights_acquisition.rights_acquisition": "RUB_total",
    "rights_acquisition.acquisition_advance": "RUB_total",
    "rights_acquisition.acquisition_milestone": "RUB_per_milestone",
    "rights_acquisition.royalty": "fraction_of_net_sales",
    "rights_acquisition.product_cogs": "RUB_per_treatment_unit",
    "rights_acquisition.commercialization": "RUB_per_year",
}

FRACTION_FIELDS = {
    "access_fraction", "share_fraction", "royalty_fraction", "monthly_discontinuation_fraction",
    "licensing.royalty", "rights_acquisition.royalty",
}
INTEGER_FIELDS = {"eligible_patients", "new_eligible_annual", "eligible_episodes_annual", "eligible_due_annual", "duration_months"}
COHORT_FIELDS = {"eligible_patients", "new_eligible_annual", "eligible_episodes_annual", "eligible_due_annual"}
NO_GENERIC_BENCHMARK = {
    "eligible_patients", "new_eligible_annual", "eligible_episodes_annual", "eligible_due_annual",
    "duration_months", "manufacturer_net_rub_per_pack",
    "comparator_annual_cost_rub", "packs_per_treated_patient_year",
}
BROAD_BENCHMARK_FIELDS = {
    "access_fraction", "share_fraction", "variable_cost_per_unit",
    "royalty_fraction", "fixed_annual_cost",
    "development.clinical_development", "development.regulatory",
    "development.product_cogs", "development.commercialization",
    "development.working_capital", "licensing.license_upfront",
    "licensing.license_advance", "licensing.license_milestone",
    "licensing.royalty", "localization.technology_transfer_fee",
    "localization.transfer_advance", "localization.transfer_milestone",
    "localization.manufacturing_service", "localization.capex",
    "localization.production_cogs", "rights_acquisition.rights_acquisition",
    "rights_acquisition.acquisition_advance",
    "rights_acquisition.acquisition_milestone", "rights_acquisition.royalty",
    "rights_acquisition.product_cogs", "rights_acquisition.commercialization",
}
ROUTE_COST_FIELDS = tuple(
    field for field in FIELD_UNITS if "." in field
)
REVERSE_SCENARIO_FIELDS = {
    "variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost", "regulatory", "comparator_annual_cost_rub",
    "monthly_discontinuation_fraction",
    *ROUTE_COST_FIELDS,
}

MARKET_MODEL_FIELDS = {
    "chronic": (
        "eligible_patients", "new_eligible_annual", "access_fraction", "share_fraction",
        "duration_months", "packs_per_treated_patient_year", "manufacturer_net_rub_per_pack",
        "monthly_discontinuation_fraction",
    ),
    "staged": (
        "eligible_patients", "new_eligible_annual", "access_fraction", "share_fraction",
        "duration_months", "packs_per_treated_patient_year", "manufacturer_net_rub_per_pack",
        "monthly_discontinuation_fraction",
    ),
    "one_time": (
        "eligible_patients", "new_eligible_annual", "access_fraction", "share_fraction",
        "units_per_course", "manufacturer_net_rub_per_pack",
    ),
    "acute": (
        "eligible_episodes_annual", "access_fraction", "share_fraction",
        "units_per_course", "manufacturer_net_rub_per_pack",
    ),
    "prevention": (
        "eligible_due_annual", "access_fraction", "share_fraction",
        "units_per_course", "manufacturer_net_rub_per_pack",
    ),
}
ROUTE_FINANCE_FIELDS = {
    "development": (
        "regulatory", "development.clinical_development",
        "development.product_cogs", "development.commercialization",
    ),
    "licensing": (
        "regulatory", "licensing.license_upfront", "licensing.license_milestone",
        "licensing.royalty", "variable_cost_per_unit", "fixed_annual_cost",
    ),
    "localization": (
        "regulatory", "localization.technology_transfer_fee", "localization.capex",
        "localization.manufacturing_service", "localization.production_cogs", "fixed_annual_cost",
    ),
    "rights_acquisition": (
        "regulatory", "rights_acquisition.rights_acquisition",
        "rights_acquisition.acquisition_milestone", "rights_acquisition.royalty",
        "rights_acquisition.product_cogs", "rights_acquisition.commercialization",
    ),
}

ROUTE_REQUIREMENTS = {
    "development": (
        "territorial freedom to operate and development rights",
        "clinical and regulatory development capability",
        "approved development budget and accountable owner",
    ),
    "licensing": (
        "verified licensor title and territorial rights",
        "signed or independently reviewed license terms",
        "upfront, advance, milestones, royalty base and payment triggers",
    ),
    "localization": (
        "manufacturing and technology-transfer rights",
        "qualified site, GMP status, capacity and product-specific validation",
        "transfer scope, capex, COGS, service fee and quality agreement",
    ),
    "rights_acquisition": (
        "verified seller title and chain of rights",
        "territorial scope, encumbrances and freedom to operate",
        "acquisition price, earn-outs, milestones and assumed liabilities",
    ),
}

_DIRECT_FACT_STATUSES = {"verified", "estimate", "derived_estimate", "reference_only", "observed_not_net"}
_ANALOG_FACT_STATUSES = {"verified", "estimate", "derived_estimate", "reference_only", "observed_not_net"}
_CONFIDENCE_ORDER = {"high": 4, "medium": 3, "low": 2, "very_low": 1}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _has_source(value):
    return value not in (None, "", [], {})


def _key(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def _effective_scope(scope):
    result = deepcopy(_mapping(scope.get("cohort_scope")))
    result.update({k: deepcopy(v) for k, v in scope.items() if k != "cohort_scope"})
    return result


def _protocol_verified(scope):
    protocol = _mapping(scope.get("protocol_applicability"))
    if not protocol:
        protocol = _mapping(_mapping(scope.get("cohort_scope")).get("protocol_applicability"))
    return (
        protocol.get("status") == "verified"
        and not protocol.get("missing_criteria")
        and not protocol.get("mismatches")
    )


def _population_signature(scope):
    for name in ("population_id", "population_definition", "criteria_signature", "denominator_definition"):
        if scope.get(name):
            return name, scope.get(name)
    return None, None


def _exact_scope_match(record, target, field):
    candidate = _mapping(record.get("scope"))
    candidate_scope = dict(record)
    candidate_scope.update(candidate)
    territory = candidate_scope.get("territory") or candidate_scope.get("country")
    indication = candidate_scope.get("indication")
    molecule = candidate_scope.get("molecule") or candidate_scope.get("inn")
    if _key(territory) not in {"ru", "russia", "россия"}:
        return False
    if _key(indication) != _key(target.get("indication")):
        return False

    if field in {"eligible_patients", "access_fraction", "share_fraction"}:
        target_name, target_population = _population_signature(target)
        candidate_name, candidate_population = _population_signature(candidate_scope)
        if not target_population or not candidate_population or target_name != candidate_name:
            return False
        if _key(target_population) != _key(candidate_population):
            return False

    if field in {"share_fraction", "duration_months", "packs_per_treated_patient_year", "manufacturer_net_rub_per_pack", "comparator_annual_cost_rub"}:
        if not target.get("molecule") or not molecule or _key(molecule) != _key(target.get("molecule")):
            return False

    if field in {"packs_per_treated_patient_year", "manufacturer_net_rub_per_pack", "comparator_annual_cost_rub"}:
        target_presentation = (
            target.get("presentation_id") or target.get("presentation") or target.get("pack_id")
        )
        candidate_presentation = (
            candidate.get("presentation_id") or candidate.get("presentation") or candidate.get("pack_id")
            or candidate_scope.get("presentation_id") or candidate_scope.get("presentation") or candidate_scope.get("pack_id")
        )
        if not target_presentation or not candidate_presentation:
            return False
        if _key(target_presentation) != _key(candidate_presentation):
            return False

    if field == "duration_months":
        metric = record.get("metric")
        trial_specific = (
            record.get("evidence_basis") == "trial"
            or metric in {"trial_treatment_duration", "trial_follow_up"}
            or bool(candidate_scope.get("nct") or candidate_scope.get("trial_id"))
        )
        if trial_specific:
            candidate_nct = candidate_scope.get("nct")
            if not target.get("nct") or candidate_nct != target.get("nct"):
                return False
        else:
            target_name, target_population = _population_signature(target)
            candidate_name, candidate_population = _population_signature(candidate_scope)
            if target_population and (
                not candidate_population or target_name != candidate_name
                or _key(target_population) != _key(candidate_population)
            ):
                return False

    if field == "packs_per_treated_patient_year":
        trial_specific = (
            record.get("evidence_basis") == "trial"
            or record.get("metric") == "trial_regimen"
            or bool(candidate_scope.get("nct") or candidate_scope.get("trial_id"))
        )
        if trial_specific:
            candidate_nct = candidate_scope.get("nct")
            if not target.get("nct") or candidate_nct != target.get("nct"):
                return False

    if field in ROUTE_COST_FIELDS:
        target_route = field.split(".", 1)[0]
        candidate_route = candidate.get("route") or record.get("route")
        if candidate_route != target_route:
            return False
        currency = candidate.get("currency") or record.get("currency")
        if currency and currency != "RUB" and not record.get("normalized_to_target_currency"):
            return False
    return True


def _compatible(record, target, tier, field):
    marker = record.get("scope_match")
    if tier == "direct":
        if marker not in (None, True, "exact", "exact_target"):
            return False
        return _exact_scope_match(record, target, field)

    if tier == "analog":
        if marker not in ("same_indication", "same_class", "comparable", "same_population"):
            return False
        candidate_scope = _mapping(record.get("scope"))
        indication = candidate_scope.get("indication") or record.get("indication")
        if indication and _key(indication) != _key(target.get("indication")):
            return False
        territory = candidate_scope.get("territory") or candidate_scope.get("country") or record.get("territory")
        if not territory or _key(territory) not in {"ru", "russia", "россия"}:
            if not record.get("normalized_to_target_territory"):
                return False
        if field in {"manufacturer_net_rub_per_pack", "packs_per_treated_patient_year"} and not record.get("normalized_to_target_unit"):
            return False
        if field == "eligible_patients" and marker not in ("same_indication", "same_population", "comparable"):
            return False
        if field == "packs_per_treated_patient_year" and not record.get("normalized_to_target_unit"):
            return False
        if field == "share_fraction" and marker not in ("same_class", "same_population", "comparable"):
            return False
        if "." in field:
            route = field.split(".", 1)[0]
            analogue_route = candidate_scope.get("route") or record.get("route")
            if analogue_route != route:
                return False
            currency = candidate_scope.get("currency") or record.get("currency")
            if currency and currency != "RUB" and not record.get("normalized_to_target_currency"):
                return False
        return True

    if tier == "benchmark":
        if marker not in ("broad", "industry", "wide_industry") or field not in BROAD_BENCHMARK_FIELDS:
            return False
        if "." in field:
            route = field.split(".", 1)[0]
            candidate_scope = _mapping(record.get("scope"))
            if (candidate_scope.get("route") or record.get("route")) != route:
                return False
            currency = candidate_scope.get("currency") or record.get("currency")
            if currency and currency != "RUB" and not record.get("normalized_to_target_currency"):
                return False
        return True
    if tier == "stress":
        return True
    return False


def _valid_candidate(record, field, unit, target, tier):
    if not isinstance(record, dict):
        return False
    if record.get("unit") != unit:
        return False
    status = record.get("status")
    if tier == "direct" and status not in _DIRECT_FACT_STATUSES:
        return False
    if tier == "analog" and status not in _ANALOG_FACT_STATUSES:
        return False
    if tier == "benchmark" and status not in {"benchmark", "reference_only"}:
        return False
    if tier == "stress" and status not in {"scenario", "scenario_range"}:
        return False
    if tier != "stress" and (not _has_source(record.get("source")) or not _text(record.get("method"))):
        return False
    if tier == "stress" and (not _text(record.get("method")) or not _text(record.get("assumption"))):
        return False
    if not _compatible(record, target, tier, field):
        return False
    if field == "manufacturer_net_rub_per_pack" and tier != "stress":
        if record.get("price_basis") != "manufacturer_net":
            return False
        if tier != "direct" and not record.get("same_presentation"):
            return False
    if field == "duration_months":
        if record.get("metric") not in {"treatment_duration", "patient_duration"} and tier != "stress":
            return False
    return True


def _bounds(record, field, tier):
    low = _number(record.get("low"))
    high = _number(record.get("high"))
    value = _number(record.get("value", record.get("base")))
    if low is not None or high is not None:
        if low is None or high is None or low > high:
            return None
        base = value if value is not None else (low + high) / 2
        if not low <= base <= high:
            return None
    elif value is not None:
        if tier == "direct":
            spread = 0.0 if record.get("status") == "verified" else 0.20
        elif tier == "analog":
            spread = 0.35
        elif tier == "benchmark":
            spread = 0.50
        else:
            return None
        low, base, high = value * (1 - spread), value, value * (1 + spread)
    else:
        return None

    if field in FRACTION_FIELDS:
        if low < 0 or high > 1:
            low, base, high = max(0.0, low), min(1.0, base), min(1.0, high)
            if low > base or base > high:
                return None
    elif low < 0:
        return None

    if field in INTEGER_FIELDS:
        low = math.floor(low)
        base = int(round(base))
        high = math.ceil(high)
        if field == "duration_months" and low < 1:
            low = 1
        if low > base or base > high:
            return None
    return low, base, high


def _confidence(record, tier):
    explicit = record.get("confidence")
    if explicit not in _CONFIDENCE_ORDER:
        explicit = None
    if tier == "direct":
        default = {
            "verified": "high",
            "estimate": "medium",
            "derived_estimate": "low",
            "benchmark": "low",
            "reference_only": "low",
            "observed_not_net": "low",
            "scenario": "low",
        }.get(record.get("status"), "low")
        return explicit or default
    if tier in {"analog", "benchmark"}:
        if explicit in {"very_low", "low"}:
            return explicit
        return "low"
    return "very_low"


def _median(values):
    values = sorted(values)
    count = len(values)
    middle = count // 2
    if count % 2:
        return values[middle]
    return (values[middle - 1] + values[middle]) / 2


def _sources(records):
    values = [deepcopy(record.get("source")) for record in records if _has_source(record.get("source"))]
    return values[0] if len(values) == 1 else values


def _source_dates(records):
    values = [deepcopy(record.get("source_date") or record.get("date")) for record in records
              if record.get("source_date") or record.get("date")]
    return values[0] if len(values) == 1 else values or None


def _missing(field, reason):
    return {
        "low": None, "base": None, "high": None,
        "unit": FIELD_UNITS[field], "status": "missing",
        "provenance_tier": "missing", "source": None, "source_date": None,
        "method": "No compatible evidence selected; no numeric value generated.",
        "assumption": "Do not infer this input. Keep it null until a scoped source or explicitly approved stress-only policy is supplied.",
        "confidence": "very_low", "original_status": None, "source_statuses": [],
        "source_methods": [], "source_assumptions": [], "source_scopes": [], "missing_reason": reason,
        "usable_in_financial_model": False,
    }


def _resolve(field, target, direct_inputs, analog_inputs, benchmark_inputs, stress_inputs):
    unit = FIELD_UNITS[field]
    cohort_verified = _protocol_verified(target)
    tiers = (
        ("direct", direct_inputs.get(field)),
        ("analog", analog_inputs.get(field)),
        ("benchmark", benchmark_inputs.get(field)),
        ("stress", stress_inputs.get(field)),
    )
    if field in COHORT_FIELDS and not cohort_verified:
        # Keep source-defined eligible patients missing until protocol fit is verified.
        # An explicitly labelled stress coordinate may still drive a conditional model.
        stress = stress_inputs.get(field)
        if not stress:
            return _missing(field, "Selected trial protocol applicability and target cohort are not verified; no source-defined Russian eligible cohort.")
        tiers = (("stress", stress),)
    if _key(target.get("territory")) not in {"ru", "russia", "россия"}:
        tiers = tuple((tier, raw) for tier, raw in tiers if tier != "stress")
    for tier, raw in tiers:
        if tier == "benchmark" and field in NO_GENERIC_BENCHMARK:
            continue
        if tier == "stress" and field == "comparator_annual_cost_rub":
            continue
        records = raw if isinstance(raw, list) else [raw]
        valid = []
        for record in records:
            if not _valid_candidate(record, field, unit, target, tier):
                continue
            bounds = _bounds(record, field, tier)
            if bounds is not None:
                valid.append((record, bounds))
        if not valid:
            continue

        if tier == "direct":
            record, bounds = valid[0]
            low, base, high = bounds
            source_records = [record]
            method = record["method"]
            assumption = record.get("assumption") or "Direct source input; scenario copy only, original fact remains unchanged."
            original_status = record.get("status")
            confidence = _confidence(record, tier)
        elif tier == "analog":
            lows = [item[1][0] for item in valid]
            bases = [item[1][1] for item in valid]
            highs = [item[1][2] for item in valid]
            low, base, high = min(lows), _median(bases), max(highs)
            source_records = [item[0] for item in valid]
            method = "Comparable analogue range; source observations remain reference-only and are not promoted to target facts."
            assumption = "Transfer only as a low-confidence scenario for the explicitly marked comparable scope."
            statuses = [item[0].get("status") for item in valid]
            original_status = statuses[0] if len(statuses) == 1 else statuses
            confidence = "low"
        elif tier == "benchmark":
            lows = [item[1][0] for item in valid]
            bases = [item[1][1] for item in valid]
            highs = [item[1][2] for item in valid]
            low, base, high = min(lows), _median(bases), max(highs)
            source_records = [item[0] for item in valid]
            method = "Wide sourced industry/reference interval; not a target-specific observation."
            assumption = "Broad benchmark transferred only as a low-confidence scenario pending expert review."
            statuses = [item[0].get("status") for item in valid]
            original_status = statuses[0] if len(statuses) == 1 else statuses
            confidence = "low"
        else:
            record, bounds = valid[0]
            low, base, high = bounds
            source_records = [record]
            method = record["method"]
            assumption = record["assumption"]
            original_status = record.get("status")
            confidence = "very_low"

        return {
            "low": low, "base": base, "high": high, "unit": unit,
            "status": "scenario_range", "provenance_tier": tier,
            "source": _sources(source_records),
            "source_date": _source_dates(source_records),
            "method": method, "assumption": assumption,
            "confidence": confidence, "original_status": original_status,
            "source_statuses": [item.get("status") for item in source_records],
            "source_methods": [item.get("method") for item in source_records],
            "source_assumptions": [item.get("assumption") for item in source_records],
            "source_scopes": [deepcopy(item.get("scope") or {}) for item in source_records],
            "missing_reason": None, "usable_in_financial_model": False,
        }
    return _missing(field, "No compatible direct source, comparable analogue, sourced broad benchmark or explicit stress-only range.")


def _scenario_input(range_record, field, scenario):
    result = deepcopy(range_record)
    result.pop("low", None)
    result.pop("base", None)
    result.pop("high", None)
    coordinates = ({"pessimistic": "high", "base": "base", "optimistic": "low"}
                   if field in REVERSE_SCENARIO_FIELDS else
                   {"pessimistic": "low", "base": "base", "optimistic": "high"})
    value = range_record.get(coordinates[scenario])
    result.update(
        value=value,
        unit=FIELD_UNITS[field],
        status="scenario" if value is not None else "missing",
        scenario_id=scenario,
        range={name: range_record.get(name) for name in ("low", "base", "high")},
        method=range_record.get("method"),
        assumption=(
            range_record.get("assumption")
            if value is None else
            str(range_record.get("assumption") or "") + " Scenario coordinate: " + scenario + "."
        ),
        usable_in_financial_model=bool(
            value is not None and _text(range_record.get("method")) and _text(range_record.get("assumption"))
        ),
    )
    return result


def _condition(record, name):
    record = _mapping(record)
    status = record.get("status")
    verified = (
        status == "verified"
        and _has_source(record.get("source"))
        and _text(record.get("method"))
        and _text(record.get("reviewer"))
        and _text(record.get("reviewed_at"))
    )
    return {
        "status": "verified" if verified else "unverified",
        "source": deepcopy(record.get("source")),
        "source_date": deepcopy(record.get("source_date") or record.get("date")),
        "method": record.get("method"),
        "assumption": record.get("assumption"),
        "missing_reason": None if verified else (
            record.get("missing_reason") or "Independent rights/capability evidence and dated review are required."
        ),
    }


def build_scenario_ranges(
    scope,
    direct_inputs,
    *,
    analog_inputs=None,
    benchmark_inputs=None,
    stress_inputs=None,
    route_conditions=None,
    as_of=None,
):
    """Return three traceable scenario sets without changing factual source inputs.

    Candidate facts must carry the exact expected unit. Direct inputs must be
    marked scope_match='exact' (or provide a complete exact RU scope); analogues
    must explicitly mark same_indication/same_class/comparable; broad references
    must explicitly mark broad/industry. Stress inputs are a separate final
    fallback and are never labelled as empirical industry benchmarks.
    """
    target = _effective_scope(_mapping(scope))
    direct_inputs = _mapping(direct_inputs)
    analog_inputs = _mapping(analog_inputs)
    benchmark_inputs = _mapping(benchmark_inputs)
    stress_inputs = _mapping(stress_inputs)
    route_conditions = _mapping(route_conditions)

    fields = tuple(FIELD_UNITS)
    ranges = {
        field: _resolve(
            field, target, direct_inputs, analog_inputs, benchmark_inputs, stress_inputs
        )
        for field in fields
    }
    demand_kind = target.get("demand_kind") or "chronic"
    required_market_fields = MARKET_MODEL_FIELDS.get(demand_kind)
    required_fields = set(required_market_fields or ())
    for route_fields in ROUTE_FINANCE_FIELDS.values():
        required_fields.update(route_fields)
    scenario_blockers = {}
    scenarios = {}
    for scenario in SCENARIOS:
        inputs = {
            field: _scenario_input(ranges[field], field, scenario)
            for field in fields
        }
        missing_for_scenario = [
            field for field in fields if inputs[field].get("value") is None
        ]
        blockers = []
        if required_market_fields is None:
            blockers.append({
                "field": "demand_kind",
                "reason": "No scenario-range contract is defined for demand model " + str(demand_kind),
            })
        for field in sorted(required_fields):
            record = inputs.get(field) or {}
            value = _number(record.get("value"))
            if (
                value is None
                or record.get("status") != "scenario"
                or record.get("usable_in_financial_model") is not True
                or not _text(record.get("method"))
                or not _text(record.get("assumption"))
                or record.get("scenario_id") != scenario
            ):
                blockers.append({
                    "field": field,
                    "reason": record.get("missing_reason")
                    or "Required numeric scenario coordinate with unit, provenance, method and assumption is unavailable.",
                })
        scenario_blockers[scenario] = blockers
        scenarios[scenario] = {
            "scenario_id": scenario,
            "inputs": inputs,
            "missing_inputs": missing_for_scenario,
            "calculation_blockers": blockers,
            "usable_in_financial_model": not blockers,
        }

    condition_keys = {
        "development": ("rights", "freedom_to_operate", "development_capability", "development_budget"),
        "licensing": ("rights", "freedom_to_operate", "contract_terms"),
        "localization": ("rights", "freedom_to_operate", "production_capability", "site_qualification",
                         "transfer_requirements", "contract_terms"),
        "rights_acquisition": ("rights", "freedom_to_operate", "contract_terms"),
    }
    route_output = {}
    for route in ROUTES:
        supplied = _mapping(route_conditions.get(route))
        conditions = {
            name: _condition(supplied.get(name), name)
            for name in condition_keys[route]
        }
        route_verified = all(item["status"] == "verified" for item in conditions.values())
        route_output[route] = {
            "feasibility": {
                "status": "verified" if route_verified else "unverified",
                "conditions": conditions,
                "rights": conditions["rights"],
                "production_capability": conditions.get(
                    "production_capability",
                    {"status": "not_applicable", "missing_reason": None},
                ),
                "required_conditions": list(ROUTE_REQUIREMENTS[route]),
                "automatic_selection": False,
            },
            "costs": {
                field.split(".", 1)[1]: ranges[field]
                for field in ROUTE_COST_FIELDS if field.startswith(route + ".")
            },
        }

    missing = [field for field, item in ranges.items() if item.get("status") == "missing"]
    confidences = [
        item["confidence"] for item in ranges.values()
        if item.get("confidence") in _CONFIDENCE_ORDER
    ]
    confidence = min(confidences, key=lambda value: _CONFIDENCE_ORDER[value]) if confidences else None
    calculation_blockers = [
        {"scenario": scenario, **blocker}
        for scenario in SCENARIOS
        for blocker in scenario_blockers[scenario]
    ]
    can_calculate = not calculation_blockers
    return {
        "schema": SCHEMA,
        "policy_version": POLICY_VERSION,
        "generated_at": as_of or date.today().isoformat(),
        "scope": deepcopy(target),
        "input_ranges": ranges,
        "scenarios": scenarios,
        "route_conditions": route_output,
        "readiness": {
            "status": "conditional_scenario_ready" if can_calculate else "partial",
            "scenario_count": len(SCENARIOS),
            "missing_inputs": missing,
            "calculation_blockers": calculation_blockers,
            "required_fields": sorted(required_fields),
            "confidence_floor": confidence,
            "can_calculate_npv": can_calculate,
            "calculation_mode": "conditional_scenario_only",
            "reason": (
                "All required market and route-cost coordinates are explicit numeric scenario inputs. "
                "This permits a conditional sensitivity calculation after both approvals; it does not "
                "verify source facts, route rights, manufacturing feasibility or a commercial decision."
                if can_calculate else
                "At least one required scenario coordinate is missing or not usable. Revenue, NPV and "
                "thresholds must remain blocked until the listed fields are supplied."
            ),
        },
        "limitations": [
            "Original factual source inputs are never modified or promoted.",
            "A clinical-trial enrollment or follow-up duration is not a Russian eligible cohort or patient treatment duration.",
            "A payer ceiling, foreign comparator or observed non-net price is not manufacturer net.",
            "Rights, site qualification and production capability remain separate route conditions.",
            "Stress-only coordinates are not empirical industry benchmarks; any resulting NPV is conditional sensitivity only.",
        ],
    }


"""Evidence-only bridge from a molecule dossier to the existing finance editor.

This module deliberately does not approve evidence, invent missing values, or
calculate NPV. It packages the already-built Russian cohort/market funnel and
the existing three fixed-exposure scenarios so the existing dossier editor,
scenario engine, route comparator and XLSX exporter can be used without asking
the user to prepare a JSON packet by hand.
"""
from copy import deepcopy
from datetime import date
import math


SCHEMA = "pharmaradar.commercial.auto_finance_intake.v1"
SCENARIOS = ("pessimistic", "base", "optimistic")
ROUTES = ("development", "licensing", "localization", "rights_acquisition")

_FACT_UNITS = {
    "eligible_patients": "patients_RU",
    "access_fraction": "fraction_of_eligible",
    "share_fraction": "fraction_of_accessible",
    "packs_per_treated_patient_year": "pack_equivalents_per_patient_52_weeks",
    "manufacturer_net_rub_per_pack": "RUB_per_pack_manufacturer_net",
    "registered_ceiling": "RUB_per_registered_pack_ex_vat",
    "manufacturer_revenue": "RUB_per_52_week_equivalent_year",
}

_ROUTE_CASHFLOW_INPUTS = {
    "development": (
        "clinical_development", "regulatory", "product_cogs",
        "commercialization", "working_capital", "tax",
    ),
    "licensing": (
        "license_upfront", "license_advance", "license_milestone", "royalty",
        "sales_revenue", "tax",
    ),
    "localization": (
        "technology_transfer_fee", "transfer_advance", "transfer_milestone",
        "manufacturing_service", "capex", "production_cogs",
        "manufacturing_revenue", "sales_revenue", "tax",
    ),
    "rights_acquisition": (
        "rights_acquisition", "acquisition_advance", "acquisition_milestone",
        "royalty", "product_cogs", "commercialization", "sales_revenue", "tax",
    ),
}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _same_text(left, right):
    return (
        isinstance(left, str) and isinstance(right, str)
        and " ".join(left.casefold().replace("ё", "е").split())
        == " ".join(right.casefold().replace("ё", "е").split())
    )


def _same_indication(left, right):
    """Compare indication labels without treating unrelated indications as aliases."""
    aliases = {
        "pah": "pulmonary arterial hypertension",
        "pulmonary arterial hypertension": "pulmonary arterial hypertension",
    }
    def canonical(value):
        if not isinstance(value, str):
            return None
        normalized = " ".join(value.casefold().replace("ё", "е").split())
        return aliases.get(normalized, normalized)
    return canonical(left) is not None and canonical(left) == canonical(right)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _missing(unit, reason, raw=None):
    raw = _mapping(raw)
    return {
        "value": None,
        "unit": unit,
        "status": "missing",
        "source": deepcopy(raw.get("source") or raw.get("steps")),
        "source_date": deepcopy(raw.get("source_date") or raw.get("date") or raw.get("observation_date")),
        "method": raw.get("method"),
        "assumption": raw.get("assumption"),
        "missing_reason": raw.get("reason") or raw.get("missing_reason") or reason,
    }


def _fact(raw, unit, reason):
    """Preserve a sourced fact or explicit scenario; reject unsupported numbers."""
    if not isinstance(raw, dict):
        return _missing(unit, reason)
    raw_unit = raw.get("unit")
    if raw_unit and unit and raw_unit != unit:
        return _missing(unit, "Incompatible unit: expected " + unit + ", received " + str(raw_unit), raw)

    status = raw.get("status")
    value = _number(raw.get("value"))
    low, high = _number(raw.get("low")), _number(raw.get("high"))
    source = deepcopy(raw.get("source") or raw.get("steps"))
    method = raw.get("method")
    assumption = raw.get("assumption")
    source_date = deepcopy(raw.get("source_date") or raw.get("date") or raw.get("observation_date"))

    if value is None:
        if low is not None and high is not None and low <= high and status in {
            "estimate_range", "scenario_range", "scenario",
        } and source is not None and (method or assumption):
            return {
                "value": None, "low": low, "high": high, "unit": unit,
                "status": "estimate_range" if status == "estimate_range" else status,
                "source": source, "source_date": source_date,
                "method": method, "assumption": assumption,
                "missing_reason": raw.get("reason") or raw.get("missing_reason"),
            }
        return _missing(unit, reason, raw)

    if status not in {
        "verified", "estimate", "derived_estimate", "scenario",
        "benchmark", "reference_only", "observed_not_net",
    }:
        return _missing(unit, "Numeric value has no supported evidence status", raw)
    if status in {"verified", "estimate", "derived_estimate", "benchmark", "reference_only", "observed_not_net"}:
        if source is None or not isinstance(method, str) or not method.strip():
            return _missing(unit, "Source and method are required for a non-scenario value", raw)
    if status == "scenario" and (not isinstance(assumption, str) or not assumption.strip()):
        return _missing(unit, "Explicit scenario assumption is required", raw)

    return {
        "value": value, "unit": unit, "status": status,
        "source": source, "source_date": source_date,
        "method": method, "assumption": assumption,
        "missing_reason": raw.get("reason") or raw.get("missing_reason"),
    }


def _walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _selected_row(draft, indication, nct):
    if not isinstance(draft, dict) or draft.get("schema") != "pharmaradar.commercial.molecule_dossier.v1":
        raise ValueError("Expected a molecule dossier from the existing commercial search")
    if draft.get("status") != "preliminary_not_approved":
        raise ValueError("Only a preliminary, non-approved molecule dossier can seed auto-finance intake")
    if draft.get("selection_source") != "user_query":
        raise ValueError("Auto-finance intake requires a user-selected molecule")
    if not isinstance(indication, str) or not indication.strip():
        raise ValueError("A selected indication is required")
    if not isinstance(nct, str) or not nct.strip():
        raise ValueError("A selected ClinicalTrials.gov NCT is required for clinical-scope review")
    rows = [
        row for row in draft.get("indication_dossiers", [])
        if isinstance(row, dict)
        and row.get("indication") == indication
        and row.get("anchor_nct") == nct
    ]
    if len(rows) != 1:
        raise ValueError("The selected indication/NCT must match exactly one collected dossier row")
    row = rows[0]
    if row.get("error"):
        raise ValueError("The selected indication dossier contains a source-collection error")
    return row


def _protocol_verified(protocol):
    protocol = _mapping(protocol)
    return (
        protocol.get("status") == "verified"
        and not protocol.get("missing_criteria")
        and not protocol.get("mismatches")
    )


def _scenario_rows(contract):
    source = contract.get("revenue_scenarios")
    by_name = {
        row.get("scenario_id"): row
        for row in source or []
        if isinstance(row, dict) and row.get("scenario_id") in SCENARIOS
    }
    output = {}
    for name in SCENARIOS:
        raw = _mapping(by_name.get(name))
        inputs = _mapping(raw.get("inputs"))
        output[name] = {
            "scenario_id": name,
            "inputs": {
                "eligible_patients": _fact(inputs.get("eligible_patients"), _FACT_UNITS["eligible_patients"],
                    "No source-defined Russian eligible cohort compatible with the trial criteria."),
                "access_fraction": _fact(inputs.get("access_fraction"), _FACT_UNITS["access_fraction"],
                    "No compatible access transition for the same eligible population."),
                "share_fraction": _fact(inputs.get("share_fraction"), _FACT_UNITS["share_fraction"],
                    "No compatible prescribing-share denominator."),
                "packs_per_treated_patient_year": _fact(inputs.get("packs_per_treated_patient_year"),
                    _FACT_UNITS["packs_per_treated_patient_year"], "No exact regimen/pack exposure coefficient."),
                "net_rub_per_pack": _fact(inputs.get("net_rub_per_pack"),
                    _FACT_UNITS["manufacturer_net_rub_per_pack"],
                    "No justified manufacturer-net price scenario for the exact target presentation."),
            },
            "manufacturer_revenue": _fact(raw.get("manufacturer_revenue"),
                _FACT_UNITS["manufacturer_revenue"],
                "Scenario revenue remains null until all five source/assumption inputs are available."),
            "blocked_by": list(raw.get("blocked_by") or []),
            "first_blocked_stage": raw.get("first_blocked_stage"),
            "assumptions": deepcopy(raw.get("assumptions") or {}),
            "usable_in_financial_model": False,
            "limitation": "Fixed 52-week-equivalent revenue sensitivity only; not a multi-year patient forecast or NPV.",
        }
    return output


def _scenario_range_stress_inputs(scenario_rows):
    """Keep the existing sensitivity coordinates explicitly separate from evidence."""
    from .scenario_ranges import FIELD_UNITS
    from .auto_route_draft import GRID

    output = {}

    def add(field, values, method, assumption, source_records=None):
        numbers = [_number(value) for value in values]
        if len(numbers) != 3 or any(value is None or value < 0 for value in numbers):
            return
        low, high = min(numbers), max(numbers)
        base = numbers[1]
        if not low <= base <= high:
            return
        source_records = [record for record in (source_records or []) if isinstance(record, dict)]
        sources = [deepcopy(record.get("source")) for record in source_records if record.get("source") is not None]
        dates = [deepcopy(record.get("source_date")) for record in source_records if record.get("source_date") is not None]
        output[field] = {
            "low": low, "base": base, "high": high,
            "unit": FIELD_UNITS[field], "status": "scenario_range",
            "source": sources or None, "source_date": dates or None,
            "source_statuses": [record.get("status") for record in source_records],
            "source_methods": [record.get("method") for record in source_records],
            "source_assumptions": [record.get("assumption") for record in source_records],
            "method": method, "assumption": assumption,
        }

    # Existing contract scenarios take precedence over the generic stress grid,
    # but remain stress-only unless an exact/analogue/benchmark source wins first.
    scenario_fields = {
        "eligible_patients": "eligible_patients",
        "access_fraction": "access_fraction",
        "share_fraction": "share_fraction",
        "packs_per_treated_patient_year": "packs_per_treated_patient_year",
        "manufacturer_net_rub_per_pack": "net_rub_per_pack",
    }
    for field, source_field in scenario_fields.items():
        records = [
            _mapping(_mapping(scenario_rows.get(name)).get("inputs")).get(source_field)
            for name in SCENARIOS
        ]
        if all(
            isinstance(record, dict)
            and record.get("status") == "scenario"
            and _number(record.get("value")) is not None
            and isinstance(record.get("method"), str) and record.get("method").strip()
            and isinstance(record.get("assumption"), str) and record.get("assumption").strip()
            for record in records
        ):
            add(
                field, [record["value"] for record in records],
                "Existing pessimistic/base/optimistic dossier scenario inputs; not an observed fact.",
                "Retained as an explicit scenario-only range. " + " ".join(
                    dict.fromkeys(str(record.get("assumption")) for record in records)
                ),
                source_records=records,
            )

    grid_fields = {
        "eligible_patients": ("existing_eligible", "Explicit model-population stress coordinate; not a Russian eligible-patient estimate or trial enrollment."),
        "new_eligible_annual": ("new_eligible_annual", "Explicit annual new-eligible cohort stress coordinate; not measured incidence."),
        "eligible_episodes_annual": ("eligible_episodes_annual", "Explicit annual eligible-episode stress coordinate; not an observed episode count."),
        "eligible_due_annual": ("eligible_due_annual", "Explicit annual eligible-course stress coordinate; not an observed prevention cohort."),
        "units_per_course": ("units_per_month", "Explicit model dispensing units per episode/course; not a verified pack regimen."),
        "monthly_discontinuation_fraction": ("monthly_discontinuation_fraction", "Explicit monthly discontinuation stress coordinate; not an observed persistence rate."),
        "manufacturer_net_rub_per_pack": ("net_price_per_unit", "Explicit price sensitivity; not an observed or contracted manufacturer-net price."),
        "access_fraction": ("access_fraction", "Conditional access sensitivity; not a measured access rate."),
        "share_fraction": ("share_fraction", "Conditional prescribing-share sensitivity; not a measured market share."),
        "duration_months": ("duration_months", "Accounting sensitivity only; not patient-level treatment duration."),
        "packs_per_treated_patient_year": ("units_per_month", "One model dispensing unit per month × 12; not a verified SKU/regimen."),
        "variable_cost_per_unit": ("variable_cost_per_unit", "Per-unit COGS stress only; not a sourced SKU cost or manufacturing quote."),
        "regulatory": ("regulatory", "Regulatory cost stress only; not an approved budget."),
        "royalty_fraction": ("royalty_fraction", "Hypothetical royalty sensitivity; not a market quote or contract term."),
        "fixed_annual_cost": ("fixed_annual_cost", "Hypothetical annual operating-cost sensitivity; not an approved budget."),
        "development.clinical_development": ("clinical_development", "Development cost stress only; not an approved budget."),
        "development.regulatory": ("regulatory", "Regulatory cost stress only; not an approved budget."),
        "development.product_cogs": ("variable_cost_per_unit", "Development-route product COGS stress only; not a sourced SKU cost."),
        "development.commercialization": ("fixed_annual_cost", "Annual commercialization stress only; not an approved budget."),
        "licensing.license_upfront": ("license_upfront", "Hypothetical license upfront; not a quote or contract term."),
        "licensing.license_milestone": ("license_milestone", "Hypothetical license milestone; not a quote or contract term."),
        "licensing.royalty": ("royalty_fraction", "Hypothetical licensing royalty; not a market quote or contract term."),
        "localization.technology_transfer_fee": ("technology_transfer_fee", "Technology-transfer stress only; not a quote or contract term."),
        "localization.capex": ("partner_capex", "Localization capex stress only; not an engineering estimate."),
        "localization.manufacturing_service": ("manufacturing_service_per_unit", "Per-unit manufacturing-service fee stress only; not a supplier quote."),
        "localization.production_cogs": ("partner_production_cost_per_unit", "Partner production COGS stress only; not a validated production estimate."),
        "rights_acquisition.rights_acquisition": ("rights_acquisition", "Acquisition-cost stress only; not a seller quote or valuation."),
        "rights_acquisition.acquisition_milestone": ("acquisition_milestone", "Acquisition milestone stress only; not a quote or contract term."),
        "rights_acquisition.royalty": ("royalty_fraction", "Hypothetical acquisition royalty; not a market quote or contract term."),
        "rights_acquisition.product_cogs": ("variable_cost_per_unit", "Rights-acquisition product COGS stress only; not a sourced SKU cost."),
        "rights_acquisition.commercialization": ("fixed_annual_cost", "Annual commercialization stress only; not an approved budget."),
    }
    for field, (grid_key, assumption) in grid_fields.items():
        if field in output or grid_key not in GRID:
            continue
        values = GRID[grid_key]
        if grid_key == "units_per_month" and field == "packs_per_treated_patient_year":
            values = tuple(value * 12 for value in values)
        add(
            field, values,
            "Versioned conditional stress grid v1; coordinates are sensitivity inputs, not empirical benchmarks.",
            assumption,
        )
    return output


def _build_scenario_ranges(draft, indication, nct, cohort_scope, protocol, contract,
                           actual, scenario_rows, potential, *, as_of=None):
    """Attach the helper contract without promoting source facts or route feasibility."""
    from .scenario_ranges import FIELD_UNITS, build_scenario_ranges

    scope = deepcopy(cohort_scope)
    scope.update(
        molecule=draft.get("molecule") or draft.get("query"),
        indication=indication,
        nct=nct,
        territory=scope.get("territory") or "RU",
        protocol_applicability=deepcopy(protocol),
    )
    contract_scope = _mapping(contract.get("scope"))
    direct = {}
    for field in FIELD_UNITS:
        raw = actual.get(field)
        if isinstance(raw, dict):
            record = deepcopy(raw)
            if field == "eligible_patients" and not isinstance(record.get("scope"), dict) and cohort_scope:
                # The cohort estimate is scoped by its own denominator/protocol
                # record, not by the broader revenue-contract scope.
                record["scope"] = deepcopy(cohort_scope)
                record["scope"]["protocol_applicability"] = deepcopy(protocol)
            elif not isinstance(record.get("scope"), dict) and contract_scope:
                record["scope"] = deepcopy(contract_scope)
            direct[field] = record
    for source_name in ("actual_route_costs", "route_costs"):
        for field, raw in _mapping(contract.get(source_name)).items():
            if field in FIELD_UNITS and isinstance(raw, dict):
                direct[field] = deepcopy(raw)

    analog = _mapping(
        contract.get("scenario_range_analog_inputs")
        or contract.get("analog_inputs")
        or potential.get("scenario_range_analog_inputs")
    )
    benchmark = _mapping(
        contract.get("scenario_range_benchmark_inputs")
        or contract.get("benchmark_inputs")
        or contract.get("broad_benchmarks")
    )
    for field, raw in _mapping(contract.get("benchmarks")).items():
        if field in FIELD_UNITS:
            benchmark.setdefault(field, deepcopy(raw))

    route_conditions = _mapping(
        contract.get("route_conditions") or potential.get("route_conditions")
    )
    suggested_kind = _mapping(
        _mapping(scenario_rows.get("base")).get("patient_forecast_input_suggestions")
    ).get("suggested_demand_kind") or "chronic"
    scope["demand_kind"] = suggested_kind
    return build_scenario_ranges(
        scope,
        direct,
        analog_inputs=analog,
        benchmark_inputs=benchmark,
        stress_inputs=_scenario_range_stress_inputs(scenario_rows),
        route_conditions=route_conditions,
        as_of=as_of,
    )


def _scenario_input_suggestions(scenario, suggested_kind):
    source = _mapping(scenario.get("inputs"))
    eligible = deepcopy(source.get("eligible_patients") or _missing(
        "patients", "No reviewed source-defined eligible population."
    ))
    if eligible.get("unit") == "patients_RU":
        eligible["unit"] = "patients"

    packs = _mapping(source.get("packs_per_treated_patient_year"))
    pack_value = _number(packs.get("value"))
    if pack_value is None:
        units_per_month = _missing("packs_per_active_patient_month",
            "No exact pack coefficient that can be divided into monthly dispensing units.")
    else:
        units_per_month = {
            "value": pack_value / 12,
            "unit": "packs_per_active_patient_month",
            "status": "scenario",
            "source": deepcopy(packs.get("source")),
            "source_date": deepcopy(packs.get("source_date")),
            "method": "52-week pack equivalents divided by 12 months.",
            "assumption": "Constant monthly dispensing; no intra-year seasonality. Expert confirmation required.",
        }

    price = deepcopy(source.get("net_rub_per_pack") or _missing(
        "RUB_per_pack", "No justified manufacturer-net price per pack."
    ))
    if price.get("unit") == "RUB_per_pack_manufacturer_net":
        price["unit"] = "RUB_per_pack"

    if suggested_kind == "chronic":
        existing = eligible
    else:
        existing = _missing("patients", "No compatible prevalent-patient stock for the selected demand model.")

    missing = []
    inputs = {
        "base_year": _missing("year", "Select and approve the first forecast year."),
        "horizon_years": _missing("years", "Select and approve the forecast horizon."),
        "existing_eligible": existing,
        "new_eligible_annual": _missing("patients_per_year",
            "No source-backed annual new-start cohort; do not infer incidence from prevalence."),
        "access_fraction": deepcopy(source.get("access_fraction") or _missing(
            "fraction", "No scenario access input."
        )),
        "share_fraction": deepcopy(source.get("share_fraction") or _missing(
            "fraction", "No scenario prescribing-share input."
        )),
        "units_per_month": units_per_month,
        "duration_months": _missing("months", "Patient-level treatment duration is not established by a 52-week exposure equivalent."),
        "monthly_discontinuation_fraction": _missing("fraction", "No source-backed monthly discontinuation assumption."),
        "net_price_per_unit": price,
        "variable_cost_per_unit": _missing("RUB_per_pack", "No reviewed COGS per dispensing pack."),
        "royalty_fraction": _missing("fraction", "No reviewed royalty rate."),
        "fixed_annual_cost": _missing("RUB_per_year", "No reviewed fixed annual cost."),
    }
    for field, fact in inputs.items():
        if not isinstance(fact, dict) or fact.get("value") is None:
            missing.append(field)
    return {
        "suggested_demand_kind": suggested_kind,
        "inputs": inputs,
        "missing_inputs": missing,
        "usable_in_financial_model": False,
        "limitation": "Prefill suggestions only. The demand model, annual inflow, duration and owner costs require explicit review before the existing patient_forecast engine can run.",
    }


def _foreign_reference_band(foreign):
    observations = []
    for row in _mapping(foreign).get("observations", []) or []:
        if not isinstance(row, dict):
            continue
        fact = _mapping(row.get("rub_per_comparable_exposure"))
        value = _number(fact.get("value"))
        if value is not None and fact.get("status") == "reference_only":
            observations.append({
                "value": value,
                "unit": fact.get("unit") or "RUB_per_comparable_exposure",
                "source": deepcopy(fact.get("source")),
                "source_date": deepcopy(fact.get("source_date")),
                "method": fact.get("method"),
                "comparator_inn": row.get("comparator_inn"),
                "basis": row.get("basis"),
                "country": row.get("country"),
                "price_tier": row.get("price_tier"),
                "status": "reference_only",
            })
    if not observations:
        return {
            "low": None, "high": None, "unit": "RUB_per_comparable_exposure",
            "status": "missing",
            "missing_reason": "No dated, cohort- and regimen-compatible foreign price reference with explicit FX.",
            "observations": [],
        }
    values = [item["value"] for item in observations]
    return {
        "low": min(values), "high": max(values),
        "unit": "RUB_per_comparable_exposure", "status": "reference_only",
        "observations": observations,
        "method": "Observed foreign pack price × packs per comparable exposure × dated explicit FX.",
        "limitation": "Comparator reference only; not a Russian price or manufacturer net.",
    }


def _russian_reference_bands(source_market):
    bands = []
    for row in _walk(source_market):
        if row.get("status") != "reference_payer_cost_range":
            continue
        low, high = _number(row.get("low_rub")), _number(row.get("high_rub"))
        if low is None or high is None or low > high:
            continue
        bands.append({
            "low": low, "high": high,
            "unit": row.get("unit") or "RUB_per_52_week_equivalent",
            "status": "reference_only",
            "scope": row.get("scope"),
            "source": deepcopy(row.get("observations")),
            "low_fact": {
                "value": low, "unit": row.get("unit") or "RUB_per_52_week_equivalent",
                "status": "reference_only", "source": deepcopy(row.get("observations")),
                "method": row.get("method"), "assumption": row.get("limitations"),
            },
            "high_fact": {
                "value": high, "unit": row.get("unit") or "RUB_per_52_week_equivalent",
                "status": "reference_only", "source": deepcopy(row.get("observations")),
                "method": row.get("method"), "assumption": row.get("limitations"),
            },
            "method": row.get("method"),
            "limitations": row.get("limitations"),
        })
    return bands


def _price_range(net_price, scenario_rows, registered_ceiling):
    if net_price.get("value") is not None and net_price.get("status") in {"verified", "estimate"}:
        value = net_price["value"]
        return {
            "low": value, "base": value, "high": value,
            "unit": _FACT_UNITS["manufacturer_net_rub_per_pack"],
            "status": net_price["status"], "source": deepcopy(net_price.get("source")),
            "source_date": deepcopy(net_price.get("source_date")),
            "method": net_price.get("method"),
            "assumption": net_price.get("assumption"),
            "low_fact": deepcopy(net_price), "base_fact": deepcopy(net_price), "high_fact": deepcopy(net_price),
        }
    prices = [
        scenario_rows[name]["inputs"]["net_rub_per_pack"]
        for name in SCENARIOS
    ]
    if all(item.get("value") is not None and item.get("status") == "scenario"
           for item in prices):
        basis = [scenario_rows[name].get("assumptions", {}).get("price") for name in SCENARIOS]
        return {
            "low": prices[0]["value"], "base": prices[1]["value"], "high": prices[2]["value"],
            "unit": _FACT_UNITS["manufacturer_net_rub_per_pack"],
            "status": "scenario_only",
            "source": deepcopy(registered_ceiling.get("source") or [item.get("source") for item in prices]),
            "source_date": deepcopy(registered_ceiling.get("source_date")),
            "method": next((item.get("method") for item in prices if item.get("method")), None),
            "assumption": next((item for item in basis if item), None)
                or "Scenario-only net realization; not an observed manufacturer net price.",
            "limitation": "Do not present this scenario band as an observed Russian net price.",
            "low_fact": deepcopy(prices[0]), "base_fact": deepcopy(prices[1]), "high_fact": deepcopy(prices[2]),
        }
    return {
        "low": None, "base": None, "high": None,
        "unit": _FACT_UNITS["manufacturer_net_rub_per_pack"],
        "status": "missing", "source": None, "source_date": None, "method": None,
        "assumption": None,
        "low_fact": _missing(_FACT_UNITS["manufacturer_net_rub_per_pack"], "No justified lower net-price bound."),
        "base_fact": _missing(_FACT_UNITS["manufacturer_net_rub_per_pack"], "No justified base net-price value."),
        "high_fact": _missing(_FACT_UNITS["manufacturer_net_rub_per_pack"], "No justified upper net-price bound."),
        "missing_reason": (
            "No exact Russian manufacturer-net observation or justified scenario range. "
            "Buyer contract prices, registered ceilings and foreign comparator prices remain reference-only."
        ),
    }


def build_auto_finance_intake(draft, indication, nct, *, as_of=None):
    """Build a traceable, non-approved financial intake from an existing molecule dossier."""
    row = _selected_row(draft, indication, nct)
    potential = _mapping(row.get("preliminary_potential"))
    funnel = _mapping(potential.get("indication_funnel"))
    cohort = _mapping(funnel.get("cohort_estimate"))
    protocol = _mapping(cohort.get("protocol_applicability"))
    cohort_scope = _mapping(cohort.get("scope"))
    contract = _mapping(potential.get("revenue_contract"))
    # Older or partially collected dossiers must remain reviewable; a missing
    # revenue contract produces missing inputs, never an invented fact.
    contract_scope = _mapping(contract.get("scope"))
    contract_indication = contract_scope.get("indication")
    if contract_indication is not None and not _same_indication(contract_indication, indication):
        raise ValueError(
            "Revenue contract indication does not match the selected indication "
            + "(contract=" + repr(contract_indication) + "; selected=" + repr(indication) + ")"
        )

    scope_ok = (
        str(cohort_scope.get("territory") or "").upper() == "RU"
        and _same_indication(cohort_scope.get("indication"), indication)
    )
    protocol_ok = _protocol_verified(protocol)
    actual = _mapping(contract.get("actual_estimate"))
    benchmarks = _mapping(contract.get("benchmarks"))
    eligible_raw = actual.get("eligible_patients")
    if not scope_ok or not protocol_ok:
        eligible = _missing(
            _FACT_UNITS["eligible_patients"],
            "Russian population scope and full trial-criteria applicability are not both verified.",
            eligible_raw,
        )
    else:
        eligible = _fact(
            eligible_raw, _FACT_UNITS["eligible_patients"],
            "No source-defined current Russian eligible cohort compatible with the trial criteria.",
        )

    facts = {
        "eligible_patients": eligible,
        "access_fraction": _fact(actual.get("access_fraction"), _FACT_UNITS["access_fraction"],
            "No dated access estimate for the same eligible Russian population."),
        "share_fraction": _fact(actual.get("share_fraction"), _FACT_UNITS["share_fraction"],
            "No dated prescribing share with an explicit accessible-population denominator."),
        "packs_per_treated_patient_year": _fact(
            actual.get("packs_per_treated_patient_year"),
            _FACT_UNITS["packs_per_treated_patient_year"],
            "No exact regimen and pack coefficient for the selected clinical scope.",
        ),
        "manufacturer_net_rub_per_pack": _fact(
            actual.get("manufacturer_net_rub_per_pack"),
            _FACT_UNITS["manufacturer_net_rub_per_pack"],
            "No source-backed manufacturer-net price for the exact target presentation.",
        ),
    }
    ceiling = _fact(
        benchmarks.get("registered_ceiling"), _FACT_UNITS["registered_ceiling"],
        "No exact registered ceiling for the target presentation.",
    )
    scenario_rows = _scenario_rows(contract)
    scoped_market = _mapping(funnel.get("scoped_market_funnel"))
    suggested_kind = (
        "chronic"
        if scope_ok and protocol_ok
        and cohort_scope.get("metric") == "eligible_prevalent_patients"
        and scoped_market.get("basis") == "52_week_equivalents"
        else None
    )
    for scenario_name in SCENARIOS:
        scenario_rows[scenario_name]["patient_forecast_input_suggestions"] = _scenario_input_suggestions(
            scenario_rows[scenario_name], suggested_kind
        )
    price_range = _price_range(facts["manufacturer_net_rub_per_pack"], scenario_rows, ceiling)

    foreign = _mapping(funnel.get("foreign_price_references"))
    prices = _mapping(funnel.get("prices"))
    source_market = _mapping(potential.get("source_market_evidence"))
    russian_bands = _russian_reference_bands(source_market)
    foreign_band = _foreign_reference_band(foreign)
    comparator = _mapping(prices.get("comparator"))
    russian_analogs = deepcopy(comparator.get("observations") or [])
    scenario_count = sum(
        scenario_rows[name]["manufacturer_revenue"].get("value") is not None
        for name in SCENARIOS
    )

    missing = []
    for field, fact in facts.items():
        if fact.get("value") is None:
            missing.append(field)
    if not scope_ok:
        missing.append("cohort_scope_RU_indication")
    if not protocol_ok:
        missing.append("protocol_applicability")
    if scenario_count != len(SCENARIOS):
        missing.append("complete_pessimistic_base_optimistic_revenue_scenarios")
    for field in scenario_rows["base"]["patient_forecast_input_suggestions"]["missing_inputs"]:
        missing.append("patient_forecast." + field)
    missing.extend([
        "expert_selected_demand_kind",
        "multi_year_base_year_and_horizon",
        "owner_specific_route_cashflow_ledgers",
        "route_rights_and_contract_evidence",
        "both_current_expert_approvals",
    ])

    try:
        from .dossier import ROUTE_REQUIREMENTS
        route_evidence = {route: list(ROUTE_REQUIREMENTS[route]) for route in ROUTES}
    except (ImportError, KeyError):
        route_evidence = {
            "development": ["clinical_benefit", "freedom_to_operate", "development_budget", "development_capability"],
            "licensing": ["clinical_benefit", "territorial_rights", "license_terms", "freedom_to_operate"],
            "localization": ["clinical_benefit", "manufacturing_rights", "site_qualification",
                "transfer_requirements", "contract_terms", "territorial_rights", "freedom_to_operate"],
            "rights_acquisition": ["clinical_benefit", "territorial_rights", "acquisition_terms", "freedom_to_operate"],
        }

    if "eligible_patients" in missing or "protocol_applicability" in missing:
        action = "defer_until_ru_eligible_cohort_and_protocol_match"
        action_text = "Отложить финансовое сравнение до подтверждения подходящей когорты РФ и соответствия критериям исследования."
    elif facts["manufacturer_net_rub_per_pack"].get("value") is None and price_range.get("status") == "scenario_only":
        action = "review_reference_price_range_and_collect_net_price"
        action_text = "Проверить сценарный ценовой диапазон по российским и зарубежным ориентирам и отдельно получить цену нетто производителя."
    elif price_range.get("status") == "missing":
        action = "collect_applicable_price_anchors"
        action_text = "Собрать сопоставимые российские аналоги и зарубежные ценовые наблюдения; не подменять ими цену нетто."
    elif scenario_count < len(SCENARIOS):
        action = "complete_three_scenario_inputs"
        action_text = "Закрыть отсутствующие входы пессимистичного, базового и оптимистичного сценариев."
    else:
        action = "review_route_terms_and_owner_cashflows"
        action_text = "Передать три сценария на экспертную проверку и заполнить денежные потоки владельцев по каждому маршруту."

    scenario_ranges = _build_scenario_ranges(
        draft, indication, nct, cohort_scope, protocol, contract, actual,
        scenario_rows, potential, as_of=as_of,
    )
    generated = as_of or date.today().isoformat()
    return {
        "schema": SCHEMA,
        "status": "scenario_ready_for_review" if scenario_count == 3 else "partial",
        "generated_at": generated,
        "scope": {
            "molecule": draft.get("molecule") or draft.get("query"),
            "indication": indication,
            "nct": nct,
            "territory": "RU",
            "cohort_scope": deepcopy(cohort_scope),
            "contract_scope": deepcopy(contract_scope),
            "protocol_applicability": deepcopy(protocol),
        },
        "population_context": {
            "scope": deepcopy(cohort_scope),
            "eligible_estimate_reference": _fact(
                cohort.get("eligible_estimate"), _FACT_UNITS["eligible_patients"],
                "No source-defined eligible treatment cohort.",
            ),
            "protocol_applicability": deepcopy(protocol),
            "reference_observations": deepcopy(
                cohort.get("population_reference_observations")
                or cohort.get("reference_observations")
                or cohort.get("official_statistics")
                or []
            ),
            "denominator_chain": deepcopy(cohort.get("denominator_chain") or []),
            "historical_estimates": deepcopy(cohort.get("historical_estimates") or []),
            "limitation": "Disease prevalence, first-diagnosis incidence, denominators and historical scenarios are context only; none is promoted to eligible treated patients without exact protocol and population matching.",
        },
        "source_inputs": facts,
        "source_availability": {
            "global_literature": deepcopy(
                draft.get("global_literature") or {"status": "not_supplied"}
            ),
            "global_literature_detail": deepcopy(draft.get("global_literature_detail") or {}),
            "cohort": {
                "status": cohort.get("status") or "not_supplied",
                "scope_status": "verified" if scope_ok else "unverified",
                "eligible_patients": deepcopy(facts["eligible_patients"]),
                "protocol_applicability": deepcopy(protocol),
            },
            "registration": deepcopy(
                draft.get("registration") or contract.get("registration")
                or potential.get("registration")
                or {"status": "not_supplied", "missing_reason": "No registration-status evidence was supplied."}
            ),
            "access": deepcopy(facts["access_fraction"]),
            "regimen": deepcopy(facts["packs_per_treated_patient_year"]),
            "price": deepcopy(facts["manufacturer_net_rub_per_pack"]),
        },
        "price_context": {
            "manufacturer_net_price_range": price_range,
            "exact_registered_ceiling": ceiling,
            "russian_payer_reference_bands": russian_bands,
            "russian_analog_references": russian_analogs,
            "foreign_comparator_reference_band": foreign_band,
            "foreign_price_reference_status": foreign.get("status") or "not_supplied",
            "limitation": (
                "Only a source-backed manufacturer-net observation or an explicitly labelled scenario can enter "
                "the finance model. Registered ceilings, buyer contract prices and foreign comparator prices "
                "are retained as references and are not silently converted to manufacturer net."
            ),
        },
        "scenarios": scenario_rows,
        "scenario_ranges": scenario_ranges,
        "scenario_basis": deepcopy(contract.get("scenario_assumptions") or {}),
        "multi_year_forecast": {
            "status": "draft_input_mapping" if suggested_kind else "needs_demand_model_selection",
            "demand_kind": None,
            "suggested_demand_kind": suggested_kind,
            "base_year": None,
            "horizon_years": None,
            "missing_inputs": [
                "expert-selected demand model",
                "base year and forecast horizon",
                "annual eligible cohort inflow or annual episodes/courses",
                "reviewed treatment duration and monthly discontinuation",
                "multi-year access and prescribing-share profiles",
                "manufacturer net price per exact treatment unit",
                "COGS, royalties and fixed annual costs",
            ],
            "scenario_input_suggestions": {
                name: scenario_rows[name]["patient_forecast_input_suggestions"]
                for name in SCENARIOS
            },
            "note": "The existing patient_forecast engine is the only multi-year calculator; the suggestions are incomplete and do not substitute fixed 52-week revenue for that forecast.",
        },
        "route_readiness": {
            route: {
                "status": "not_modelled",
                "required_evidence": route_evidence[route],
                "required_cashflow_categories": list(_ROUTE_CASHFLOW_INPUTS[route]),
                "terms_to_capture": [
                    "payer and payee",
                    "currency and payment year/date",
                    "upfront or advance amount and whether recoupable",
                    "milestone trigger, amount and conditional probability",
                    "royalty base, rate, cap/floor and payment period",
                    "COGS, transfer price, manufacturing margin and tax treatment",
                ],
                "missing_reason": "Route-specific rights, costs and contractual terms have not been independently reviewed.",
            }
            for route in ROUTES
        },
        "financial_readiness": {
            "status": "blocked" if missing else "requires_expert_review",
            "missing_inputs": sorted(set(missing)),
            "scenario_revenue_count": scenario_count,
            "scenario_revenue_is_npv": False,
            "can_calculate_npv": False,
            "reason": "Both expert approvals and complete owner-specific route cash flows are required before NPV.",
        },
        "approval_gates": {
            "identity": {"status": "pending", "required": True},
            "commercial": {"status": "pending", "required": True},
        },
        "npv": {
            "status": "not_calculated", "expected_npv": None,
            "probability_positive_npv": None, "npv_p10": None, "npv_p50": None, "npv_p90": None,
            "probabilistic_model_status": "insufficient",
            "reason": "No approved multi-year patient forecast and no complete route cash-flow ledger.",
        },
        "no_project_baseline": {
            "status": "not_calculated", "expected_npv": None,
            "reason": "No explicit reviewed incremental no-project obligations baseline was supplied.",
        },
        "decision": {
            "action": action,
            "action_text": action_text,
            "action_fact": {
                "value": action_text, "unit": "next_action", "status": "decision",
                "source": None, "source_date": generated,
                "method": "Readiness rules over the source-scoped cohort, market and route inputs.",
                "assumption": "Preliminary action only; no route is ranked before the approved route-comparison engine runs.",
            },
            "first_route_to_study": None,
            "first_route_to_study_fact": {
                "value": None, "unit": "route", "status": "not_calculated",
                "missing_reason": "No approved and comparable route cash-flow ledgers.",
            },
            "route_priority_status": "not_comparable",
            "priority_status": "not_comparable",
            "reconsider_if": [
                "A current Russian eligible cohort is matched to the trial's age, stage, severity and treatment line.",
                "Access and prescribing share use the same population denominators and period.",
                "An exact regimen/pack and manufacturer-net price or justified scenario price range is reviewed.",
                "COGS, transfer, advances, milestones, royalties, discount rates and event probabilities are entered per owner.",
            ],
            "reconsider_if_fact": {
                "value": "; ".join([
                    "A current Russian eligible cohort is matched to the trial's age, stage, severity and treatment line.",
                    "Access and prescribing share use the same population denominators and period.",
                    "An exact regimen/pack and manufacturer-net price or justified scenario price range is reviewed.",
                    "COGS, transfer, advances, milestones, royalties, discount rates and event probabilities are entered per owner.",
                ]),
                "unit": "decision_conditions", "status": "decision_conditions",
                "method": "Explicit conditions that reopen the decision.",
            },
            "note": "No route is recommended by this intake. The existing route-comparison engine assigns study priority only after both approvals and comparable route ledgers.",
        },
        "generated_from": {
            "source_contract_schema": contract.get("schema"),
            "cohort_estimate_status": cohort.get("status"),
            "scoped_market_status": _mapping(funnel.get("scoped_market_funnel")).get("status"),
            "foreign_price_reference_status": foreign.get("status"),
            "source_market_evidence_status": source_market.get("status"),
            "global_literature_status": _mapping(draft.get("global_literature")).get("status") or "not_supplied",
            "global_literature_error": _mapping(draft.get("global_literature")).get("error"),
            "global_literature_recovery_error": _mapping(draft.get("global_literature")).get("recovery_error"),
            "global_literature_source_outcome": _mapping(draft.get("global_literature_detail")).get("source_outcome"),
            "global_literature_recovery_source_outcome": _mapping(draft.get("global_literature_detail")).get("recovery_source_outcome"),
        },
        "limitations": [
            "The fixed 52-week revenue scenarios are not a multi-year patient forecast.",
            "Unknown or out-of-scope values remain null.",
            "No automatic expert approval, route selection, NPV, probability or quantile is produced.",
        ],
    }


def forecast_prefill(intake, scenario_name):
    """Normalize the selected preliminary scenario for the existing forecast editor.

    No route or owner cost is inferred. Original observations remain in the
    intake; all transferred values are explicitly pending scenario assumptions.
    A 52-week exposure is not an observed duration or annual incidence.
    """
    if scenario_name not in SCENARIOS:
        raise ValueError("Unknown finance scenario")
    scenario = _mapping(_mapping(intake.get("scenarios")).get(scenario_name))
    suggestions = _mapping(scenario.get("patient_forecast_input_suggestions"))
    source = _mapping(suggestions.get("inputs"))
    kind = suggestions.get("suggested_demand_kind")
    effective_kind = kind or "chronic"
    fields = ("access_fraction", "share_fraction")
    if effective_kind in ("chronic", "staged", "one_time"):
        fields += ("existing_eligible", "new_eligible_annual")
    elif effective_kind == "acute":
        fields += ("eligible_episodes_annual",)
    elif effective_kind == "prevention":
        fields += ("eligible_due_annual",)
    if effective_kind in ("chronic", "staged"):
        fields += ("units_per_month", "duration_months", "monthly_discontinuation_fraction", "net_price_per_unit")
    else:
        fields += ("units_per_month", "net_price_per_unit")
    output = {}

    # Explicit stress coordinates may enter a conditional sensitivity forecast
    # only when the range helper marks that exact scenario coordinate usable.
    # They remain scenario-only and never change source_inputs.
    range_scenario = _mapping(_mapping(intake.get("scenario_ranges")).get("scenarios"))
    range_inputs = _mapping(_mapping(range_scenario.get(scenario_name)).get("inputs"))
    range_fields = {
        "existing_eligible": ("eligible_patients", "patients"),
        "new_eligible_annual": ("new_eligible_annual", "patients_per_year"),
        "eligible_episodes_annual": ("eligible_episodes_annual", "episodes_per_year"),
        "eligible_due_annual": ("eligible_due_annual", "courses_per_year"),
        "access_fraction": ("access_fraction", "fraction"),
        "share_fraction": ("share_fraction", "fraction"),
        "units_per_month": (
            ("packs_per_treated_patient_year" if effective_kind in ("chronic", "staged") else "units_per_course"),
            ("packs_per_active_patient_month" if effective_kind in ("chronic", "staged") else "packs_per_course"),
        ),
        "duration_months": ("duration_months", "months"),
        "monthly_discontinuation_fraction": ("monthly_discontinuation_fraction", "fraction"),
        "net_price_per_unit": ("manufacturer_net_rub_per_pack", "RUB_per_pack"),
    }
    for target, (source_field, unit) in range_fields.items():
        if target not in fields:
            continue
        raw = _mapping(range_inputs.get(source_field))
        value = _number(raw.get("value"))
        tier = raw.get("provenance_tier")
        if (
            value is None or value < 0 or raw.get("status") != "scenario"
            or raw.get("usable_in_financial_model") is not True
            or tier not in {"direct", "analog", "benchmark", "stress"}
        ):
            continue
        if target.endswith("_fraction") and value > 1:
            continue
        if target in {"units_per_month", "duration_months", "net_price_per_unit"} and value <= 0:
            continue
        record = deepcopy(raw)
        method = str(raw.get("method") or "Evidence-tiered scenario range.")
        assumption = str(raw.get("assumption") or "")
        if target == "units_per_month" and effective_kind in ("chronic", "staged"):
            value /= 12
            method += " 52-week pack equivalents divided by 12 months."
            assumption += " Constant monthly dispensing; expert confirmation required."
        record.update(
            value=value, unit=unit, status="scenario", method=method,
            assumption="Explicit preliminary scenario; expert review required. " + assumption,
            usable_in_financial_model=True,
            original_status=raw.get("original_status"),
            provenance_tier=tier, scenario_id=scenario_name, intake_scenario=scenario_name,
            prefill_basis="scenario_ranges",
        )
        output[target] = record

    for key in fields:
        if key in output:
            continue
        raw = _mapping(source.get(key))
        value = _number(raw.get("value"))
        if value is None or value < 0 or (key.endswith("_fraction") and value > 1):
            continue
        if key == "units_per_month" and value <= 0:
            continue
        status = raw.get("status")
        if raw.get("usable_in_financial_model") is False:
            continue
        if status not in {"scenario", "verified", "estimate", "derived_estimate"}:
            continue
        method = raw.get("method") or raw.get("assumption")
        if not isinstance(method, str) or not method.strip():
            continue
        if status != "scenario" and raw.get("source") is None:
            continue
        record = deepcopy(raw)
        record.update(value=value, unit=raw.get("unit") or range_fields.get(key, (None, None))[1],
            status="scenario",
            assumption="Preliminary " + scenario_name + " scenario; expert review required. "
                       + str(raw.get("assumption") or method),
            confidence="low" if status == "scenario" or status == "derived_estimate" else "medium",
            original_status=status,
            usable_in_financial_model=True,
            provenance_tier=("direct" if status == "verified" else
                             "source_estimate" if status == "estimate" else
                             "scenario_sensitivity"),
            scenario_id=scenario_name, intake_scenario=scenario_name)
        output[key] = record
    return {"kind": kind, "inputs": output}


def attach_auto_finance_intake(packet, draft, indication, nct, *, as_of=None):
    """Attach the intake before approvals so the commercial digest covers it."""
    if not isinstance(packet, dict) or not isinstance(packet.get("candidate"), dict):
        raise ValueError("A direct-review finance packet is required")
    result = deepcopy(packet)
    candidate = result["candidate"]
    identity = _mapping(candidate.get("identity_review"))
    review = _mapping(candidate.get("review"))
    if identity.get("status") == "approved" or review.get("status") == "approved":
        raise ValueError("Attach auto-finance intake before either expert approval; do not invalidate an existing approval silently")

    intake = build_auto_finance_intake(draft, indication, nct, as_of=as_of)
    intake["approval_gates"] = {
        "identity": {"status": identity.get("status") or "pending", "required": True},
        "commercial": {"status": review.get("status") or "pending", "required": True},
    }
    context = candidate.setdefault("research_context", {})
    if not isinstance(context, dict):
        raise ValueError("candidate.research_context must be an object")
    for name in SCENARIOS:
        intake["scenarios"][name]["forecast_prefill"] = forecast_prefill(intake, name)
    context["auto_finance_intake"] = intake
    # A new ordinary API packet has blank inputs. Do not overwrite any input
    # already supplied by an expert or duplicate a decision from literature.
    forecast = result.get("patient_forecast")
    decisions = candidate.get("review_decisions")
    if isinstance(forecast, dict) and isinstance(forecast.get("inputs"), dict) and isinstance(decisions, dict):
        base = intake["scenarios"]["base"]["forecast_prefill"]
        if decisions.get("kind") is None and base["kind"] is not None:
            decisions["kind"] = base["kind"]
        excluded = set(_mapping(decisions.get("reviews"))) | set(_mapping(decisions.get("assumptions")))
        for key, value in base["inputs"].items():
            if key in excluded or key in forecast["inputs"] or key + "_by_year" in forecast["inputs"]:
                continue
            if key not in ("access_fraction", "share_fraction") and decisions.get("kind") != base["kind"]:
                continue
            forecast["inputs"][key] = deepcopy(value)
        intake["selected_forecast_scenario"] = "base"
    review_packet = result.setdefault("review_packet", {})
    if isinstance(review_packet, dict):
        review_packet["auto_finance_intake_status"] = intake["status"]
        review_packet["auto_finance_intake_generated_at"] = intake["generated_at"]
    return result

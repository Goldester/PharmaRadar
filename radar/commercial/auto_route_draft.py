"""Build a pending, conditional four-route sensitivity package from an INN dossier.

The stress grid is a versioned modelling convention, NOT empirical industry
benchmarks or clinical dosing. Never overwrite the intake's factual evidence.
The existing forecast/route engines calculate all financial results.
"""
from copy import deepcopy
from datetime import date
import math

from .auto_finance import SCENARIOS, ROUTES, _mapping, _number
from .dossier import ROUTE_COMPARISON_SCHEMA
from .market import REQUIRED, COMMON, COSTS
from .patient_forecast import calculate_forecast

POLICY = "pharmaradar.conditional_stress_grid.v1"
NOTICE = ("Условная сетка чувствительности v1, не статистика отрасли и не оценка "
          "реальной когорты, дозировки, цены, прав или вероятности регистрации. "
          "NPV до налогов при заданных предпосылках; требуется экспертная проверка.")
# Explicit stress coordinates, ordered adverse/base/favourable, not quantiles.
GRID = {
    "existing_eligible": (100, 1000, 10000),
    "new_eligible_annual": (10, 100, 1000),
    "eligible_episodes_annual": (100, 1000, 10000),
    "eligible_due_annual": (100, 1000, 10000),
    "access_fraction": (.10, .35, .70),
    "share_fraction": (.03, .15, .35),
    "units_per_month": (1, 1, 1),
    "duration_months": (6, 12, 24),
    "monthly_discontinuation_fraction": (.08, .04, .01),
    "net_price_per_unit": (1000, 10000, 100000),
    "cogs_fraction": (.60, .35, .20),
    "partner_fee_fraction": (.65, .45, .30),
    "partner_cost_fraction": (.85, .70, .55),
    # Per-unit cost sensitivities are deliberately adverse/base/favourable.
    "variable_cost_per_unit": (20000, 3500, 600),
    "manufacturing_service_per_unit": (30000, 4500, 650),
    "partner_production_cost_per_unit": (16500, 3150, 552.5),
    "royalty_fraction": (.15, .08, .03),
    "fixed_annual_cost": (30e6, 15e6, 5e6),
    "discount_rate": (.25, .18, .12),
    "launch_probability": (.35, .60, .85),
    "clinical_development": (300e6, 120e6, 50e6),
    "regulatory": (50e6, 20e6, 8e6),
    "license_upfront": (200e6, 80e6, 20e6),
    "license_milestone": (100e6, 40e6, 10e6),
    "technology_transfer_fee": (100e6, 40e6, 10e6),
    "partner_capex": (150e6, 60e6, 15e6),
    "rights_acquisition": (500e6, 200e6, 50e6),
    "acquisition_milestone": (150e6, 60e6, 15e6),
}
OWNERS = ("izvarino", "manufacturing_partner")
ROUTE_CODES = {"development": "own_development", "licensing": "license_in",
               "localization": "own_development", "rights_acquisition": "rights_acquisition"}
CONDITION = {"event_id": "commercial_launch", "outcome": "success"}
GRID_UNITS = {
    "existing_eligible": "patients", "new_eligible_annual": "patients_per_year",
    "eligible_episodes_annual": "episodes_per_year", "eligible_due_annual": "courses_per_year",
    "access_fraction": "fraction", "share_fraction": "fraction",
    "units_per_month": "packs_per_active_patient_month", "duration_months": "months",
    "monthly_discontinuation_fraction": "fraction", "net_price_per_unit": "RUB_per_pack",
    "cogs_fraction": "fraction", "partner_fee_fraction": "fraction", "partner_cost_fraction": "fraction",
    "royalty_fraction": "fraction_of_net_sales", "fixed_annual_cost": "RUB_per_year",
    "discount_rate": "fraction", "launch_probability": "fraction",
    "clinical_development": "RUB_total", "regulatory": "RUB_total",
    "license_upfront": "RUB_total", "license_milestone": "RUB_per_milestone",
    "technology_transfer_fee": "RUB_total", "partner_capex": "RUB_total",
    "rights_acquisition": "RUB_total", "acquisition_milestone": "RUB_per_milestone",
    "variable_cost_per_unit": "RUB_per_treatment_unit",
    "manufacturing_service_per_unit": "RUB_per_treatment_unit",
    "partner_production_cost_per_unit": "RUB_per_treatment_unit",
}


FORECAST_UNITS = {
    "base_year": "calendar_year", "horizon_years": "years",
    "existing_eligible": "patients", "new_eligible_annual": "patients_per_year",
    "eligible_episodes_annual": "episodes_per_year", "eligible_due_annual": "courses_per_year",
    "access_fraction": "fraction", "share_fraction": "fraction",
    "units_per_month": "packs_per_active_patient_month", "duration_months": "months",
    "monthly_discontinuation_fraction": "fraction",
    "net_price_per_unit": "RUB_per_pack", "variable_cost_per_unit": "RUB_per_treatment_unit",
    "royalty_fraction": "fraction_of_net_sales", "fixed_annual_cost": "RUB_per_year",
}
RANGE_FIELDS = {
    "existing_eligible": ("eligible_patients", "patients"),
    "new_eligible_annual": ("new_eligible_annual", "patients_per_year"),
    "access_fraction": ("access_fraction", "fraction"),
    "share_fraction": ("share_fraction", "fraction"),
    "units_per_month": ("packs_per_treated_patient_year", "packs_per_active_patient_month"),
    "duration_months": ("duration_months", "months"),
    "monthly_discontinuation_fraction": ("monthly_discontinuation_fraction", "fraction"),
    "net_price_per_unit": ("manufacturer_net_rub_per_pack", "RUB_per_pack"),
}


def _core_fields(kind):
    fields = (*REQUIRED[kind], *COMMON)
    if kind not in ("chronic", "staged"):
        fields = tuple(field for field in fields if field != "duration_months")
    else:
        fields += ("monthly_discontinuation_fraction",)
    return fields


def _assumption(value, field, detail, *, source=None, tier="broad_stress_grid"):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Non-finite conditional input: " + field)
    result = {"value": value, "status": "scenario", "confidence": "low",
              "provenance_tier": tier, "policy_version": POLICY,
              "source": deepcopy(source), "method": detail,
              "assumption": NOTICE + " " + field + ": " + detail,
              "usable_in_financial_model": True, "review_required": True}
    if field in GRID_UNITS:
        result["unit"] = GRID_UNITS[field]
    return result


def _grid(field, index):
    values = GRID[field]
    record = _assumption(
        values[index], field,
        "Explicit stress coordinates " + str(values) + "; not a measured range.",
        tier="stress",
    )
    record["unit"] = GRID_UNITS.get(field)
    record["confidence"] = "very_low"
    return record


def _v(record):
    return record["value"]


def _flow(identifier, owner, category, year, amount, *, conditional=False, transfer=None, inflow=False):
    return dict(id=identifier, owner=owner, category=category, year=year,
                direction="inflow" if inflow else "outflow", currency="RUB",
                amount=deepcopy(amount), conditional_on=deepcopy(CONDITION) if conditional else None,
                internal_transfer=transfer is not None, transaction_id=transfer)


def _scenario_range_input(intake, scenario_name, field):
    """Turn a complete helper proposal into a separate review-required model input.

    The range helper's own record remains usable_in_financial_model=False. This
    copy is admitted only when it has a numeric scenario coordinate, unit,
    provenance tier, method, assumption, confidence and matching scenario ID.
    """
    scenarios = _mapping(_mapping(intake.get("scenario_ranges")).get("scenarios"))
    inputs = _mapping(_mapping(scenarios.get(scenario_name)).get("inputs"))
    source_record = _mapping(inputs.get(field))
    if source_record.get("status") != "scenario" or _number(source_record.get("value")) is None:
        return None
    if source_record.get("scenario_id") != scenario_name:
        return None
    tier = source_record.get("provenance_tier")
    if tier not in {"direct", "analog", "benchmark", "stress"}:
        return None
    if not source_record.get("unit") or not source_record.get("method") or not source_record.get("assumption"):
        return None
    if source_record.get("confidence") not in {"high", "medium", "low", "very_low"}:
        return None
    if tier != "stress" and not source_record.get("source"):
        return None
    admitted = deepcopy(source_record)
    admitted.update(
        usable_in_financial_model=True,
        review_required=True,
        admission_basis="selected_explicit_scenario_range",
        scenario_id=scenario_name,
    )
    return admitted


def _admit_forecast_input(raw, field, scenario):
    if not isinstance(raw, dict) or _number(raw.get("value")) is None:
        return None
    if raw.get("usable_in_financial_model") is not True:
        return None
    if raw.get("status") not in {"verified", "estimate", "scenario"}:
        return None
    expected_unit = FORECAST_UNITS.get(field)
    if expected_unit and raw.get("unit") != expected_unit:
        return None
    if raw.get("scenario_id") != scenario:
        return None
    tier = raw.get("provenance_tier")
    if not isinstance(tier, str) or not tier.strip() or tier == "missing":
        return None
    if raw.get("status") in {"verified", "estimate"}:
        if not raw.get("source") or not isinstance(raw.get("method"), str) or not raw["method"].strip():
            return None
    elif (not isinstance(raw.get("method"), str) or not raw["method"].strip()
          or not isinstance(raw.get("assumption"), str) or not raw["assumption"].strip()):
        return None
    if raw.get("confidence") not in {"high", "medium", "low", "very_low"}:
        return None
    admitted = deepcopy(raw)
    admitted["review_required"] = True
    admitted["admission_basis"] = admitted.get("admission_basis") or "explicit_scenario_input"
    return admitted


def _derived_amount(value, field, source_record, detail):
    source_record = _mapping(source_record)
    tier = source_record.get("provenance_tier") or "stress"
    result = _assumption(value, field, detail, source=deepcopy(source_record.get("source")), tier=tier)
    source_method = source_record.get("method")
    result.update(
        unit="RUB",
        source_date=deepcopy(source_record.get("source_date")),
        confidence=source_record.get("confidence") or "very_low",
        provenance_tier=tier,
        method=detail + ((" " + str(source_method)) if source_method else ""),
        assumption=source_record.get("assumption") or detail,
    )
    return result


def _manual_inputs(packet):
    source = _mapping(_mapping(packet.get("patient_forecast")).get("inputs"))
    candidate = _mapping(packet.get("candidate"))
    intake = _mapping(_mapping(candidate.get("research_context")).get("auto_finance_intake"))
    selected = intake.get("selected_forecast_scenario") or "base"
    prior = _mapping(_mapping(_mapping(intake.get("scenarios")).get(selected)).get("forecast_prefill"))
    prior_inputs = _mapping(prior.get("inputs"))
    # A user edit belongs to the scenario selected in the editor, not all three.
    manual = {k: deepcopy(v) for k, v in source.items()
              if isinstance(v, dict) and v.get("value") is not None and v != prior_inputs.get(k)}
    return selected, manual


def _forecast_input_for(packet, intake, scenario, field):
    selected, manual = _manual_inputs(packet)
    if scenario == selected and field in manual:
        return _admit_forecast_input(manual[field], field, scenario)
    preferred = _mapping(_mapping(_mapping(intake.get("scenarios")).get(scenario)).get("forecast_prefill"))
    raw = _mapping(preferred.get("inputs")).get(field)
    admitted = _admit_forecast_input(raw, field, scenario)
    if admitted is not None:
        return admitted
    mapping = RANGE_FIELDS.get(field)
    if not mapping:
        return None
    range_field, unit = mapping
    ranged = _scenario_range_input(intake, scenario, range_field)
    if ranged is None:
        return None
    value = _number(ranged.get("value"))
    if field == "units_per_month" and value is not None:
        value /= 12
    ranged.update(
        value=value, unit=unit, status="scenario",
        assumption="Conditional scenario input from PR35 ranges; expert review required. "
                   + str(ranged.get("assumption") or ""),
        prefill_basis="scenario_ranges", intake_scenario=scenario,
        scenario_id=scenario, usable_in_financial_model=True,
        review_required=True, admission_basis="selected_explicit_scenario_range",
    )
    return _admit_forecast_input(ranged, field, scenario)


def _scenario_blockers(packet, intake, kind):
    blockers = []
    for scenario in SCENARIOS:
        for field in _core_fields(kind):
            if _forecast_input_for(packet, intake, scenario, field) is None:
                range_field = RANGE_FIELDS.get(field, (None, None))[0]
                raw = _mapping(_mapping(_mapping(_mapping(intake.get("scenario_ranges")).get("scenarios")).get(scenario)).get("inputs")).get(range_field) if range_field else None
                reason = _mapping(raw).get("missing_reason") or _mapping(raw).get("assumption")
                blockers.append(scenario + "." + field + ": " + str(reason or
                    "нужно конечное число, единица, основание, уверенность и явный допуск к финансовой модели"))
    return blockers


def _forecast_inputs(packet, intake, name, index, kind, start, horizon, route):
    fields = (*REQUIRED[kind], *COMMON, *COSTS)
    if kind in ("chronic", "staged"):
        fields += ("monthly_discontinuation_fraction",)
    core = set(_core_fields(kind))
    inputs = {}
    for field in fields:
        if field in ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost"):
            continue
        raw = _forecast_input_for(packet, intake, name, field)
        if raw is not None:
            inputs[field] = raw
            continue
        if field == "duration_months" and kind not in ("chronic", "staged"):
            inputs[field] = _assumption(1, field, "Single course accounting period, not clinical duration.", tier="stress")
            inputs[field]["unit"] = "months"
            continue
        if field in core:
            raise ValueError(name + "." + field + ": required explicit scenario input is missing or unusable")
        inputs[field] = _grid(field, index)

    inputs.update(
        base_year=_assumption(start, "base_year", "First conditional launch calendar year.", tier="stress"),
        horizon_years=_assumption(horizon, "horizon_years", "Explicit multi-year sensitivity horizon.", tier="stress"),
    )
    inputs["base_year"]["unit"] = "calendar_year"
    inputs["horizon_years"]["unit"] = "years"

    selected, manual = _manual_inputs(packet)
    variable_field = {
        "development": "development.product_cogs",
        "localization": "localization.manufacturing_service",
        "rights_acquisition": "rights_acquisition.product_cogs",
    }.get(route, "variable_cost_per_unit")
    variable_manual = manual.get("variable_cost_per_unit") if name == selected else None
    variable = _admit_forecast_input(variable_manual, "variable_cost_per_unit", name) if variable_manual else None
    if variable_manual is not None and variable is None:
        raise ValueError(name + ".variable_cost_per_unit: manual input is not admissible")
    if variable is None:
        variable = _scenario_range_input(intake, name, variable_field)
    if variable is None:
        variable = _scenario_range_input(intake, name, "variable_cost_per_unit")
    if variable is not None:
        variable = deepcopy(variable)
        variable.update(unit="RUB_per_treatment_unit", status="scenario",
                        prefill_basis="scenario_ranges", intake_scenario=name,
                        scenario_id=name, usable_in_financial_model=True, review_required=True)
        inputs["variable_cost_per_unit"] = variable
    else:
        price = _v(inputs["net_price_per_unit"])
        rate = _grid("partner_fee_fraction" if route == "localization" else "cogs_fraction", index)
        detail = (
            "Scenario net price × " + str(_v(rate)) + " RUB per model unit; "
            + ("contract manufacturing fee" if route == "localization" else "product COGS")
        )
        variable = _assumption(price * _v(rate), "variable_cost_per_unit", detail, tier="stress")
        variable.update(unit="RUB_per_treatment_unit", confidence="very_low",
                        provenance_tier="derived_stress", method=detail,
                        assumption="Derived stress cost only; no observed SKU COGS or manufacturing quote.")
        inputs["variable_cost_per_unit"] = variable

    royalty_field = {
        "licensing": "licensing.royalty",
        "rights_acquisition": "rights_acquisition.royalty",
    }.get(route, "royalty_fraction")
    royalty_manual = manual.get("royalty_fraction") if name == selected else None
    royalty = _admit_forecast_input(royalty_manual, "royalty_fraction", name) if royalty_manual else None
    if royalty_manual is not None and royalty is None:
        raise ValueError(name + ".royalty_fraction: manual input is not admissible")
    if royalty is None:
        royalty = _scenario_range_input(intake, name, royalty_field)
    if royalty is None:
        if route in ("licensing", "rights_acquisition"):
            royalty = _grid("royalty_fraction", index)
        else:
            royalty = _assumption(
                0, "royalty_fraction",
                "No separate royalty in this hypothetical non-licensing structure.", tier="stress",
            )
            royalty.update(unit="fraction_of_net_sales", confidence="very_low", provenance_tier="stress")
    inputs["royalty_fraction"] = deepcopy(royalty)

    fixed_field = {
        "development": "development.commercialization",
        "rights_acquisition": "rights_acquisition.commercialization",
    }.get(route, "fixed_annual_cost")
    fixed_manual = manual.get("fixed_annual_cost") if name == selected else None
    fixed = _admit_forecast_input(fixed_manual, "fixed_annual_cost", name) if fixed_manual else None
    if fixed_manual is not None and fixed is None:
        raise ValueError(name + ".fixed_annual_cost: manual input is not admissible")
    if fixed is None:
        fixed = _scenario_range_input(intake, name, fixed_field)
    inputs["fixed_annual_cost"] = deepcopy(fixed or _grid("fixed_annual_cost", index))

    for field, record in inputs.items():
        if isinstance(record, dict):
            record.setdefault("scenario_id", name)
            record.setdefault("usable_in_financial_model", True)
            record.setdefault("review_required", True)
    return inputs

def _case(packet, intake, name, index, kind, route, base_year, horizon):
    case = deepcopy(packet)
    candidate = case["candidate"]
    candidate["identity_review"] = {"status": "pending"}
    candidate["review"] = {"status": "pending"}
    candidate["review_decisions"]["kind"] = kind
    candidate["research_context"]["conditional_model"] = {
        "policy_version": POLICY, "status": "scenario_only", "confidence": "low",
        "scenario": name, "route": route, "notice": NOTICE,
        "demand_kind_assumption": ("Selected demand model or fallback chronic accounting; not a clinical classification."),
        "unit_assumption": "Model dispensing unit; actual SKU/strength/pack and regimen require verification.",
        "cost_basis": "Fixed RUB per model unit, explicit revenue-based royalty, fixed annual cost; constant-price pre-tax RUB.",
        "launch_basis": "Hypothetical launch probability, not measured clinical or regulatory probability.",
    }
    scope = _mapping(_mapping(intake.get("scope")).get("cohort_scope"))
    case["commercial_scope"] = dict(territory="RU",
        population_id="scenario:" + candidate["nct"],
        population_definition="Conditional selected indication " + candidate["indication"] +
        "; source population: " + str(scope.get("population_id") or "unresolved") +
        "; stress cohort is not verified population.")
    case["route_evidence"] = {}  # no hypothetical term is evidence of feasibility
    inputs = _forecast_inputs(packet, intake, name, index, kind, base_year + 1, horizon, route)
    case["patient_forecast"] = {"inputs": inputs}
    case["integration"] = dict(currency="RUB", treatment_unit="scenario_pack_equivalent",
                               price_basis="per_treatment_unit", launch_event_id="commercial_launch")
    rows = calculate_forecast(kind, inputs)["annual_schedule"]
    flows = []
    def upfront(field, category=None, owner="izvarino", year=0, conditional=False, range_field=None):
        amount = _scenario_range_input(intake, name, range_field) if range_field else None
        flows.append(_flow(field, owner, category or field, year, amount or _grid(field, index), conditional=conditional))
    upfront("regulatory", range_field=("development.regulatory" if route == "development" else "regulatory"))
    if route == "development":
        upfront("clinical_development", range_field="development.clinical_development")
    elif route == "licensing":
        upfront("license_upfront", range_field="licensing.license_upfront")
        upfront("license_milestone", year=1, conditional=True, range_field="licensing.license_milestone")
    elif route == "rights_acquisition":
        upfront("rights_acquisition", range_field="rights_acquisition.rights_acquisition")
        upfront("acquisition_milestone", year=1, conditional=True,
                range_field="rights_acquisition.acquisition_milestone")
    else:
        transfer = _scenario_range_input(intake, name, "localization.technology_transfer_fee") or _grid("technology_transfer_fee", index)
        flows.extend((_flow("transfer_paid", "izvarino", "technology_transfer_fee", 0, transfer, transfer="transfer"),
                      _flow("transfer_received", "manufacturing_partner", "technology_transfer_revenue", 0,
                            transfer, transfer="transfer", inflow=True)))
        upfront("partner_capex", "capex", "manufacturing_partner", range_field="localization.capex")
    for row in rows:
        y = row["year_index"] + 1
        units = row["treatment_units"]
        revenue = row["gross_net_price_revenue"]
        variable = row["variable_manufacturing_cost"]
        fixed = row["fixed_annual_cost"]
        if any(x is None for x in (units, revenue, variable, fixed)):
            raise ValueError("Conditional forecast requires complete volume and cost assumptions")
        cost = _derived_amount(
            variable, "operating_variable_cost", inputs["variable_cost_per_unit"],
            "Forecast treatment units × per-treatment-unit cost.",
        )
        if route == "localization":
            tx = "manufacturing_" + str(y)
            flows.extend((_flow(tx + "_paid", "izvarino", "manufacturing_service", y, cost, conditional=True, transfer=tx),
                          _flow(tx + "_received", "manufacturing_partner", "manufacturing_revenue", y, cost,
                                conditional=True, transfer=tx, inflow=True)))
            partner_cost_input = _scenario_range_input(intake, name, "localization.production_cogs")
            if partner_cost_input is not None:
                partner_amount = _derived_amount(
                    units * _v(partner_cost_input), "partner_production_cost", partner_cost_input,
                    "Forecast treatment units × partner production COGS per treatment unit.",
                )
            else:
                partner_rate = _v(_grid("partner_cost_fraction", index))
                partner_amount = _derived_amount(
                    variable * partner_rate, "partner_production_cost", inputs["variable_cost_per_unit"],
                    "Contract manufacturing fee × partner cost ratio " + str(partner_rate) + ".",
                )
            flows.append(_flow("partner_cogs_" + str(y), "manufacturing_partner", "production_cogs", y,
                               partner_amount, conditional=True))
        else:
            flows.append(_flow("product_cogs_" + str(y), "izvarino", "product_cogs", y, cost, conditional=True))
        fixed_amount = _derived_amount(
            fixed, "fixed_annual_cost", inputs["fixed_annual_cost"], "Fixed annual operating cost.",
        )
        flows.append(_flow("fixed_cost_" + str(y), "izvarino", "commercialization", y,
                           fixed_amount, conditional=True))
        if route in ("licensing", "rights_acquisition"):
            royalty_amount = _derived_amount(
                revenue * _v(inputs["royalty_fraction"]), "royalty", inputs["royalty_fraction"],
                "Forecast net sales × royalty rate.",
            )
            flows.append(_flow("royalty_" + str(y), "izvarino", "royalty", y,
                               royalty_amount, conditional=True))
    case["cashflow_model"] = dict(currency="RUB", base_year=base_year, horizon_years=horizon + 1,
        money_basis="real", discount_rate_basis="real",
        tax_treatment={owner: "pre_tax" for owner in OWNERS},
        discount_rate={owner: _grid("discount_rate", index) for owner in OWNERS},
        routes=dict(izvarino=ROUTE_CODES[route],
                    manufacturing_partner="contract_manufacturing" if route == "localization" else None),
        events=[dict(id="commercial_launch", parent_event_id=None, year=1,
                     conditional_probability=_grid("launch_probability", index))], cash_flows=flows)
    case["cashflow_coverage"] = {owner: dict(status="pending" if owner == "izvarino" or route == "localization" else "not_modelled",
        reviewer="", reviewed_at="", rationale="Pending explicit expert attestation of the conditional model only.")
        for owner in OWNERS}
    return case


def build_route_draft(packet, *, as_of=None):
    """Prepare all 12 cases; no approval, NPV or investment decision is generated."""
    if not isinstance(packet, dict) or packet.get("demo_profile") or packet.get("test_fixture"):
        raise ValueError("Expected ordinary-profile selected dossier")
    candidate = _mapping(packet.get("candidate"))
    intake = _mapping(_mapping(candidate.get("research_context")).get("auto_finance_intake"))
    if not intake or _mapping(candidate.get("selection_provenance")).get("source") != "user_query":
        raise ValueError("Сначала собери досье МНН и подготовь пакет выбранного показания.")
    scope = _mapping(intake.get("scope"))
    if scope.get("nct") != candidate.get("nct") or scope.get("indication") != candidate.get("indication"):
        raise ValueError("Selected indication/protocol does not match automatic intake")
    decisions = _mapping(candidate.get("review_decisions"))
    if decisions.get("reviews") or decisions.get("assumptions") or packet.get("sku_finance"):
        raise ValueError("Автосценарии не заменяют уже разобранные экспертные источники или SKU-пакет.")
    forecast = _mapping(_mapping(packet.get("patient_forecast")).get("inputs"))
    if any(k.endswith("_by_year") for k in forecast):
        raise ValueError("Автосценарии не заменяют введённый профиль по годам.")
    if _mapping(candidate.get("review")).get("status") == "approved":
        raise ValueError("Сначала создай новый неподтверждённый пакет; утверждённые предпосылки не заменяются.")
    kind = decisions.get("kind") or _mapping(intake.get("multi_year_forecast")).get("suggested_demand_kind") or "chronic"
    if kind not in REQUIRED:
        raise ValueError("Unknown demand kind")
    selected, manual = _manual_inputs(packet)
    blockers = _scenario_blockers(packet, intake, kind)
    if blockers:
        raise ValueError("NPV заблокирован: для каждого сценария нужны полные явные входы. " + "; ".join(blockers))
    start = manual.get("base_year", {}).get("value") if selected == (intake.get("selected_forecast_scenario") or "base") else None
    years = manual.get("horizon_years", {}).get("value") if selected == (intake.get("selected_forecast_scenario") or "base") else None
    base_year = int(start) - 1 if start is not None and isinstance(start, (int, float)) and int(start) == start else (date.fromisoformat(as_of).year + 1 if as_of else date.today().year + 1)
    horizon = int(years) if years is not None and isinstance(years, (int, float)) and int(years) == years else 5
    if not 1900 <= base_year <= 2199 or not 1 <= horizon <= 29:
        raise ValueError("Недопустимый год или горизонт условного прогноза.")
    return {"schema": ROUTE_COMPARISON_SCHEMA, "conditional_policy": POLICY, "conditional_notice": NOTICE,
            "molecule": candidate.get("label"), "indication": candidate.get("indication"),
            "financial_admission": {
                "status": "ready_for_two_expert_approvals",
                "can_calculate_npv": False,
                "scenario_inputs_complete": True,
                "mode": "explicit_conditional_sensitivity",
                "required_gates": ["identity", "commercial"],
                "note": "The range helper does not approve NPV. A conditional calculation is allowed only after both independent approvals and a fresh ledger validation; source facts remain unchanged.",
            },
            "routes": {route: {"cases": {name: _case(packet, intake, name, index, kind, route, base_year, horizon)
                        for index, name in enumerate(SCENARIOS)}} for route in ROUTES}}


def validate_conditional_ledger(case, route, scenario):
    """Require the signed recurring cost schedule to match the signed demand inputs."""
    context = _mapping(_mapping(case["candidate"].get("research_context")).get("conditional_model"))
    if context.get("policy_version") != POLICY or context.get("route") != route or context.get("scenario") != scenario:
        raise ValueError("Conditional policy, route or scenario mismatch")
    inputs = case["patient_forecast"]["inputs"]
    kind = case["candidate"]["review_decisions"]["kind"]
    for field in _core_fields(kind):
        if _admit_forecast_input(inputs.get(field), field, scenario) is None:
            raise ValueError("Conditional forecast input is missing or unusable: " + scenario + "." + field)
    for field, record in inputs.items():
        if not isinstance(record, dict) or record.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional forecast consumed an unusable input: " + scenario + "." + str(field))
    model = case["cashflow_model"]
    for owner, record in _mapping(model.get("discount_rate")).items():
        if not isinstance(record, dict) or record.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional cash flow consumed an unusable discount rate: " + owner)
    for event in model.get("events") or []:
        record = _mapping(event).get("conditional_probability")
        if not isinstance(record, dict) or record.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional cash flow consumed an unusable event probability: " + str(_mapping(event).get("id")))
    for flow in model.get("cash_flows") or []:
        record = _mapping(flow).get("amount")
        if not isinstance(record, dict) or record.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional cash flow consumed an unusable amount: " + str(_mapping(flow).get("id")))
    annual = calculate_forecast(kind, inputs)["annual_schedule"]
    model = case["cashflow_model"]
    if (_v(inputs["base_year"]) != model["base_year"] + 1 or
            _v(inputs["horizon_years"]) + 1 != model["horizon_years"]):
        raise ValueError("Conditional forecast and ledger horizons differ; regenerate the draft")
    events = model["events"]
    if (len(events) != 1 or events[0].get("id") != "commercial_launch" or
            events[0].get("year") != 1 or events[0].get("parent_event_id") is not None):
        raise ValueError("Conditional launch event changed; regenerate the draft")
    expected = {}
    def expect(owner, category, year, amount):
        expected[(owner, category, year)] = amount
    intake = _mapping(_mapping(case["candidate"].get("research_context")).get("auto_finance_intake"))
    partner_cost_input = _scenario_range_input(intake, scenario, "localization.production_cogs")
    for row in annual:
        year = row["year_index"] + 1
        variable = row["variable_manufacturing_cost"]
        expect("izvarino", "commercialization", year, row["fixed_annual_cost"])
        if route == "localization":
            expect("izvarino", "manufacturing_service", year, variable)
            expect("manufacturing_partner", "manufacturing_revenue", year, variable)
            partner_cost = (
                row["treatment_units"] * _v(partner_cost_input)
                if partner_cost_input is not None
                else variable * GRID["partner_cost_fraction"][SCENARIOS.index(scenario)]
            )
            expect("manufacturing_partner", "production_cogs", year, partner_cost)
        else:
            expect("izvarino", "product_cogs", year, variable)
        if route in ("licensing", "rights_acquisition"):
            expect("izvarino", "royalty", year, row["royalty"])
    recurring = {"product_cogs", "manufacturing_service", "manufacturing_revenue",
                 "production_cogs", "commercialization", "royalty"}
    seen = set()
    for flow in model["cash_flows"]:
        key = (flow.get("owner"), flow.get("category"), flow.get("year"))
        if key[1] not in recurring:
            continue
        amount = _number(_mapping(flow.get("amount")).get("value"))
        wanted = expected.get(key)
        if (key in seen or wanted is None or amount is None or flow.get("conditional_on") != CONDITION
                or not math.isclose(amount, wanted, rel_tol=1e-9, abs_tol=1e-6)):
            raise ValueError("Conditional cost ledger no longer matches forecast; regenerate: " + str(key))
        seen.add(key)
    if seen != set(expected):
        raise ValueError("Conditional recurring cost rows are missing; regenerate the draft")


def conditional_threshold(calculated):
    """Analytical threshold for the explicitly linear conditional grid only.

    Hold unit manufacturing cost and discount/event assumptions fixed; royalty
    scales with price and volume. Cohort sensitivity scales all disjoint
    population input fields together. Use the engine's actual discounted PVs.
    """
    forecast = calculated["patient_forecast"]
    model = calculated["cashflow_model"]
    cashflow = calculated["cashflow"]
    metrics = cashflow["perspectives"]["izvarino"]["metrics"]
    evidence = forecast["input_evidence"]
    price = _number(_mapping(evidence.get("net_price_per_unit")).get("value"))
    royalty_rate = _number(_mapping(evidence.get("royalty_fraction")).get("value"))
    discount = _number(_mapping(model["discount_rate"].get("izvarino")).get("value"))
    launch = _number(_mapping(model["events"][0].get("conditional_probability")).get("value"))
    if any(v is None for v in (price, royalty_rate, discount, launch)) or price <= 0:
        return None
    fixed = variable = royalty = sales = units_pv = 0.0
    for row in forecast["annual_schedule"]:
        units_pv += row["treatment_units"] * launch / (1 + discount) ** (row["year_index"] + 1)
    for flow in model["cash_flows"]:
        if flow.get("owner") != "izvarino":
            continue
        value = _number(_mapping(flow.get("amount")).get("value"))
        condition = flow.get("conditional_on")
        if value is None or condition not in (None, CONDITION):
            return None
        pv = value * (launch if condition else 1) / (1 + discount) ** flow["year"]
        category = flow["category"]
        if flow["direction"] == "inflow":
            if category != "sales_revenue":
                return None
            sales += pv
        elif category in ("product_cogs", "manufacturing_service"):
            variable += pv
        elif category == "royalty":
            royalty += pv
        elif category in ("regulatory", "clinical_development", "license_upfront", "license_milestone",
                          "technology_transfer_fee", "rights_acquisition", "acquisition_milestone", "commercialization"):
            fixed += pv
        else:
            return None
    if (not math.isclose(sales, metrics.get("expected_inflows_pv") or 0, rel_tol=1e-8, abs_tol=1e-5)
            or not math.isclose(fixed + variable + royalty, metrics.get("expected_outflows_pv") or 0, rel_tol=1e-8, abs_tol=1e-5)
            or not math.isclose(sales, units_pv * price, rel_tol=1e-8, abs_tol=1e-5)
            or not math.isclose(royalty, sales * royalty_rate, rel_tol=1e-8, abs_tol=1e-5)):
        return None
    net_per_scale = sales - variable - royalty
    ratio = fixed / net_per_scale if net_per_scale > 0 else None
    price_threshold = (fixed + variable) / (units_pv * (1 - royalty_rate)) if units_pv > 0 and royalty_rate < 1 else None
    population = []
    for field in forecast["metadata"]["population_input_fields"]:
        value = _number(_mapping(evidence.get(field)).get("value"))
        if value is not None:
            population.append(dict(field=field, current_value=value,
                break_even_value=value * ratio if ratio is not None else None,
                unit=forecast["metadata"].get("eligible_population_unit", "patients") + ("/year" if field.endswith("_annual") else "")))
    blockers = [] if ratio is not None else ["No positive unit contribution under this conditional case"]
    if price_threshold is None:
        blockers.append("No positive discounted units or royalty rate is 100%")
    return dict(status="conditional_calculated" if not blockers else "partial",
        basis="Conditional model: fixed unit cost, royalty proportional to sales, fixed annual and initial costs; launch-weighted PV.",
        expected_npv=metrics.get("expected_npv"), expected_inflows_pv=sales,
        expected_outflows_pv=fixed + variable + royalty, npv_basis=metrics.get("npv_basis"),
        current_net_price_per_unit=price, break_even_net_price_per_unit=price_threshold,
        price_unit="RUB/scenario_pack_equivalent", cohort_scale_factor=ratio,
        break_even_population_inputs=population, blockers=blockers,
        next_action="Verify actual eligible cohort, pack, net price, production terms and rights before using the threshold.",
        limitation="Stress-test only; not an observed Russian price, actual patient count or feasible contract.")

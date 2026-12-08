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


def _assumption(value, field, detail, *, source=None, tier="broad_stress_grid"):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Non-finite conditional input: " + field)
    return {"value": value, "status": "scenario", "confidence": "low",
            "provenance_tier": tier, "policy_version": POLICY,
            "usable_in_financial_model": True,
            "source": deepcopy(source), "method": detail,
            "assumption": NOTICE + " " + field + ": " + detail}


def _grid(field, index):
    values = GRID[field]
    record = _assumption(
        values[index], field,
        "Explicit stress coordinates " + str(values) + "; not a measured range.",
        tier="stress",
    )
    record["unit"] = GRID_UNITS.get(field)
    record["confidence"] = "very_low"
    record["usable_in_financial_model"] = True
    return record


def _v(record):
    return record["value"]


def _flow(identifier, owner, category, year, amount, *, conditional=False, transfer=None, inflow=False):
    return dict(id=identifier, owner=owner, category=category, year=year,
                direction="inflow" if inflow else "outflow", currency="RUB",
                amount=deepcopy(amount), conditional_on=deepcopy(CONDITION) if conditional else None,
                internal_transfer=transfer is not None, transaction_id=transfer)


def _scenario_range_input(intake, scenario_name, field):
    scenarios = _mapping(_mapping(intake.get("scenario_ranges")).get("scenarios"))
    inputs = _mapping(_mapping(scenarios.get(scenario_name)).get("inputs"))
    record = _mapping(inputs.get(field))
    if (
        record.get("status") != "scenario"
        or record.get("usable_in_financial_model") is not True
        or _number(record.get("value")) is None
    ):
        return None
    result = deepcopy(record)
    result.update(scenario_id=scenario_name, intake_scenario=scenario_name)
    return result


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
        usable_in_financial_model=source_record.get("usable_in_financial_model") is True,
        scenario_id=source_record.get("scenario_id"),
        intake_scenario=source_record.get("intake_scenario") or source_record.get("scenario_id"),
        method=detail + ((" " + str(source_method)) if source_method else ""),
        assumption=source_record.get("assumption") or detail,
    )
    return result


def _manual_inputs(packet, scenario=None):
    candidate = _mapping(packet.get("candidate"))
    intake = _mapping(_mapping(candidate.get("research_context")).get("auto_finance_intake"))
    selected = intake.get("selected_forecast_scenario") or "base"
    name = scenario or selected
    row = _mapping(_mapping(intake.get("scenarios")).get(name))
    prefill = _mapping(row.get("forecast_prefill"))
    values = deepcopy(_mapping(prefill.get("inputs")))
    # The flat editor state belongs only to the currently selected scenario.
    # Other scenarios read only their own persisted prefill/override map.
    if name == selected:
        values.update(deepcopy(_mapping(_mapping(packet.get("patient_forecast")).get("inputs"))))
    # Preserve explicit missing markers: they must block, not silently fall back
    # to a stress-grid coordinate for the same field.
    return {key: value for key, value in values.items() if isinstance(value, dict)}


def _forecast_inputs(packet, intake, name, index, kind, start, horizon, route):
    scenario = _mapping(_mapping(intake.get("scenarios")).get(name))
    preferred = _mapping(_mapping(scenario.get("forecast_prefill")).get("inputs"))
    manual = _manual_inputs(packet, name)
    fields = (*REQUIRED[kind], *COMMON, *COSTS)
    if kind in ("chronic", "staged"):
        fields += ("monthly_discontinuation_fraction",)
    unit_by_field = {
        "existing_eligible": "patients", "new_eligible_annual": "patients_per_year",
        "eligible_episodes_annual": "episodes_per_year", "eligible_due_annual": "courses_per_year",
        "access_fraction": "fraction", "share_fraction": "fraction",
        "units_per_month": "packs_per_active_patient_month" if kind in ("chronic", "staged") else "packs_per_course",
        "duration_months": "months", "monthly_discontinuation_fraction": "fraction",
        "net_price_per_unit": "RUB_per_pack", "variable_cost_per_unit": "RUB_per_treatment_unit",
        "royalty_fraction": "fraction", "fixed_annual_cost": "RUB_per_year",
    }
    range_fields = {
        "existing_eligible": ("eligible_patients", "patients"),
        "new_eligible_annual": ("new_eligible_annual", "patients_per_year"),
        "eligible_episodes_annual": ("eligible_episodes_annual", "episodes_per_year"),
        "eligible_due_annual": ("eligible_due_annual", "courses_per_year"),
        "access_fraction": ("access_fraction", "fraction"),
        "share_fraction": ("share_fraction", "fraction"),
        "units_per_month": (
            ("packs_per_treated_patient_year" if kind in ("chronic", "staged") else "units_per_course"),
            ("packs_per_active_patient_month" if kind in ("chronic", "staged") else "packs_per_course"),
        ),
        "duration_months": ("duration_months", "months"),
        "monthly_discontinuation_fraction": ("monthly_discontinuation_fraction", "fraction"),
        "net_price_per_unit": ("manufacturer_net_rub_per_pack", "RUB_per_pack"),
    }
    inputs = {}
    for field in fields:
        if field in ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost"):
            continue
        if field in manual:
            raw = deepcopy(manual[field])
            if raw.get("status") == "missing" or _number(raw.get("value")) is None:
                raise ValueError("Conditional forecast input explicitly marked missing: " + field
                                 + " — " + str(raw.get("missing_reason") or "No numeric value supplied."))
            if raw.get("status") not in ("verified", "estimate", "scenario"):
                raise ValueError("Unsupported manual forecast evidence: " + field)
            if raw.get("usable_in_financial_model") is not True:
                raise ValueError("Conditional forecast input must be explicitly marked usable: " + field)
            if (not raw.get("unit") or not raw.get("confidence") or not raw.get("provenance_tier")
                    or raw.get("scenario_id") != name):
                raise ValueError("Conditional forecast input lacks unit, confidence, provenance or scenario id: " + field)
            raw["intake_scenario"] = name
            inputs[field] = raw
            continue
        raw = deepcopy(preferred.get(field)) if isinstance(preferred.get(field), dict) else None
        if raw is None:
            mapping = range_fields.get(field)
            if mapping:
                range_field, unit = mapping
                raw = _scenario_range_input(intake, name, range_field)
                if raw:
                    value = _number(raw.get("value"))
                    if field == "units_per_month" and kind in ("chronic", "staged") and value is not None:
                        value /= 12
                    raw.update(
                        value=value, unit=unit, status="scenario",
                        assumption="Conditional scenario input from PR35 ranges; expert review required. "
                                   + str(raw.get("assumption") or ""),
                        prefill_basis="scenario_ranges", intake_scenario=name,
                        usable_in_financial_model=True,
                    )
        if field == "duration_months" and kind not in ("chronic", "staged") and raw is None:
            raw = _assumption(
                1, field, "Single-course accounting period; not clinical treatment duration.", tier="stress"
            )
            raw["unit"] = "months"
            raw.update(scenario_id=name, intake_scenario=name)
        if not isinstance(raw, dict) or _number(raw.get("value")) is None:
            raise ValueError("Conditional scenario blocked: missing required input " + field)
        if raw.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional scenario blocked: input lacks explicit usable approval " + field)
        raw["scenario_id"] = name
        raw["intake_scenario"] = name
        inputs[field] = raw

    for field, value, unit, detail in (
        ("base_year", start, "calendar_year", "First conditional launch calendar year."),
        ("horizon_years", horizon, "years", "Explicit multi-year sensitivity horizon."),
    ):
        raw = (deepcopy(manual[field]) if field in manual and manual[field].get("status") != "missing"
               else _assumption(value, field, detail + " Default calendar convention; editable before approval.", tier="stress"))
        if field not in manual or manual[field].get("status") == "missing":
            # A visible model convention, not a source-derived fact. It may be
            # used for this conditional calculation, but remains low-confidence
            # and must be replaced/reviewed before commercial approval.
            raw.update(
                status="scenario", unit=unit, confidence="low",
                provenance_tier="stress", usable_in_financial_model=True,
                method="Explicit editable conditional accounting default.",
                assumption=detail + " Illustrative default only; expert review required.",
            )
        if (raw.get("status") not in ("verified", "estimate", "scenario")
                or _number(raw.get("value")) is None
                or raw.get("usable_in_financial_model") is not True
                or not raw.get("confidence") or not raw.get("provenance_tier")
                or raw.get("scenario_id") not in (None, name)):
            raise ValueError("Conditional accounting input lacks explicit usable evidence: " + field)
        raw.update(value=value, unit=unit, scenario_id=name, intake_scenario=name)
        inputs[field] = raw

    variable_field = {
        "development": "development.product_cogs",
        "localization": "localization.manufacturing_service",
        "rights_acquisition": "rights_acquisition.product_cogs",
    }.get(route, "variable_cost_per_unit")
    variable = deepcopy(manual.get("variable_cost_per_unit")) if manual.get("variable_cost_per_unit") else _scenario_range_input(intake, name, variable_field)
    if variable is None:
        raise ValueError("Conditional scenario blocked: missing required route cost " + variable_field)
    if variable.get("usable_in_financial_model") is not True:
        raise ValueError("Conditional variable-cost input must be explicitly marked usable")
    if (not variable.get("unit") or not variable.get("confidence") or not variable.get("provenance_tier")
            or variable.get("scenario_id") != name):
        raise ValueError("Conditional variable-cost input lacks unit, confidence, provenance or scenario id")
    variable.update(
        unit="RUB_per_treatment_unit",
        prefill_basis="scenario_ranges" if variable.get("scenario_id") else variable.get("prefill_basis"),
        intake_scenario=name,
    )
    inputs["variable_cost_per_unit"] = variable

    royalty_field = {
        "licensing": "licensing.royalty",
        "rights_acquisition": "rights_acquisition.royalty",
    }.get(route)
    if royalty_field:
        royalty = deepcopy(manual.get("royalty_fraction")) if manual.get("royalty_fraction") else _scenario_range_input(intake, name, royalty_field)
        if royalty is None:
            raise ValueError("Conditional scenario blocked: missing required route cost " + royalty_field)
        if royalty.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional royalty input must be explicitly marked usable")
        if (not royalty.get("unit") or not royalty.get("confidence") or not royalty.get("provenance_tier")
                or royalty.get("scenario_id") != name):
            raise ValueError("Conditional royalty input lacks unit, confidence, provenance or scenario id")
        royalty.update(unit="fraction", intake_scenario=name)
    else:
        royalty = _assumption(
            0, "royalty_fraction", "No royalty in the own-development or contract-manufacturing route under this model.",
            tier="stress",
        )
        royalty.update(unit="fraction", scenario_id=name, intake_scenario=name)
    inputs["royalty_fraction"] = royalty

    fixed_field = {
        "development": "development.commercialization",
        "rights_acquisition": "rights_acquisition.commercialization",
    }.get(route, "fixed_annual_cost")
    fixed = deepcopy(manual.get("fixed_annual_cost")) if manual.get("fixed_annual_cost") else _scenario_range_input(intake, name, fixed_field)
    if fixed is None:
        raise ValueError("Conditional scenario blocked: missing required route cost " + fixed_field)
    if fixed.get("usable_in_financial_model") is not True:
        raise ValueError("Conditional fixed-cost input must be explicitly marked usable")
    if (not fixed.get("unit") or not fixed.get("confidence") or not fixed.get("provenance_tier")
            or fixed.get("scenario_id") != name):
        raise ValueError("Conditional fixed-cost input lacks unit, confidence, provenance or scenario id")
    fixed.update(unit="RUB_per_year", intake_scenario=name)
    inputs["fixed_annual_cost"] = fixed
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
        if amount is None:
            raise ValueError("Conditional scenario blocked: missing required route cost " + str(range_field or field))
        flows.append(_flow(field, owner, category or field, year, amount, conditional=conditional))
    upfront("regulatory", range_field="regulatory")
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
        transfer = _scenario_range_input(intake, name, "localization.technology_transfer_fee")
        if transfer is None:
            raise ValueError("Conditional scenario blocked: missing required route cost localization.technology_transfer_fee")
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
            if partner_cost_input is None:
                raise ValueError("Conditional scenario blocked: missing required route cost localization.production_cogs")
            partner_amount = _derived_amount(
                units * _v(partner_cost_input), "partner_production_cost", partner_cost_input,
                "Forecast treatment units × partner production COGS per treatment unit.",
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
    discount_rates = {owner: _grid("discount_rate", index) for owner in OWNERS}
    for record in discount_rates.values():
        record.update(scenario_id=name, intake_scenario=name)
    launch_probability = _grid("launch_probability", index)
    launch_probability.update(scenario_id=name, intake_scenario=name)
    case["cashflow_model"] = dict(currency="RUB", base_year=base_year, horizon_years=horizon + 1,
        money_basis="real", discount_rate_basis="real",
        tax_treatment={owner: "pre_tax" for owner in OWNERS},
        discount_rate=discount_rates,
        routes=dict(izvarino=ROUTE_CODES[route],
                    manufacturing_partner="contract_manufacturing" if route == "localization" else None),
        events=[dict(id="commercial_launch", parent_event_id=None, year=1,
                     conditional_probability=launch_probability)], cash_flows=flows)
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
    readiness = _mapping(_mapping(intake.get("scenario_ranges")).get("readiness"))
    if readiness.get("can_calculate_npv") is not True:
        blockers = deepcopy(readiness.get("calculation_blockers") or [])
        if not blockers:
            blockers = [{
                "scenario": name, "field": "scenario_ranges.readiness.can_calculate_npv",
                "reason": readiness.get("reason") or "Required scenario inputs are incomplete or not usable.",
            } for name in SCENARIOS]
        return {
            "schema": ROUTE_COMPARISON_SCHEMA, "conditional_policy": POLICY,
            "conditional_notice": NOTICE, "status": "blocked",
            "molecule": candidate.get("label"), "indication": candidate.get("indication"),
            "readiness": deepcopy(readiness), "blockers": blockers, "routes": {},
        }
    selected_scenario = intake.get("selected_forecast_scenario") or "base"
    manual = _manual_inputs(packet, selected_scenario)
    def accounting_value(field, default, unit):
        record = manual.get(field)
        # Intake deliberately marks the calendar settings missing until a user
        # chooses them. The conditional model has a visible, editable default
        # calendar convention; it is not a clinical or source-derived fact.
        if record is None or record.get("status") == "missing":
            return default
        if (record.get("status") not in ("verified", "estimate", "scenario")
                or _number(record.get("value")) is None
                or record.get("usable_in_financial_model") is not True
                or record.get("unit") != unit
                or not record.get("confidence") or not record.get("provenance_tier")
                or record.get("scenario_id") != selected_scenario):
            raise ValueError("Conditional accounting input lacks explicit usable evidence: " + field)
        return record["value"]
    start = accounting_value("base_year", (date.fromisoformat(as_of).year + 1 if as_of else date.today().year + 1), "calendar_year")
    years = accounting_value("horizon_years", 5, "years")
    start, years = int(start), int(years)
    base_year, horizon = start - 1, years
    if not 1900 <= base_year <= 2199 or not 1 <= horizon <= 29:
        raise ValueError("Недопустимый год или горизонт условного прогноза.")
    routes = {}
    try:
        for route in ROUTES:
            cases = {}
            for index, name in enumerate(SCENARIOS):
                cases[name] = _case(packet, intake, name, index, kind, route, base_year, horizon)
            routes[route] = {"cases": cases}
    except (KeyError, TypeError, ValueError) as exc:
        return {
            "schema": ROUTE_COMPARISON_SCHEMA, "conditional_policy": POLICY,
            "conditional_notice": NOTICE, "status": "blocked",
            "molecule": candidate.get("label"), "indication": candidate.get("indication"),
            "readiness": deepcopy(readiness),
            "blockers": [{"route": route, "scenario": name, "field": "conditional_model",
                          "reason": str(exc)}],
            "routes": {},
        }
    return {
        "schema": ROUTE_COMPARISON_SCHEMA, "conditional_policy": POLICY,
        "conditional_notice": NOTICE, "status": "ready",
        "molecule": candidate.get("label"), "indication": candidate.get("indication"),
        "readiness": deepcopy(readiness), "routes": routes,
    }


def validate_conditional_ledger(case, route, scenario):
    """Require usable signed scenario inputs and the recurring cost schedule to match."""
    context = _mapping(_mapping(case["candidate"].get("research_context")).get("conditional_model"))
    if context.get("policy_version") != POLICY or context.get("route") != route or context.get("scenario") != scenario:
        raise ValueError("Conditional policy, route or scenario mismatch")
    inputs = case["patient_forecast"]["inputs"]
    kind = case["candidate"]["review_decisions"]["kind"]
    intake = _mapping(_mapping(case["candidate"].get("research_context")).get("auto_finance_intake"))
    range_set = _mapping(intake.get("scenario_ranges"))
    readiness = _mapping(range_set.get("readiness"))
    scenario_set = _mapping(_mapping(range_set.get("scenarios")).get(scenario))
    if readiness.get("can_calculate_npv") is not True:
        raise ValueError("Conditional route NPV blocked: scenario-range readiness is incomplete")
    if scenario_set.get("usable_in_financial_model") is not True:
        raise ValueError("Conditional route NPV blocked: selected scenario is not usable in the financial model")

    required_inputs = (*REQUIRED[kind], *COMMON, *COSTS)
    if kind in ("chronic", "staged"):
        required_inputs += ("monthly_discontinuation_fraction",)
    required_inputs += ("base_year", "horizon_years")
    unit_by_field = {
        "existing_eligible": "patients",
        "new_eligible_annual": "patients_per_year",
        "eligible_episodes_annual": "episodes_per_year",
        "eligible_due_annual": "courses_per_year",
        "access_fraction": "fraction",
        "share_fraction": "fraction",
        "units_per_month": "packs_per_active_patient_month" if kind in ("chronic", "staged") else "packs_per_course",
        "duration_months": "months",
        "monthly_discontinuation_fraction": "fraction",
        "net_price_per_unit": "RUB_per_pack",
        "variable_cost_per_unit": "RUB_per_treatment_unit",
        "royalty_fraction": "fraction",
        "fixed_annual_cost": "RUB_per_year",
        "base_year": "calendar_year",
        "horizon_years": "years",
    }
    for field in required_inputs:
        record = _mapping(inputs.get(field))
        value = _number(record.get("value"))
        if value is None:
            raise ValueError("Conditional route NPV blocked: missing required forecast input " + field)
        if record.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional route NPV blocked: forecast input lacks explicit usable approval " + field)
        if record.get("status") not in {"verified", "estimate", "scenario"}:
            raise ValueError("Conditional route NPV blocked: unsupported forecast input status " + field)
        expected_unit = unit_by_field.get(field)
        if not record.get("unit") or (expected_unit and record.get("unit") != expected_unit):
            raise ValueError("Conditional route NPV blocked: forecast input unit missing or mismatched " + field)
        if not record.get("confidence") or not record.get("provenance_tier"):
            raise ValueError("Conditional route NPV blocked: forecast input lacks confidence or provenance " + field)
        if record.get("status") == "scenario" and not record.get("assumption"):
            raise ValueError("Conditional route NPV blocked: scenario rationale missing for " + field)
        if record.get("status") in {"verified", "estimate"} and not (
            record.get("source") and record.get("method")
        ):
            raise ValueError("Conditional route NPV blocked: source and method missing for " + field)
        if record.get("intake_scenario") not in (None, scenario):
            raise ValueError("Conditional route NPV blocked: scenario identifier mismatch for " + field)
        if record.get("scenario_id") != scenario or record.get("intake_scenario") != scenario:
            raise ValueError("Conditional route NPV blocked: forecast input belongs to a different scenario " + field)

    range_inputs = _mapping(scenario_set.get("inputs"))
    range_to_forecast = {
        "eligible_patients": "existing_eligible",
        "new_eligible_annual": "new_eligible_annual",
        "eligible_episodes_annual": "eligible_episodes_annual",
        "eligible_due_annual": "eligible_due_annual",
        "access_fraction": "access_fraction",
        "share_fraction": "share_fraction",
        "duration_months": "duration_months",
        "monthly_discontinuation_fraction": "monthly_discontinuation_fraction",
        "manufacturer_net_rub_per_pack": "net_price_per_unit",
    }
    if kind in ("chronic", "staged"):
        range_to_forecast["packs_per_treated_patient_year"] = "units_per_month"
    else:
        range_to_forecast["units_per_course"] = "units_per_month"
    for range_field, forecast_field in range_to_forecast.items():
        ranged = _mapping(range_inputs.get(range_field))
        actual = _mapping(inputs.get(forecast_field))
        if actual.get("prefill_basis") != "scenario_ranges":
            continue
        expected = _number(ranged.get("value"))
        if range_field == "packs_per_treated_patient_year" and expected is not None:
            expected /= 12
        if expected is None or actual.get("scenario_id") != scenario or not math.isclose(
            _v(actual), expected, rel_tol=1e-9, abs_tol=1e-8
        ):
            raise ValueError("Conditional route NPV blocked: forecast input no longer matches scenario range " + range_field)

    annual = calculate_forecast(kind, inputs)["annual_schedule"]
    model = case["cashflow_model"]
    for owner, rate in _mapping(model.get("discount_rate")).items():
        if _mapping(rate).get("status") != "missing" and _mapping(rate).get("usable_in_financial_model") is not True:
            raise ValueError("Conditional route NPV blocked: discount rate lacks explicit usable approval " + owner)
    for event in model.get("events") or []:
        probability = _mapping(event.get("conditional_probability"))
        if probability.get("status") != "missing" and probability.get("usable_in_financial_model") is not True:
            raise ValueError("Conditional route NPV blocked: event probability lacks explicit usable approval " + str(event.get("id")))
    for flow in model.get("cash_flows") or []:
        amount = _mapping(flow.get("amount"))
        if amount.get("status") != "missing":
            if amount.get("usable_in_financial_model") is not True:
                raise ValueError("Conditional route NPV blocked: cash-flow amount lacks explicit usable approval " + str(flow.get("id")))
            if amount.get("scenario_id") != scenario or amount.get("intake_scenario") != scenario:
                raise ValueError("Conditional route NPV blocked: cash-flow amount belongs to a different scenario " + str(flow.get("id")))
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
    partner_cost_input = _scenario_range_input(intake, scenario, "localization.production_cogs")
    if route == "localization" and partner_cost_input is None:
        raise ValueError("Conditional route NPV blocked: missing localization.production_cogs scenario input")
    for row in annual:
        year = row["year_index"] + 1
        variable = row["variable_manufacturing_cost"]
        expect("izvarino", "commercialization", year, row["fixed_annual_cost"])
        if route == "localization":
            expect("izvarino", "manufacturing_service", year, variable)
            expect("manufacturing_partner", "manufacturing_revenue", year, variable)
            partner_cost = row["treatment_units"] * _v(partner_cost_input)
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

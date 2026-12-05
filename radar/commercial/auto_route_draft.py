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


def _assumption(value, field, detail, *, source=None, tier="broad_stress_grid"):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("Non-finite conditional input: " + field)
    return {"value": value, "status": "scenario", "confidence": "low",
            "provenance_tier": tier, "policy_version": POLICY,
            "source": deepcopy(source), "method": detail,
            "assumption": NOTICE + " " + field + ": " + detail}


def _grid(field, index):
    values = GRID[field]
    return _assumption(values[index], field, "Explicit stress coordinates " + str(values) + "; not a measured range.")


def _v(record):
    return record["value"]


def _flow(identifier, owner, category, year, amount, *, conditional=False, transfer=None, inflow=False):
    return dict(id=identifier, owner=owner, category=category, year=year,
                direction="inflow" if inflow else "outflow", currency="RUB",
                amount=deepcopy(amount), conditional_on=deepcopy(CONDITION) if conditional else None,
                internal_transfer=transfer is not None, transaction_id=transfer)


def _manual_inputs(packet):
    source = _mapping(_mapping(packet.get("patient_forecast")).get("inputs"))
    candidate = _mapping(packet.get("candidate"))
    intake = _mapping(_mapping(candidate.get("research_context")).get("auto_finance_intake"))
    selected = intake.get("selected_forecast_scenario") or "base"
    prior = _mapping(_mapping(_mapping(intake.get("scenarios")).get(selected)).get("forecast_prefill"))
    prior_inputs = _mapping(prior.get("inputs"))
    # Preserve edits even when the editor retained the prefill provenance metadata.
    return {k: deepcopy(v) for k, v in source.items()
            if isinstance(v, dict) and v.get("value") is not None and v != prior_inputs.get(k)}


def _forecast_inputs(packet, intake, name, index, kind, start, horizon, route):
    scenario = _mapping(_mapping(intake.get("scenarios")).get(name))
    preferred = _mapping(_mapping(scenario.get("forecast_prefill")).get("inputs"))
    manual = _manual_inputs(packet)
    fields = (*REQUIRED[kind], *COMMON, *COSTS)
    if kind in ("chronic", "staged"):
        fields += ("monthly_discontinuation_fraction",)
    inputs = {}
    for field in fields:
        if field in ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost"):
            continue
        if field in manual:
            raw = manual[field]
            if raw.get("status") not in ("verified", "estimate", "scenario"):
                raise ValueError("Unsupported manual forecast evidence: " + field)
            inputs[field] = raw
            continue
        raw = preferred.get(field)
        if isinstance(raw, dict) and (field in ("access_fraction", "share_fraction") or kind == "chronic"):
            inputs[field] = deepcopy(raw)
            continue
        if field == "duration_months" and kind not in ("chronic", "staged"):
            inputs[field] = _assumption(1, field, "Single course accounting period, not clinical duration.")
        else:
            inputs[field] = _grid(field, index)
    # A comparable foreign exposure is only a price anchor. Apply explicit
    # low-confidence realization factors and the SAME model annual exposure;
    # never copy foreign list/payer price into observed Russian net.
    if (kind == "chronic" and "net_price_per_unit" not in manual
            and "net_price_per_unit" not in preferred):
        price_context = _mapping(intake.get("price_context"))
        band = _mapping(price_context.get("foreign_comparator_reference_band"))
        comparable = [row for row in band.get("observations", [])
                      if isinstance(row, dict) and row.get("basis") == "52_week_equivalents"
                      and row.get("status") == "reference_only"
                      and row.get("unit") == "RUB_per_exposure"
                      and _number(row.get("value")) is not None
                      and _number(row.get("value")) > 0 and row.get("source")]
        if comparable:
            values = sorted(_number(row["value"]) for row in comparable)
            anchor = (values[0], (values[0] + values[-1]) / 2, values[-1])[index]
            factor = (.35, .55, .75)[index]
            annual_units = 12 * _v(inputs["units_per_month"])
            if annual_units > 0:
                inputs["net_price_per_unit"] = _assumption(anchor * factor / annual_units,
                    "net_price_per_unit",
                    "Comparable foreign full-year exposure in RUB × hypothetical local net realization "
                    + str(factor) + " / (12 × model monthly dispensing units). Not Russian net.",
                    source=comparable, tier="comparable_reference")
    inputs.update(base_year=_assumption(start, "base_year", "First conditional launch calendar year."),
                  horizon_years=_assumption(horizon, "horizon_years", "Explicit multi-year sensitivity horizon."))
    price = _v(inputs["net_price_per_unit"])
    rate = _grid("partner_fee_fraction" if route == "localization" else "cogs_fraction", index)
    inputs["variable_cost_per_unit"] = deepcopy(manual.get("variable_cost_per_unit") or _assumption(
        price * _v(rate), "variable_cost_per_unit",
        "Scenario net price × " + str(_v(rate)) + " fixed RUB per model unit; " +
        ("contract manufacturing fee" if route == "localization" else "product COGS")))
    inputs["royalty_fraction"] = deepcopy(manual.get("royalty_fraction") if route == "licensing" else None) or (
        _grid("royalty_fraction", index) if route == "licensing" else
        _assumption(0, "royalty_fraction", "No separate royalty in this hypothetical non-licensing structure."))
    inputs["fixed_annual_cost"] = deepcopy(manual.get("fixed_annual_cost") or _grid("fixed_annual_cost", index))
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
    def upfront(field, category=None, owner="izvarino", year=0, conditional=False):
        flows.append(_flow(field, owner, category or field, year, _grid(field, index), conditional=conditional))
    upfront("regulatory")
    if route == "development":
        upfront("clinical_development")
    elif route == "licensing":
        upfront("license_upfront")
        upfront("license_milestone", year=1, conditional=True)
    elif route == "rights_acquisition":
        upfront("rights_acquisition")
        upfront("acquisition_milestone", year=1, conditional=True)
    else:
        transfer = _grid("technology_transfer_fee", index)
        flows.extend((_flow("transfer_paid", "izvarino", "technology_transfer_fee", 0, transfer, transfer="transfer"),
                      _flow("transfer_received", "manufacturing_partner", "technology_transfer_revenue", 0,
                            transfer, transfer="transfer", inflow=True)))
        upfront("partner_capex", "capex", "manufacturing_partner")
    for row in rows:
        y = row["year_index"] + 1
        units = row["treatment_units"]
        revenue = row["gross_net_price_revenue"]
        variable = row["variable_manufacturing_cost"]
        fixed = row["fixed_annual_cost"]
        if any(x is None for x in (units, revenue, variable, fixed)):
            raise ValueError("Conditional forecast requires complete volume and cost assumptions")
        cost = _assumption(variable, "operating_variable_cost",
                           "Forecast units × fixed RUB per model unit.", source=inputs["variable_cost_per_unit"])
        if route == "localization":
            tx = "manufacturing_" + str(y)
            flows.extend((_flow(tx + "_paid", "izvarino", "manufacturing_service", y, cost, conditional=True, transfer=tx),
                          _flow(tx + "_received", "manufacturing_partner", "manufacturing_revenue", y, cost,
                                conditional=True, transfer=tx, inflow=True)))
            partner_rate = _v(_grid("partner_cost_fraction", index))
            flows.append(_flow("partner_cogs_" + str(y), "manufacturing_partner", "production_cogs", y,
                _assumption(variable * partner_rate, "partner_production_cost",
                            "Contract manufacturing fee × " + str(partner_rate)), conditional=True))
        else:
            flows.append(_flow("product_cogs_" + str(y), "izvarino", "product_cogs", y, cost, conditional=True))
        flows.append(_flow("fixed_cost_" + str(y), "izvarino", "commercialization", y,
                          _assumption(fixed, "fixed_annual_cost", "Fixed annual operating cost.",
                                      source=inputs["fixed_annual_cost"]), conditional=True))
        if route == "licensing":
            flows.append(_flow("royalty_" + str(y), "izvarino", "royalty", y,
                _assumption(revenue * _v(inputs["royalty_fraction"]), "royalty",
                            "Forecast net sales × royalty rate.", source=inputs["royalty_fraction"]), conditional=True))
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
    manual = _manual_inputs(packet)
    start = manual.get("base_year", {}).get("value")
    years = manual.get("horizon_years", {}).get("value")
    base_year = int(start) - 1 if start is not None and isinstance(start, (int, float)) and int(start) == start else (date.fromisoformat(as_of).year + 1 if as_of else date.today().year + 1)
    horizon = int(years) if years is not None and isinstance(years, (int, float)) and int(years) == years else 5
    if not 1900 <= base_year <= 2199 or not 1 <= horizon <= 29:
        raise ValueError("Недопустимый год или горизонт условного прогноза.")
    return {"schema": ROUTE_COMPARISON_SCHEMA, "conditional_policy": POLICY, "conditional_notice": NOTICE,
            "molecule": candidate.get("label"), "indication": candidate.get("indication"),
            "routes": {route: {"cases": {name: _case(packet, intake, name, index, kind, route, base_year, horizon)
                        for index, name in enumerate(SCENARIOS)}} for route in ROUTES}}

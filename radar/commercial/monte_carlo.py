"""Monte Carlo sensitivity layer over the existing PharmaRadar finance engines.

The first prototype is deliberately synthetic. It samples explicit input
models, reuses patient_forecast and cashflow_engine, and compares the same
shared market draws across mutually exclusive routes. It is not a forecast
or an investment recommendation.
"""
from copy import deepcopy
from math import exp, isclose, isfinite, log
from random import Random
from statistics import NormalDist
from time import perf_counter


SCHEMA = "pharmaradar.commercial.monte_carlo.v1"
ROUTES = ("development", "licensing", "localization", "rights_acquisition")
OWNERS = ("izvarino", "manufacturing_partner")
LAUNCH_EVENT = "commercial_launch"
MAX_ITERATIONS = 10000

_REQUIRED_SHARED = {
    "existing_eligible", "new_cohort_ratio", "access_fraction", "share_fraction",
    "duration_months", "packs_per_treated_patient_year", "net_price_per_pack",
    "monthly_discontinuation_fraction", "launch_probability",
    "discount_rate_izvarino", "discount_rate_partner", "regulatory_cost",
}
_REQUIRED_ROUTE = {
    "development": {"clinical_development_cost", "cogs_ratio", "fixed_annual_cost"},
    "licensing": {"license_upfront", "license_milestone", "cogs_ratio",
                  "royalty_fraction", "fixed_annual_cost"},
    "localization": {"technology_transfer_fee", "partner_capex",
                     "manufacturing_service_ratio", "partner_cogs_ratio",
                     "fixed_annual_cost"},
    "rights_acquisition": {"rights_acquisition_upfront", "acquisition_milestone",
                           "cogs_ratio", "royalty_fraction", "fixed_annual_cost"},
}


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(name + ": expected a finite number")
    return float(value)


def _distribution_bounds(record, name):
    bounds = record.get("bounds")
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError(name + ".bounds: expected [minimum, maximum]")
    low, high = (_finite(bounds[0], name + ".bounds[0]"),
                 _finite(bounds[1], name + ".bounds[1]"))
    if low > high:
        raise ValueError(name + ".bounds: minimum exceeds maximum")
    return low, high


def _validate_distribution(record, name):
    if not isinstance(record, dict):
        raise ValueError(name + ": distribution definition is required")
    kind = record.get("distribution")
    parameters = record.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError(name + ".parameters: expected an object")
    low, high = _distribution_bounds(record, name)
    if not isinstance(record.get("unit"), str) or not record["unit"].strip():
        raise ValueError(name + ".unit: required")
    if not isinstance(record.get("assumption"), str) or not record["assumption"].strip():
        raise ValueError(name + ".assumption: required")
    source = record.get("source")
    if not isinstance(source, dict) or source.get("kind") != "synthetic_analyst_assumption":
        raise ValueError(name + ".source: prototype inputs must be explicitly synthetic")
    if kind == "triangular":
        a = _finite(parameters.get("low"), name + ".parameters.low")
        m = _finite(parameters.get("mode"), name + ".parameters.mode")
        b = _finite(parameters.get("high"), name + ".parameters.high")
        if not low <= a <= m <= b <= high:
            raise ValueError(name + ": triangular parameters must be ordered within bounds")
    elif kind == "beta_scaled":
        alpha = _finite(parameters.get("alpha"), name + ".parameters.alpha")
        beta = _finite(parameters.get("beta"), name + ".parameters.beta")
        if alpha <= 0 or beta <= 0:
            raise ValueError(name + ": beta alpha and beta must be positive")
    elif kind == "lognormal_truncated":
        median = _finite(parameters.get("median"), name + ".parameters.median")
        sigma = _finite(parameters.get("sigma"), name + ".parameters.sigma")
        if low <= 0 or median <= 0 or sigma <= 0:
            raise ValueError(name + ": truncated lognormal requires positive bounds, median and sigma")
    elif kind == "discrete":
        values, probabilities = parameters.get("values"), parameters.get("probabilities")
        if (not isinstance(values, list) or not values or
                not isinstance(probabilities, list) or len(values) != len(probabilities)):
            raise ValueError(name + ": discrete values and probabilities must be non-empty equal-length lists")
        numeric_values = [_finite(value, name + ".parameters.values") for value in values]
        numeric_probabilities = [_finite(value, name + ".parameters.probabilities") for value in probabilities]
        if any(value < low or value > high for value in numeric_values):
            raise ValueError(name + ": discrete value outside bounds")
        if any(value < 0 for value in numeric_probabilities) or not isclose(
                sum(numeric_probabilities), 1.0, rel_tol=0, abs_tol=1e-9):
            raise ValueError(name + ": discrete probabilities must be non-negative and sum to 1")
    elif kind == "constant":
        value = _finite(parameters.get("value"), name + ".parameters.value")
        if value < low or value > high:
            raise ValueError(name + ": constant value outside bounds")
    else:
        raise ValueError(name + ": unsupported distribution " + str(kind))
    return low, high


def _validate_spec(spec):
    if not isinstance(spec, dict) or spec.get("schema") != SCHEMA:
        raise ValueError("Expected Monte Carlo input schema " + SCHEMA)
    if spec.get("mode") != "synthetic":
        raise ValueError("The first prototype accepts synthetic inputs only")
    seed = spec.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= 2**32 - 1:
        raise ValueError("seed: expected an integer in 0..2^32-1")
    iterations = spec.get("iterations")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or not 1 <= iterations <= MAX_ITERATIONS:
        raise ValueError("iterations: expected an integer in 1.." + str(MAX_ITERATIONS))
    model = spec.get("model")
    if not isinstance(model, dict) or model.get("demand_kind") != "chronic":
        raise ValueError("model.demand_kind: prototype currently supports chronic forecast mechanics")
    base_year = model.get("cashflow_base_year")
    horizon = model.get("forecast_horizon_years")
    if isinstance(base_year, bool) or not isinstance(base_year, int) or not 1900 <= base_year <= 2199:
        raise ValueError("model.cashflow_base_year: expected an integer in 1900..2199")
    if isinstance(horizon, bool) or not isinstance(horizon, int) or not 1 <= horizon <= 20:
        raise ValueError("model.forecast_horizon_years: expected an integer in 1..20")
    if model.get("currency") != "RUB" or model.get("money_basis") != "real":
        raise ValueError("model: prototype requires RUB and a consistent real cash-flow basis")
    if model.get("launch_year_offset") != 1:
        raise ValueError("model.launch_year_offset: prototype requires launch at year 1")
    shared = spec.get("shared_distributions")
    if not isinstance(shared, dict):
        raise ValueError("shared_distributions: required")
    from .dossier import COMPARISON_ROUTES
    if tuple(COMPARISON_ROUTES) != ROUTES:
        raise ValueError("Monte Carlo route identifiers must match dossier.COMPARISON_ROUTES")
    missing = sorted(_REQUIRED_SHARED - set(shared))
    if missing:
        raise ValueError("Missing mandatory shared distributions: " + ", ".join(missing))
    for name, record in shared.items():
        _validate_distribution(record, "shared_distributions." + name)
    for field in ("new_cohort_ratio", "access_fraction", "share_fraction",
                  "monthly_discontinuation_fraction", "launch_probability",
                  "discount_rate_izvarino", "discount_rate_partner"):
        low, high = _distribution_bounds(shared[field], "shared_distributions." + field)
        if low < 0 or high > 1:
            raise ValueError("shared_distributions." + field + ": fraction bounds must be within 0..1")
    for field in ("existing_eligible", "duration_months",
                  "packs_per_treated_patient_year", "net_price_per_pack", "regulatory_cost"):
        low, high = _distribution_bounds(shared[field], "shared_distributions." + field)
        if low <= 0 and field != "regulatory_cost":
            raise ValueError("shared_distributions." + field + ": positive lower bound required")
        if field == "duration_months" and shared[field].get("integer") is not True:
            raise ValueError("shared_distributions.duration_months: whole-month sampling is required")
    route_distributions = spec.get("route_distributions")
    if not isinstance(route_distributions, dict) or set(route_distributions) != set(ROUTES):
        raise ValueError("route_distributions must define exactly the four dossier routes")
    for route in ROUTES:
        fields = route_distributions[route]
        if not isinstance(fields, dict):
            raise ValueError("route_distributions." + route + ": expected an object")
        absent = sorted(_REQUIRED_ROUTE[route] - set(fields))
        if absent:
            raise ValueError("Missing mandatory " + route + " distributions: " + ", ".join(absent))
        for name, record in fields.items():
            _validate_distribution(record, "route_distributions." + route + "." + name)
            if name.endswith("_ratio") or name == "royalty_fraction":
                low, high = _distribution_bounds(record, "route_distributions." + route + "." + name)
                if low < 0 or high > 1:
                    raise ValueError("route_distributions." + route + "." + name + ": ratio bounds must be within 0..1")
            elif _distribution_bounds(record, "route_distributions." + route + "." + name)[0] < 0:
                raise ValueError("route_distributions." + route + "." + name + ": cost bounds must be non-negative")
    for name in ("dependencies", "independence_assumptions"):
        rows = spec.get(name)
        if not isinstance(rows, list) or not rows:
            raise ValueError(name + ": explicit rationale is required")
        for index, row in enumerate(rows):
            if (not isinstance(row, dict) or not isinstance(row.get("name"), str)
                    or not row["name"].strip() or not isinstance(row.get("rationale"), str)
                    or not row["rationale"].strip()):
                raise ValueError(name + "[" + str(index) + "]: name and rationale are required")
            if name == "dependencies":
                _distribution_bounds(row, name + "[" + str(index) + "]")
                if (not isinstance(row.get("unit"), str) or not row["unit"].strip()
                        or not isinstance(row.get("assumption"), str) or not row["assumption"].strip()
                        or not isinstance(row.get("source"), dict)
                        or row["source"].get("kind") != "synthetic_analyst_assumption"):
                    raise ValueError(name + "[" + str(index) + "]: unit, bounds, synthetic source and assumption are required")
    return model, shared, route_distributions


def _sample_distribution(record, rng):
    kind, p = record["distribution"], record["parameters"]
    low, high = record["bounds"]
    if kind == "constant":
        value = float(p["value"])
    elif kind == "triangular":
        value = rng.triangular(float(p["low"]), float(p["high"]), float(p["mode"]))
    elif kind == "beta_scaled":
        value = float(low) + (float(high) - float(low)) * rng.betavariate(
            float(p["alpha"]), float(p["beta"])
        )
    elif kind == "discrete":
        value = rng.choices(p["values"], weights=p["probabilities"], k=1)[0]
    elif kind == "lognormal_truncated":
        normal = NormalDist()
        median, sigma = float(p["median"]), float(p["sigma"])
        lower = normal.cdf(log(float(low) / median) / sigma)
        upper = normal.cdf(log(float(high) / median) / sigma)
        u = lower + rng.random() * (upper - lower)
        u = min(1 - 1e-12, max(1e-12, u))
        value = median * exp(sigma * normal.inv_cdf(u))
    else:
        raise ValueError("Unsupported distribution " + str(kind))
    if record.get("integer") is True:
        value = int(round(value))
    if not float(low) <= float(value) <= float(high):
        raise ValueError("Sample escaped declared bounds")
    return float(value)


def _sample_map(definitions, rng):
    return {name: _sample_distribution(definitions[name], rng) for name in sorted(definitions)}


def _evidence(value, unit, assumption):
    return {
        "value": float(value), "unit": unit, "status": "scenario",
        "method": "Synthetic Monte Carlo draw from an explicitly declared distribution.",
        "assumption": assumption, "confidence": "very_low",
        "provenance_tier": "synthetic_analyst_assumption",
        "usable_in_financial_model": True,
    }


def _flow(identifier, owner, category, year, amount, *, conditional=False,
          transfer=None, inflow=False, assumption=None):
    return {
        "id": identifier, "owner": owner, "category": category, "year": int(year),
        "direction": "inflow" if inflow else "outflow", "currency": "RUB",
        "amount": _evidence(amount, "RUB", assumption or
                            ("Synthetic route cash-flow assumption: " + identifier)),
        "conditional_on": (
            {"event_id": LAUNCH_EVENT, "outcome": "success"} if conditional else None
        ),
        "internal_transfer": transfer is not None, "transaction_id": transfer,
    }


def _build_route_case(spec, shared, route, route_values):
    """Build one route from a shared market draw and its route-specific draw."""
    from .dossier import _ROUTE_ENGINE
    from .patient_cashflow_adapter import attach_patient_forecast_sales
    from .patient_forecast import calculate_forecast

    model_config = spec["model"]
    forecast_base = model_config["cashflow_base_year"] + model_config["launch_year_offset"]
    horizon = model_config["forecast_horizon_years"]
    if route in {"development", "licensing", "rights_acquisition"}:
        cogs_ratio = route_values["cogs_ratio"]
        variable_cost = shared["net_price_per_pack"] * cogs_ratio
        royalty = route_values.get("royalty_fraction", 0.0)
    else:
        variable_cost = shared["net_price_per_pack"] * route_values["manufacturing_service_ratio"]
        royalty = 0.0
    fixed_cost = route_values["fixed_annual_cost"]

    forecast_inputs = {
        "base_year": _evidence(forecast_base, "calendar_year", "Synthetic launch-year accounting convention."),
        "horizon_years": _evidence(horizon, "years", "Synthetic forecast horizon."),
        "existing_eligible": _evidence(shared["existing_eligible"], "patients",
                                       "Synthetic eligible opening cohort; not a Russian population estimate."),
        "new_eligible_annual": _evidence(shared["new_eligible_annual"], "patients_per_year",
                                         "Derived from opening cohort and an explicit new-cohort ratio."),
        "access_fraction": _evidence(shared["access_fraction"], "fraction",
                                     "Synthetic access assumption; not a measured reimbursement rate."),
        "share_fraction": _evidence(shared["share_fraction"], "fraction",
                                    "Synthetic prescribing-share assumption; not a measured market share."),
        "units_per_month": _evidence(shared["units_per_month"], "packs_per_active_patient_month",
                                     "Derived from annual pack-equivalents divided by 12."),
        "duration_months": _evidence(shared["duration_months"], "months",
                                     "Synthetic accounting duration; not a clinical protocol fact."),
        "net_price_per_unit": _evidence(shared["net_price_per_pack"], "RUB_per_pack",
                                        "Synthetic manufacturer-net price; not a quote or registered price."),
        "variable_cost_per_unit": _evidence(variable_cost, "RUB_per_treatment_unit",
                                            "Derived from net price and route-specific cost ratio."),
        "royalty_fraction": _evidence(royalty, "fraction_of_net_sales",
                                      "Synthetic route royalty assumption."),
        "fixed_annual_cost": _evidence(fixed_cost, "RUB_per_year",
                                       "Synthetic route fixed operating-cost assumption."),
        "monthly_discontinuation_fraction": _evidence(
            shared["monthly_discontinuation_fraction"], "fraction",
            "Synthetic persistence assumption; not a measured discontinuation rate."),
    }
    forecast = calculate_forecast(model_config["demand_kind"], forecast_inputs)
    if forecast["status"] != "complete":
        raise ValueError("Synthetic patient forecast unexpectedly incomplete: " +
                         ", ".join(forecast.get("missing_inputs") or []))

    base_year = model_config["cashflow_base_year"]
    cashflow_horizon = horizon + model_config["launch_year_offset"]
    route_codes = _ROUTE_ENGINE
    cashflow_model = {
        "currency": "RUB", "base_year": base_year, "horizon_years": cashflow_horizon,
        "money_basis": "real", "discount_rate_basis": "real",
        "tax_treatment": {owner: "pre_tax" for owner in OWNERS},
        "discount_rate": {
            "izvarino": _evidence(shared["discount_rate_izvarino"], "fraction_per_year",
                                  "Synthetic common company discount-rate assumption."),
            "manufacturing_partner": _evidence(shared["discount_rate_partner"], "fraction_per_year",
                                               "Synthetic common partner discount-rate assumption."),
        },
        "routes": {
            "izvarino": route_codes.get(route, "own_development"),
            "manufacturing_partner": "contract_manufacturing" if route == "localization" else None,
        },
        "events": [{
            "id": LAUNCH_EVENT, "parent_event_id": None, "year": 1,
            "conditional_probability": _evidence(
                shared["launch_probability"], "probability",
                "Synthetic analyst-assigned probability of commercial launch."),
        }],
        "cash_flows": [],
    }
    flows = cashflow_model["cash_flows"]

    def add(*args, **kwargs):
        flows.append(_flow(*args, **kwargs))

    add("regulatory", "izvarino", "regulatory", 0, shared["regulatory_cost"])
    if route == "development":
        add("clinical_development", "izvarino", "clinical_development", 0,
            route_values["clinical_development_cost"])
    elif route == "licensing":
        add("license_upfront", "izvarino", "license_upfront", 0,
            route_values["license_upfront"])
        add("license_milestone", "izvarino", "license_milestone", 1,
            route_values["license_milestone"], conditional=True)
    elif route == "localization":
        transfer_fee = route_values["technology_transfer_fee"]
        add("transfer_paid", "izvarino", "technology_transfer_fee", 0, transfer_fee,
            transfer="technology_transfer")
        add("transfer_received", "manufacturing_partner", "technology_transfer_revenue", 0,
            transfer_fee, transfer="technology_transfer", inflow=True)
        add("partner_capex", "manufacturing_partner", "capex", 0,
            route_values["partner_capex"])
    else:
        add("rights_acquisition", "izvarino", "rights_acquisition", 0,
            route_values["rights_acquisition_upfront"])
        add("acquisition_milestone", "izvarino", "acquisition_milestone", 1,
            route_values["acquisition_milestone"], conditional=True)

    for row in forecast["annual_schedule"]:
        year = int(row["calendar_year"]) - base_year
        units = float(row["treatment_units"])
        if route == "localization":
            service = units * variable_cost
            transfer_id = "manufacturing_service_" + str(year)
            add(transfer_id + "_paid", "izvarino", "manufacturing_service", year,
                service, conditional=True, transfer=transfer_id)
            add(transfer_id + "_received", "manufacturing_partner", "manufacturing_revenue", year,
                service, conditional=True, transfer=transfer_id, inflow=True)
            partner_cost = units * shared["net_price_per_pack"] * route_values["partner_cogs_ratio"]
            add("partner_cogs_" + str(year), "manufacturing_partner", "production_cogs",
                year, partner_cost, conditional=True)
        else:
            cogs = units * variable_cost
            add("product_cogs_" + str(year), "izvarino", "product_cogs", year,
                cogs, conditional=True)
        add("commercialization_" + str(year), "izvarino", "commercialization", year,
            fixed_cost, conditional=True)
        if route in {"licensing", "rights_acquisition"}:
            royalty_amount = float(row["gross_net_price_revenue"]) * royalty
            add("royalty_" + str(year), "izvarino", "royalty", year,
                royalty_amount, conditional=True)

    integrated_model = attach_patient_forecast_sales(
        cashflow_model, forecast, currency="RUB", treatment_unit="pack_equivalent",
        price_basis="per_treatment_unit", launch_event_id=LAUNCH_EVENT,
    )
    return {"forecast": forecast, "cashflow_model": integrated_model}


def _with_launch_probability(model, probability):
    result = deepcopy(model)
    for event in result["events"]:
        if event.get("id") == LAUNCH_EVENT:
            event["conditional_probability"]["value"] = float(probability)
            return result
    raise ValueError("Missing commercial launch event")


def _owner_result(result, owner):
    perspective = result["perspectives"][owner]
    if perspective["status"] != "complete":
        return None
    metrics = perspective["metrics"]
    return {
        "status": "complete", "expected_npv": metrics["expected_npv"],
        "probability_positive_npv": metrics["probability_positive_npv"],
        "npv_p10": metrics["npv_p10"], "npv_p50": metrics["npv_p50"],
        "npv_p90": metrics["npv_p90"], "npv_basis": metrics["npv_basis"],
    }


def _weighted_quantile(pairs, quantile):
    ordered = sorted((float(value), float(weight)) for value, weight in pairs if weight > 0)
    if not ordered:
        return None
    total = sum(weight for _, weight in ordered)
    threshold = total * quantile
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative + 1e-12 >= threshold:
            return value
    return ordered[-1][0]


def _aggregate(accumulator):
    successful = accumulator["successful_simulations"]
    if successful == 0:
        return {
            "status": "failed", "successful_simulations": 0,
            "failed_simulations": accumulator["failed_simulations"],
            "blockers": accumulator["errors"],
        }
    weights = accumulator["weighted_npvs"]
    return {
        "status": "complete" if accumulator["failed_simulations"] == 0 else "partial",
        "expected_npv": sum(accumulator["expected_npvs"]) / successful,
        "probability_positive_npv": accumulator["positive_probability"] / successful,
        "npv_p10": _weighted_quantile(weights, 0.10),
        "npv_p50": _weighted_quantile(weights, 0.50),
        "npv_p90": _weighted_quantile(weights, 0.90),
        "successful_simulations": successful,
        "failed_simulations": accumulator["failed_simulations"],
        "blockers": accumulator["errors"],
        "npv_basis": "Monte Carlo over assumption draws with exact launch-event paths",
    }


def run_monte_carlo(spec):
    """Run synthetic Monte Carlo draws and exact launch-event path integration."""
    started = perf_counter()
    try:
        model_config, shared_definitions, route_definitions = _validate_spec(spec)
    except (TypeError, ValueError, KeyError) as exc:
        return {
            "schema": SCHEMA, "status": "blocked",
            "seed": spec.get("seed") if isinstance(spec, dict) else None,
            "iterations_requested": spec.get("iterations") if isinstance(spec, dict) else None,
            "successful_simulations": 0, "blockers": [str(exc)], "routes": {},
        }

    from .cashflow_engine import calculate as calculate_cashflow

    rng = Random(spec["seed"])
    accumulators = {
        route: {
            owner: {
                "expected_npvs": [], "positive_probability": 0.0,
                "weighted_npvs": [], "successful_simulations": 0,
                "failed_simulations": 0, "errors": [],
            }
            for owner in OWNERS
        }
        for route in ROUTES
    }
    sample_trace = []
    for iteration in range(spec["iterations"]):
        shared = _sample_map(shared_definitions, rng)
        shared["new_eligible_annual"] = shared["existing_eligible"] * shared["new_cohort_ratio"]
        shared["units_per_month"] = shared["packs_per_treated_patient_year"] / 12.0
        draw_trace = {
            "iteration": iteration + 1,
            "shared_inputs": {key: shared[key] for key in sorted(shared)},
            "derived_inputs": {
                "new_eligible_annual": shared["new_eligible_annual"],
                "units_per_month": shared["units_per_month"],
            },
            "route_inputs": {}, "routes": {},
        }
        for route in ROUTES:
            route_values = _sample_map(route_definitions[route], rng)
            draw_trace["route_inputs"][route] = deepcopy(route_values)
            try:
                case = _build_route_case(spec, shared, route, route_values)
                probability = shared["launch_probability"]
                base_result = calculate_cashflow(case["cashflow_model"])
                success_result = calculate_cashflow(_with_launch_probability(case["cashflow_model"], 1.0))
                failure_result = calculate_cashflow(_with_launch_probability(case["cashflow_model"], 0.0))
                pending = {}
                for owner in OWNERS:
                    base_owner = _owner_result(base_result, owner)
                    if base_owner is None:
                        continue
                    success_owner = _owner_result(success_result, owner)
                    failure_owner = _owner_result(failure_result, owner)
                    if success_owner is None or failure_owner is None:
                        raise ValueError(route + "/" + owner + ": event path is incomplete")
                    expected_from_paths = (
                        probability * success_owner["expected_npv"] +
                        (1 - probability) * failure_owner["expected_npv"]
                    )
                    positive_from_paths = (
                        probability * (1.0 if success_owner["expected_npv"] > 0 else 0.0) +
                        (1 - probability) * (1.0 if failure_owner["expected_npv"] > 0 else 0.0)
                    )
                    if not isclose(base_owner["expected_npv"], expected_from_paths,
                                   rel_tol=1e-9, abs_tol=1e-5):
                        raise ArithmeticError("Launch event probability was not applied exactly once to expected NPV")
                    if not isclose(base_owner["probability_positive_npv"], positive_from_paths,
                                   rel_tol=1e-9, abs_tol=1e-9):
                        raise ArithmeticError("Launch event probability was not applied exactly once to P(NPV>0)")
                    pending[owner] = {
                        "base": base_owner, "success": success_owner, "failure": failure_owner,
                    }
                for owner, record in pending.items():
                    accumulator = accumulators[route][owner]
                    base_owner = record["base"]
                    success_owner = record["success"]
                    failure_owner = record["failure"]
                    accumulator["expected_npvs"].append(base_owner["expected_npv"])
                    accumulator["positive_probability"] += base_owner["probability_positive_npv"]
                    accumulator["weighted_npvs"].append((success_owner["expected_npv"], probability))
                    accumulator["weighted_npvs"].append((failure_owner["expected_npv"], 1 - probability))
                    accumulator["successful_simulations"] += 1
                    if iteration < 3:
                        draw_trace["routes"].setdefault(route, {})[owner] = {
                            "expected_npv": base_owner["expected_npv"],
                            "success_npv": success_owner["expected_npv"],
                            "failure_npv": failure_owner["expected_npv"],
                            "probability_positive_npv": base_owner["probability_positive_npv"],
                        }
            except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
                for owner in OWNERS:
                    if owner == "manufacturing_partner" and route != "localization":
                        continue
                    accumulator = accumulators[route][owner]
                    accumulator["failed_simulations"] += 1
                    if len(accumulator["errors"]) < 5:
                        accumulator["errors"].append(
                            "iteration " + str(iteration + 1) + ": " + str(exc)
                        )
        if iteration < 3:
            sample_trace.append(draw_trace)

    routes_output = {}
    for route in ROUTES:
        company = _aggregate(accumulators[route]["izvarino"])
        partner = _aggregate(accumulators[route]["manufacturing_partner"])
        partner_output = (
            partner if partner["successful_simulations"] or partner["failed_simulations"] else
            {"status": "not_modelled", "successful_simulations": 0}
        )
        route_status = company["status"]
        if route == "localization" and partner_output["status"] != "complete":
            route_status = "partial" if partner_output["successful_simulations"] else "failed"
        routes_output[route] = {
            **company, "status": route_status,
            "perspectives": {
                "izvarino": company,
                "manufacturing_partner": partner_output,
            },
        }
    all_complete = all(
        routes_output[route]["status"] == "complete" and
        (route != "localization" or routes_output[route]["perspectives"]["manufacturing_partner"]["status"] == "complete")
        for route in ROUTES
    )
    any_success = any(
        routes_output[route]["successful_simulations"] > 0 for route in ROUTES
    )
    elapsed_ms = (perf_counter() - started) * 1000
    return {
        "schema": SCHEMA, "status": "complete" if all_complete else ("partial" if any_success else "failed"),
        "mode": "synthetic", "label": spec.get("label"),
        "seed": spec["seed"], "iterations_requested": spec["iterations"],
        "successful_simulations": min(
            [routes_output[route]["successful_simulations"] for route in ROUTES] +
            [routes_output["localization"]["perspectives"]["manufacturing_partner"]["successful_simulations"]]
        ),
        "runtime_ms": round(elapsed_ms, 3),
        "iterations_per_second": round(spec["iterations"] / (elapsed_ms / 1000), 2) if elapsed_ms else None,
        "common_random_numbers": {
            "enabled": True,
            "shared_fields": sorted(shared_definitions),
            "description": "One shared market draw per iteration is reused unchanged across all four routes.",
        },
        "event_treatment": {
            "event_id": LAUNCH_EVENT, "method": "exact_two_path_integration",
            "description": "The sampled launch probability weights success and failure paths once; no second Bernoulli draw is made.",
        },
        "conditional_on_model": True,
        "interpretation": "All probabilities and quantiles are conditional on the explicitly selected synthetic analyst distributions; they are not empirical forecasts.",
        "dependencies": deepcopy(spec["dependencies"]),
        "independence_assumptions": deepcopy(spec["independence_assumptions"]),
        "distribution_manifest": {
            "shared": deepcopy(shared_definitions),
            "routes": deepcopy(route_definitions),
        },
        "routes": routes_output,
        "sample_trace": sample_trace,
        "limitations": [
            "The prototype supports one independent commercial_launch event; nested or competing event graphs remain in cashflow_engine and are not yet sampled as uncertain inputs.",
            "Only chronic patient-forecast mechanics are supported in this first pass.",
            "The result is a sensitivity distribution over assumptions plus exact launch outcomes, not a calibrated real-world probability forecast.",
            "Route feasibility, rights, manufacturing capacity and expert approvals are not inferred by this synthetic model.",
            "Manufacturing-partner NPV is reported separately and is never added to Izvarino NPV.",
        ],
    }


def run_sensitivity(spec, field, replacement_distribution):
    """Re-run with one shared distribution changed and the same seed."""
    if not isinstance(field, str) or field not in (spec.get("shared_distributions") or {}):
        return {"schema": SCHEMA, "status": "blocked", "blockers": ["Sensitivity field must be a shared input."]}
    baseline = run_monte_carlo(spec)
    revised_spec = deepcopy(spec)
    revised_spec["shared_distributions"][field] = deepcopy(replacement_distribution)
    revised = run_monte_carlo(revised_spec)
    if baseline.get("status") == "blocked" or revised.get("status") == "blocked":
        return {"schema": SCHEMA, "status": "blocked", "field": field,
                "baseline": baseline, "revised": revised}
    delta = {}
    for route in ROUTES:
        before = baseline["routes"][route].get("expected_npv")
        after = revised["routes"][route].get("expected_npv")
        delta[route] = None if before is None or after is None else after - before
    return {
        "schema": SCHEMA, "status": "complete" if revised["status"] == "complete" else revised["status"],
        "field": field, "same_seed": spec["seed"],
        "baseline_expected_npv": {
            route: baseline["routes"][route].get("expected_npv") for route in ROUTES
        },
        "revised_expected_npv": {
            route: revised["routes"][route].get("expected_npv") for route in ROUTES
        },
        "delta_expected_npv": delta,
        "baseline_probability_positive_npv": {
            route: baseline["routes"][route].get("probability_positive_npv") for route in ROUTES
        },
        "revised_probability_positive_npv": {
            route: revised["routes"][route].get("probability_positive_npv") for route in ROUTES
        },
        "assumption_change": {
            "from": deepcopy(spec["shared_distributions"][field]),
            "to": deepcopy(replacement_distribution),
            "interpretation": "Paired comparison with the same seed and common random numbers; conditional on both analyst-selected distributions.",
        },
    }


def _dist(kind, parameters, unit, bounds, assumption, *, integer=False):
    result = {
        "distribution": kind, "parameters": parameters, "unit": unit,
        "bounds": list(bounds),
        "source": {"kind": "synthetic_analyst_assumption", "reference": "MC-SYNTH-2026-01"},
        "assumption": assumption,
    }
    if integer:
        result["integer"] = True
    return result


def synthetic_example_spec(*, seed=20261208, iterations=500):
    """Return a fully labelled synthetic input model for reproducible QA."""
    shared = {
        "existing_eligible": _dist(
            "lognormal_truncated", {"median": 1000, "sigma": 0.45}, "patients", (100, 10000),
            "Synthetic opening eligible cohort; no Russian denominator or clinical subgroup evidence is asserted."),
        "new_cohort_ratio": _dist(
            "beta_scaled", {"alpha": 2, "beta": 18}, "fraction_of_opening_cohort_per_year", (0, 0.30),
            "Synthetic disjoint annual new-cohort ratio; used only to derive new_eligible_annual."),
        "access_fraction": _dist(
            "beta_scaled", {"alpha": 5, "beta": 9}, "fraction", (0.05, 0.80),
            "Synthetic access fraction; not a measured reimbursement or availability rate."),
        "share_fraction": _dist(
            "beta_scaled", {"alpha": 2, "beta": 8}, "fraction", (0.01, 0.60),
            "Synthetic prescribing share; not a measured market share."),
        "duration_months": _dist(
            "discrete", {"values": [6, 12, 24], "probabilities": [0.20, 0.60, 0.20]},
            "months", (6, 24), "Synthetic accounting duration choices; not a trial regimen.", integer=True),
        "packs_per_treated_patient_year": _dist(
            "triangular", {"low": 6, "mode": 12, "high": 24},
            "pack_equivalents_per_patient_52_weeks", (6, 24),
            "Synthetic annual dispensing intensity; not a verified SKU or clinical regimen."),
        "net_price_per_pack": _dist(
            "lognormal_truncated", {"median": 10000, "sigma": 0.35}, "RUB_per_pack", (1000, 100000),
            "Synthetic manufacturer-net price; not a quote, registered price or observed net price."),
        "monthly_discontinuation_fraction": _dist(
            "beta_scaled", {"alpha": 2, "beta": 48}, "fraction", (0.001, 0.15),
            "Synthetic monthly persistence loss; not a measured discontinuation rate."),
        "launch_probability": _dist(
            "beta_scaled", {"alpha": 6, "beta": 4}, "probability", (0.05, 0.95),
            "Synthetic analyst-assigned probability of commercial launch; not a clinical or regulatory estimate."),
        "discount_rate_izvarino": _dist(
            "triangular", {"low": 0.12, "mode": 0.18, "high": 0.25},
            "fraction_per_year", (0.12, 0.25), "Synthetic real discount-rate assumption shared across routes."),
        "discount_rate_partner": _dist(
            "triangular", {"low": 0.12, "mode": 0.18, "high": 0.25},
            "fraction_per_year", (0.12, 0.25), "Synthetic real discount-rate assumption shared across routes for the partner perspective."),
        "regulatory_cost": _dist(
            "triangular", {"low": 8000000, "mode": 20000000, "high": 50000000},
            "RUB_total", (8000000, 50000000), "Synthetic common regulatory budget assumption, not an approved budget."),
    }
    routes = {
        "development": {
            "clinical_development_cost": _dist(
                "triangular", {"low": 50000000, "mode": 120000000, "high": 300000000},
                "RUB_total", (50000000, 300000000), "Synthetic development budget, not an approved clinical plan."),
            "cogs_ratio": _dist(
                "beta_scaled", {"alpha": 4, "beta": 6}, "fraction_of_net_price", (0.05, 0.65),
                "Synthetic product COGS ratio; absolute COGS is derived from sampled net price."),
            "fixed_annual_cost": _dist(
                "triangular", {"low": 5000000, "mode": 15000000, "high": 30000000},
                "RUB_per_year", (5000000, 30000000), "Synthetic annual commercialization budget."),
        },
        "licensing": {
            "license_upfront": _dist(
                "triangular", {"low": 20000000, "mode": 80000000, "high": 200000000},
                "RUB_total", (20000000, 200000000), "Synthetic license upfront, not a quote or signed term."),
            "license_milestone": _dist(
                "triangular", {"low": 10000000, "mode": 40000000, "high": 100000000},
                "RUB_per_milestone", (10000000, 100000000), "Synthetic launch milestone, not a contract term."),
            "cogs_ratio": _dist(
                "beta_scaled", {"alpha": 4, "beta": 6}, "fraction_of_net_price", (0.05, 0.65),
                "Synthetic product COGS ratio; absolute COGS is derived from sampled net price."),
            "royalty_fraction": _dist(
                "beta_scaled", {"alpha": 2, "beta": 18}, "fraction_of_net_sales", (0.03, 0.20),
                "Synthetic royalty rate, not a market quote or contract term."),
            "fixed_annual_cost": _dist(
                "triangular", {"low": 5000000, "mode": 15000000, "high": 30000000},
                "RUB_per_year", (5000000, 30000000), "Synthetic annual licensing/commercialization cost."),
        },
        "localization": {
            "technology_transfer_fee": _dist(
                "triangular", {"low": 10000000, "mode": 40000000, "high": 100000000},
                "RUB_total", (10000000, 100000000), "Synthetic technology-transfer fee, not a quote or contract term."),
            "partner_capex": _dist(
                "triangular", {"low": 15000000, "mode": 60000000, "high": 150000000},
                "RUB_total", (15000000, 150000000), "Synthetic partner capex, not an engineering estimate."),
            "manufacturing_service_ratio": _dist(
                "beta_scaled", {"alpha": 4, "beta": 6}, "fraction_of_net_price", (0.10, 0.60),
                "Synthetic manufacturing-service fee ratio; absolute fee is derived from sampled net price."),
            "partner_cogs_ratio": _dist(
                "beta_scaled", {"alpha": 4, "beta": 6}, "fraction_of_net_price", (0.20, 0.80),
                "Synthetic partner production COGS ratio; absolute cost is derived from sampled net price."),
            "fixed_annual_cost": _dist(
                "triangular", {"low": 5000000, "mode": 15000000, "high": 30000000},
                "RUB_per_year", (5000000, 30000000), "Synthetic annual commercialization budget."),
        },
        "rights_acquisition": {
            "rights_acquisition_upfront": _dist(
                "triangular", {"low": 50000000, "mode": 200000000, "high": 500000000},
                "RUB_total", (50000000, 500000000), "Synthetic rights acquisition payment, not a valuation or quote."),
            "acquisition_milestone": _dist(
                "triangular", {"low": 15000000, "mode": 60000000, "high": 150000000},
                "RUB_total", (15000000, 150000000), "Synthetic acquisition milestone, not a contract term."),
            "cogs_ratio": _dist(
                "beta_scaled", {"alpha": 4, "beta": 6}, "fraction_of_net_price", (0.05, 0.65),
                "Synthetic product COGS ratio; absolute COGS is derived from sampled net price."),
            "royalty_fraction": _dist(
                "beta_scaled", {"alpha": 2, "beta": 18}, "fraction_of_net_sales", (0.03, 0.20),
                "Synthetic royalty rate, not a market quote or contract term."),
            "fixed_annual_cost": _dist(
                "triangular", {"low": 5000000, "mode": 15000000, "high": 30000000},
                "RUB_per_year", (5000000, 30000000), "Synthetic annual commercialization budget."),
        },
    }
    return {
        "schema": SCHEMA, "mode": "synthetic",
        "label": "SYNTHETIC ONLY — no molecule-specific source facts or approvals",
        "seed": seed, "iterations": iterations,
        "model": {
            "demand_kind": "chronic", "cashflow_base_year": 2026,
            "forecast_horizon_years": 5, "launch_year_offset": 1,
            "currency": "RUB", "money_basis": "real",
        },
        "shared_distributions": shared, "route_distributions": routes,
        "dependencies": [
            {"name": "new_eligible_annual", "formula": "existing_eligible × new_cohort_ratio",
             "unit": "patients_per_year", "bounds": [0, 3000],
             "source": {"kind": "synthetic_analyst_assumption", "reference": "MC-SYNTH-2026-01"},
             "assumption": "Derived annual disjoint cohort; not measured incidence.",
             "rationale": "Annual new cohorts are modelled as disjoint from the opening cohort and scale with the same synthetic population size."},
            {"name": "units_per_month", "formula": "packs_per_treated_patient_year ÷ 12",
             "unit": "packs_per_active_patient_month", "bounds": [0.5, 2.0],
             "source": {"kind": "synthetic_analyst_assumption", "reference": "MC-SYNTH-2026-01"},
             "assumption": "Accounting conversion from annual pack-equivalents; not a verified regimen.",
             "rationale": "Converts annual pack-equivalents to the monthly dispensing rate expected by patient_forecast."},
            {"name": "route variable costs", "formula": "net_price_per_pack × route-specific cost ratio",
             "unit": "RUB_per_treatment_unit", "bounds": [50, 80000],
             "source": {"kind": "synthetic_analyst_assumption", "reference": "MC-SYNTH-2026-01"},
             "assumption": "Derived absolute costs inherit price uncertainty and a synthetic route-specific ratio.",
             "rationale": "Absolute unit COGS/service costs move with the shared price draw; the cost ratio is the independent route-specific uncertainty."},
            {"name": "commercial launch", "formula": "one event with sampled conditional_probability",
             "unit": "probability", "bounds": [0.05, 0.95],
             "source": {"kind": "synthetic_analyst_assumption", "reference": "MC-SYNTH-2026-01"},
             "assumption": "Synthetic analyst-assigned probability; not a clinical or regulatory estimate.",
             "rationale": "The cashflow engine evaluates success and failure paths exactly; Monte Carlo does not draw a second Bernoulli outcome."},
        ],
        "independence_assumptions": [
            {"name": "new_cohort_ratio ⟂ existing_eligible",
             "rationale": "The ratio is a synthetic annual flow rate while existing_eligible is an opening stock; no joint calibration data exists."},
            {"name": "access_fraction ⟂ share_fraction",
             "rationale": "Access reflects availability/reimbursement while share reflects prescriber uptake; no joint calibration data exists in this synthetic prototype."},
            {"name": "duration_months ⟂ monthly_discontinuation_fraction",
             "rationale": "The accounting duration cap and persistence loss are distinct model drivers; their empirical dependence is unknown and is not invented."},
            {"name": "launch_probability ⟂ route costs",
             "rationale": "No calibrated link between launch probability and route budgets is available; this is a simplifying conditional-model assumption."},
            {"name": "discount_rate_izvarino ⟂ discount_rate_partner",
             "rationale": "The two economic owners have separate capital perspectives; independent rates are a transparent synthetic assumption, while each owner's rate is held common across routes."},
            {"name": "route-specific cost ratios are independent across routes",
             "rationale": "Routes are mutually exclusive alternatives with separate synthetic cost assumptions; shared price, cohort, access, share, launch probability and discount rates are held common."},
        ],
    }

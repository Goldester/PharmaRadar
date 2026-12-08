"""Runnable synthetic four-route Monte Carlo example (QA ONLY).

Run from the repository root:
    python examples/monte_carlo_synthetic.py
"""
from copy import deepcopy
import json

from radar.commercial.monte_carlo import run_monte_carlo


SYNTHETIC_SOURCE = {"kind": "synthetic", "label": "Monte Carlo fixture v1"}


def evidence(value, unit, assumption):
    return {
        "value": value, "status": "scenario", "unit": unit,
        "assumption": assumption, "usable_in_financial_model": True,
        "provenance_tier": "synthetic", "confidence": "very_low",
    }


def flow(flow_id, owner, category, year, amount, *, conditional=False,
         internal_transfer=False, transaction_id=None, direction="outflow"):
    return {
        "id": flow_id, "owner": owner, "category": category,
        "year": year, "direction": direction, "currency": "RUB",
        "amount": evidence(amount, "RUB", "Synthetic route-ledger amount; QA ONLY."),
        "conditional_on": (
            {"event_id": "commercial_launch", "outcome": "success"} if conditional else None
        ),
        "internal_transfer": internal_transfer, "transaction_id": transaction_id,
    }


def forecast_inputs():
    return {
        "base_year": evidence(2027, "calendar_year", "Synthetic valuation year."),
        "horizon_years": evidence(4, "years", "Synthetic five-year horizon, indexes 0 through 4."),
        "existing_eligible": evidence(1000, "patients", "Synthetic opening eligible cohort."),
        "new_eligible_annual": evidence(100, "patients_per_year", "Synthetic annual incident cohort."),
        "access_fraction": evidence(0.45, "fraction", "Synthetic treatment access assumption."),
        "share_fraction": evidence(0.20, "fraction", "Synthetic prescribing share assumption."),
        "units_per_month": evidence(1, "packs_per_patient_course", "One synthetic pack per one-time course."),
        "duration_months": evidence(1, "months", "One-time course accounting period."),
        "net_price_per_unit": evidence(10000, "RUB_per_patient_course", "Synthetic manufacturer net price."),
        "variable_cost_per_unit": evidence(0, "RUB_per_patient_course", "Zero in this QA fixture; nonzero product COGS must be represented by explicit owner-specific cash-flow lines because the patient-sales adapter transfers revenue only."),
        "royalty_fraction": evidence(0, "fraction", "Zero in this QA fixture; nonzero royalties must be represented by explicit owner-specific cash-flow lines because the patient-sales adapter transfers revenue only."),
        "fixed_annual_cost": evidence(0, "RUB_per_year", "Zero in this QA fixture; nonzero fixed operating costs must be represented by explicit owner-specific cash-flow lines because the patient-sales adapter transfers revenue only."),
    }


def route_case(route_code, flows, *, partner=False):
    return {
        "forecast_kind": "one_time",
        "forecast_inputs": forecast_inputs(),
        "integration": {
            "currency": "RUB", "treatment_unit": "patient_course",
            "price_basis": "per_treatment_unit", "launch_event_id": "commercial_launch",
        },
        "feasibility_status": "not_evaluated",
        "cashflow_model": {
            "currency": "RUB", "base_year": 2027, "horizon_years": 4,
            "money_basis": "nominal", "discount_rate_basis": "nominal",
            "tax_treatment": {
                "izvarino": "pre_tax", "manufacturing_partner": "pre_tax",
            },
            "discount_rate": {
                "izvarino": evidence(0.15, "fraction", "Synthetic nominal discount rate."),
                "manufacturing_partner": (
                    evidence(0.15, "fraction", "Synthetic partner discount rate.")
                    if partner else
                    {"value": None, "status": "missing", "missing_reason": "Partner route not modelled."}
                ),
            },
            "routes": {
                "izvarino": route_code,
                "manufacturing_partner": "contract_manufacturing" if partner else None,
            },
            "events": [{
                "id": "commercial_launch", "parent_event_id": None, "year": 0,
                "conditional_probability": evidence(
                    0.65, "fraction", "Synthetic conditional commercial-launch probability."
                ),
            }],
            "cash_flows": flows,
        },
    }


def build_synthetic_model(*, seed=20261208, simulations=2500):
    routes = {
        "development": route_case("own_development", [
            flow("clinical_development", "izvarino", "clinical_development", 0, 100000000),
            flow("regulatory", "izvarino", "regulatory", 0, 15000000),
            flow("commercialization_cost", "izvarino", "commercialization", 0, 4000000, conditional=True),
        ]),
        "licensing": route_case("license_in", [
            flow("license_upfront", "izvarino", "license_upfront", 0, 45000000),
            flow("license_milestone", "izvarino", "license_milestone", 1, 20000000, conditional=True),
            flow("commercialization_cost", "izvarino", "commercialization", 0, 4000000, conditional=True),
        ]),
        "localization": route_case("own_development", [
            flow("technology_transfer_fee", "izvarino", "technology_transfer_fee", 0, 35000000,
                 internal_transfer=True, transaction_id="transfer-1"),
            flow("manufacturing_service", "izvarino", "manufacturing_service", 1, 2000000,
                 conditional=True, internal_transfer=True, transaction_id="service-1"),
            flow("commercialization_cost", "izvarino", "commercialization", 0, 4000000, conditional=True),
            flow("technology_transfer_revenue", "manufacturing_partner", "technology_transfer_revenue",
                 0, 35000000, internal_transfer=True, transaction_id="transfer-1", direction="inflow"),
            flow("manufacturing_revenue", "manufacturing_partner", "manufacturing_revenue",
                 1, 2000000, conditional=True, internal_transfer=True,
                 transaction_id="service-1", direction="inflow"),
            flow("partner_capex", "manufacturing_partner", "capex", 0, 55000000),
            flow("partner_materials", "manufacturing_partner", "materials", 1, 3000000, conditional=True),
            flow("partner_labor", "manufacturing_partner", "labor", 1, 1000000, conditional=True),
        ], partner=True),
        "rights_acquisition": route_case("rights_acquisition", [
            flow("rights_acquisition", "izvarino", "rights_acquisition", 0, 120000000),
            flow("acquisition_milestone", "izvarino", "acquisition_milestone", 1, 40000000, conditional=True),
            flow("commercialization_cost", "izvarino", "commercialization", 0, 4000000, conditional=True),
        ]),
    }

    def variable(variable_id, target, distribution, parameters, unit, bounds,
                 assumption, dependence, scope="*"):
        item = {
            "id": variable_id, "target": target, "routes": scope,
            "distribution": distribution, "parameters": parameters,
            "unit": unit, "bounds": bounds,
            "source": deepcopy(SYNTHETIC_SOURCE), "assumption": assumption,
            "confidence": "very_low", "dependence": deepcopy(dependence),
        }
        return item

    independent = lambda peers, rationale: {
        "type": "independent", "independent_of": peers, "rationale": rationale,
    }
    demand_group = {
        "type": "shared_uniform", "group": "demand_penetration",
        "rationale": "Synthetic positive rank dependence: a stronger latent market-maturity draw raises both the eligible opening cohort and access.",
    }
    commercial_group = {
        "type": "shared_uniform", "group": "commercial_scale",
        "rationale": "Synthetic positive rank dependence: higher-price market draws are paired with higher commercialization investment.",
    }
    variables = [
        variable("existing_eligible", {"kind": "forecast_input", "field": "existing_eligible"},
                 "triangular", {"low": 800, "mode": 1000, "high": 1200},
                 "patients", [800, 1200], "Synthetic opening eligible cohort; not a sourced Russian denominator.",
                 demand_group),
        variable("access_fraction", {"kind": "forecast_input", "field": "access_fraction"},
                 "triangular", {"low": 0.30, "mode": 0.45, "high": 0.60},
                 "fraction", [0, 1], "Synthetic access sensitivity; not an observed market-access rate.",
                 demand_group),
        variable("new_eligible_annual", {"kind": "forecast_input", "field": "new_eligible_annual"},
                 "triangular", {"low": 60, "mode": 100, "high": 140},
                 "patients_per_year", [60, 140],
                 "Synthetic annual incident cohort; independent of the opening stock by fixture design.",
                 independent(["existing_eligible", "access_fraction"],
                             "Opening stock and annual inflow are separate synthetic quantities; no shared denominator is assumed.")),
        variable("share_fraction", {"kind": "forecast_input", "field": "share_fraction"},
                 "triangular", {"low": 0.10, "mode": 0.20, "high": 0.30},
                 "fraction", [0, 1],
                 "Synthetic prescribing share; independent of cohort size/access because it represents a separate competitive allocation assumption.",
                 independent(["existing_eligible", "new_eligible_annual", "access_fraction"],
                             "Competitive prescribing allocation is modelled separately from the eligible-patient pool and access.")),
        variable("net_price_per_unit", {"kind": "forecast_input", "field": "net_price_per_unit"},
                 "triangular", {"low": 8000, "mode": 10000, "high": 12000},
                 "RUB_per_patient_course", [8000, 12000],
                 "Synthetic net price; not a product quote, FAS ceiling or observed manufacturer price.",
                 commercial_group),
        variable("commercialization_cost", {"kind": "cashflow_amount", "flow_id": "commercialization_cost"},
                 "triangular", {"low": 3000000, "mode": 4000000, "high": 5000000},
                 "RUB", [3000000, 5000000],
                 "Synthetic launch-linked commercialization spend.",
                 commercial_group),
        variable("discount_rate", {"kind": "discount_rate", "owner": "izvarino"},
                 "triangular", {"low": 0.12, "mode": 0.15, "high": 0.18},
                 "fraction", [0, 1],
                 "Synthetic nominal discount rate; independent of commercial and clinical draws.",
                 independent(["existing_eligible", "access_fraction", "share_fraction",
                              "net_price_per_unit", "launch_probability"],
                             "The fixture treats capital-market discounting as independent of disease-market inputs and the launch event.")),
        variable("launch_probability", {"kind": "event_probability", "event_id": "commercial_launch"},
                 "triangular", {"low": 0.50, "mode": 0.65, "high": 0.80},
                 "fraction", [0, 1],
                 "Synthetic conditional commercial-launch probability; not a clinical or regulatory estimate.",
                 independent(["existing_eligible", "access_fraction", "share_fraction",
                              "net_price_per_unit", "discount_rate"],
                             "The synthetic event-probability draw is independent of the market and discount-rate factors.")),
        variable("development_cost", {"kind": "cashflow_amount", "flow_id": "clinical_development"},
                 "triangular", {"low": 80000000, "mode": 100000000, "high": 120000000},
                 "RUB", [80000000, 120000000],
                 "Synthetic development-cost sensitivity.",
                 independent(["launch_probability", "net_price_per_unit"],
                             "The synthetic development budget is drawn independently of commercial price and launch outcome."),
                 ["development"]),
        variable("license_upfront", {"kind": "cashflow_amount", "flow_id": "license_upfront"},
                 "triangular", {"low": 35000000, "mode": 45000000, "high": 55000000},
                 "RUB", [35000000, 55000000],
                 "Synthetic licensing upfront payment.",
                 independent(["launch_probability", "net_price_per_unit"],
                             "Synthetic transaction terms are independent of launch outcome and product price."),
                 ["licensing"]),
        variable("partner_capex", {"kind": "cashflow_amount", "flow_id": "partner_capex"},
                 "triangular", {"low": 40000000, "mode": 55000000, "high": 70000000},
                 "RUB", [40000000, 70000000],
                 "Synthetic localization partner capex.",
                 independent(["launch_probability", "net_price_per_unit"],
                             "Synthetic partner capacity investment is independent of launch outcome and product price."),
                 ["localization"]),
        variable("rights_acquisition_cost", {"kind": "cashflow_amount", "flow_id": "rights_acquisition"},
                 "triangular", {"low": 90000000, "mode": 120000000, "high": 150000000},
                 "RUB", [90000000, 150000000],
                 "Synthetic rights-acquisition payment.",
                 independent(["launch_probability", "net_price_per_unit"],
                             "Synthetic acquisition terms are independent of launch outcome and product price."),
                 ["rights_acquisition"]),
    ]
    return {
        "schema": "pharmaradar.commercial.monte_carlo.v1",
        "model_label": "Synthetic four-route market and NPV prototype — QA ONLY",
        "data_classification": "synthetic",
        "seed": seed,
        "simulations": simulations,
        "gate": {
            "can_calculate_npv": True, "identity_approved": True,
            "commercial_approved": True, "input_digest_valid": True,
            "fixture_only": True,
        },
        "event_sampling": {
            "type": "independent_uniforms",
            "rationale": "Root launch-event uniforms are independent of all market variables; child events, if present, would be attempted only after parent success.",
        },
        "variables": variables,
        "routes": routes,
    }


def main():
    model = build_synthetic_model()
    baseline = run_monte_carlo(model)
    sensitivity_model = deepcopy(model)
    price = next(item for item in sensitivity_model["variables"] if item["id"] == "net_price_per_unit")
    price["parameters"] = {"low": 9600, "mode": 12000, "high": 14400}
    price["bounds"] = [9600, 14400]
    price["assumption"] += " Sensitivity: shift the full net-price distribution upward by 20%."
    sensitivity = run_monte_carlo(sensitivity_model)
    summary = {
        "classification": "synthetic / QA ONLY",
        "seed": model["seed"],
        "simulations": model["simulations"],
        "baseline": baseline,
        "net_price_plus_20_percent": sensitivity,
        "expected_npv_delta_by_route": {
            route: {
                owner: (
                    sensitivity["routes"][route]["perspectives"][owner]["expected_npv"]
                    - baseline["routes"][route]["perspectives"][owner]["expected_npv"]
                )
                for owner in baseline["routes"][route]["perspectives"]
            }
            for route in baseline["routes"]
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

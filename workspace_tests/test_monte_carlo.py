"""Regression tests for the explicit Monte Carlo overlay."""
from copy import deepcopy
import unittest

from examples.monte_carlo_synthetic import build_synthetic_model
from radar.commercial.cashflow_engine import calculate as calculate_cashflow
from radar.commercial.monte_carlo import run_monte_carlo
from radar.commercial.patient_cashflow_adapter import attach_patient_forecast_sales
from radar.commercial.patient_forecast import calculate_forecast


def _scope_includes(spec, route_id):
    scope = spec.get("routes", ["*"])
    return scope == "*" or route_id in scope


def _target_record(route, target):
    kind = target["kind"]
    if kind == "forecast_input":
        return route["forecast_inputs"][target["field"]]
    if kind == "discount_rate":
        return route["cashflow_model"]["discount_rate"][target["owner"]]
    if kind == "event_probability":
        return next(e for e in route["cashflow_model"]["events"] if e["id"] == target["event_id"])["conditional_probability"]
    if kind == "cashflow_amount":
        return next(f for f in route["cashflow_model"]["cash_flows"] if f["id"] == target["flow_id"])["amount"]
    raise AssertionError(kind)


def _constantize(model, *, launch_probability=1.0):
    for spec in model["variables"]:
        if spec["id"] == "launch_probability":
            value = launch_probability
        elif spec["distribution"] == "triangular":
            value = spec["parameters"]["mode"]
        elif spec["distribution"] == "uniform":
            value = (spec["parameters"]["low"] + spec["parameters"]["high"]) / 2
        elif spec["distribution"] == "discrete":
            value = spec["parameters"]["values"][0]
        else:
            value = spec["parameters"]["value"]
        spec["distribution"] = "constant"
        spec["parameters"] = {"value": value}
        spec["bounds"] = [value, value]
    return model


def _apply_constant_specs(model, route_id, route):
    for spec in model["variables"]:
        if _scope_includes(spec, route_id):
            record = _target_record(route, spec["target"])
            record["value"] = spec["parameters"]["value"]
            record["status"] = "scenario"
            record["assumption"] = spec["assumption"]
            record["usable_in_financial_model"] = True


def _ordinary_npv(model, route_id):
    route = deepcopy(model["routes"][route_id])
    _apply_constant_specs(model, route_id, route)
    forecast = calculate_forecast(route["forecast_kind"], route["forecast_inputs"])
    integrated = attach_patient_forecast_sales(
        route["cashflow_model"], forecast,
        currency=route["integration"]["currency"],
        treatment_unit=route["integration"]["treatment_unit"],
        price_basis=route["integration"]["price_basis"],
        launch_event_id=route["integration"]["launch_event_id"],
    )
    return calculate_cashflow(integrated)


class MonteCarloTests(unittest.TestCase):
    def test_seed_reproduces_metrics_and_route_comparisons(self):
        model = build_synthetic_model(seed=91, simulations=250)
        first = run_monte_carlo(model)
        second = run_monte_carlo(model)
        self.assertEqual(first["routes"], second["routes"])
        self.assertEqual(first["paired_route_comparisons"], second["paired_route_comparisons"])
        self.assertEqual(first["variables"], second["variables"])
        self.assertEqual(first["successful_simulations"], 250)

    def test_constant_inputs_match_the_ordinary_cashflow_engine(self):
        model = _constantize(build_synthetic_model(seed=92, simulations=3), launch_probability=1.0)
        ordinary = _ordinary_npv(model, "development")
        result = run_monte_carlo(model)
        monte_carlo_npv = result["routes"]["development"]["perspectives"]["izvarino"]["expected_npv"]
        deterministic_npv = ordinary["perspectives"]["izvarino"]["metrics"]["expected_npv"]
        self.assertAlmostEqual(monte_carlo_npv, deterministic_npv, places=6)
        self.assertEqual(result["routes"]["development"]["perspectives"]["izvarino"]["npv_p10"], deterministic_npv)
        self.assertEqual(result["routes"]["development"]["perspectives"]["izvarino"]["npv_p90"], deterministic_npv)

    def test_event_probability_is_sampled_once_not_weighted_twice(self):
        model = build_synthetic_model(seed=93, simulations=4000)
        model["routes"] = {"development": model["routes"]["development"]}
        model["variables"] = [
            spec for spec in model["variables"]
            if _scope_includes(spec, "development")
        ]
        for spec in model["variables"]:
            if spec["id"] == "development_cost":
                spec["distribution"] = "constant"
                spec["parameters"] = {"value": 100000}
                spec["bounds"] = [100000, 100000]
            elif spec["id"] == "commercialization_cost":
                spec["distribution"] = "constant"
                spec["parameters"] = {"value": 50000}
                spec["bounds"] = [50000, 50000]
            elif spec["id"] == "launch_probability":
                spec["distribution"] = "constant"
                spec["parameters"] = {"value": 0.5}
                spec["bounds"] = [0.5, 0.5]
            elif spec["distribution"] == "triangular":
                spec["distribution"] = "constant"
                spec["parameters"] = {"value": spec["parameters"]["mode"]}
                spec["bounds"] = [spec["parameters"]["value"], spec["parameters"]["value"]]
        regulatory = next(
            flow for flow in model["routes"]["development"]["cashflow_model"]["cash_flows"]
            if flow["id"] == "regulatory"
        )
        regulatory["amount"]["value"] = 0
        regulatory["amount"]["assumption"] = "Zeroed in the isolated Bernoulli regression test."
        ordinary = _ordinary_npv(model, "development")
        result = run_monte_carlo(model)
        perspective = result["routes"]["development"]["perspectives"]["izvarino"]
        event = result["routes"]["development"]["event_outcomes"]["commercial_launch"]
        self.assertGreater(perspective["probability_positive_npv"], 0.45)
        self.assertLess(perspective["probability_positive_npv"], 0.55)
        self.assertGreater(event["success_rate_when_attempted"], 0.45)
        self.assertLess(event["success_rate_when_attempted"], 0.55)
        self.assertAlmostEqual(
            perspective["expected_npv"],
            ordinary["perspectives"]["izvarino"]["metrics"]["expected_npv"],
            delta=150000,
        )
        self.assertEqual(perspective["successful_simulations"], 4000)

    def test_common_random_numbers_cancel_shared_market_and_event_draws(self):
        model = build_synthetic_model(seed=94, simulations=300)
        model["routes"] = {
            "development": model["routes"]["development"],
            "development_clone": deepcopy(model["routes"]["development"]),
        }
        model["routes"]["development_clone"]["cashflow_model"]["cash_flows"][0]["amount"]["value"] += 1000000
        model["variables"] = [spec for spec in model["variables"] if spec.get("routes", ["*"]) == "*"]
        result = run_monte_carlo(model)
        comparison = result["paired_route_comparisons"][0]
        self.assertEqual(comparison["route_a"], "development")
        self.assertEqual(comparison["route_b"], "development_clone")
        self.assertEqual(comparison["difference_p10"], -1000000)
        self.assertEqual(comparison["difference_p50"], -1000000)
        self.assertEqual(comparison["difference_p90"], -1000000)
        self.assertTrue(comparison["common_random_numbers"])

    def test_one_significant_assumption_changes_the_distribution(self):
        model = _constantize(build_synthetic_model(seed=95, simulations=10), launch_probability=1.0)
        baseline = run_monte_carlo(model)
        higher_price = deepcopy(model)
        price = next(spec for spec in higher_price["variables"] if spec["id"] == "net_price_per_unit")
        price["parameters"] = {"value": 12000}
        price["bounds"] = [12000, 12000]
        sensitivity = run_monte_carlo(higher_price)
        self.assertGreater(
            sensitivity["routes"]["development"]["perspectives"]["izvarino"]["expected_npv"],
            baseline["routes"]["development"]["perspectives"]["izvarino"]["expected_npv"],
        )

    def test_missing_required_input_and_false_readiness_remain_blocked(self):
        missing = build_synthetic_model(seed=96, simulations=10)
        missing["routes"]["development"]["forecast_inputs"]["existing_eligible"].update(
            value=None, status="missing", missing_reason="Deliberately missing for regression."
        )
        with self.assertRaisesRegex(ValueError, "Monte Carlo blocked"):
            run_monte_carlo(missing)

        unready = build_synthetic_model(seed=97, simulations=10)
        unready["gate"]["can_calculate_npv"] = False
        with self.assertRaisesRegex(ValueError, "Monte Carlo blocked"):
            run_monte_carlo(unready)

    def test_dependence_must_be_declared(self):
        model = build_synthetic_model(seed=98, simulations=10)
        model["variables"][0].pop("dependence")
        with self.assertRaisesRegex(ValueError, "dependence"):
            run_monte_carlo(model)


if __name__ == "__main__":
    unittest.main()

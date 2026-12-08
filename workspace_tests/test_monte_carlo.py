"""Regression tests for the synthetic Monte Carlo prototype."""
from copy import deepcopy
import unittest

from radar.commercial.cashflow_engine import calculate as calculate_cashflow
from radar.commercial.monte_carlo import (
    _build_route_case,
    run_monte_carlo,
    run_sensitivity,
    synthetic_example_spec,
)


def _constant(record, value):
    result = deepcopy(record)
    result["distribution"] = "constant"
    result["parameters"] = {"value": value}
    result["bounds"] = [value, value]
    return result


def _constantize(spec):
    result = deepcopy(spec)
    for record in result["shared_distributions"].values():
        kind = record["distribution"]
        p = record["parameters"]
        low, high = record["bounds"]
        if kind == "triangular":
            value = p["mode"]
        elif kind == "beta_scaled":
            value = low + (high - low) * p["alpha"] / (p["alpha"] + p["beta"])
        elif kind == "lognormal_truncated":
            value = p["median"]
        elif kind == "discrete":
            value = p["values"][p["probabilities"].index(max(p["probabilities"]))]
        else:
            value = p["value"]
        record.update(_constant(record, int(round(value)) if record.get("integer") else value))
    for route in result["route_distributions"].values():
        for record in route.values():
            kind = record["distribution"]
            p = record["parameters"]
            low, high = record["bounds"]
            if kind == "triangular":
                value = p["mode"]
            elif kind == "beta_scaled":
                value = low + (high - low) * p["alpha"] / (p["alpha"] + p["beta"])
            elif kind == "lognormal_truncated":
                value = p["median"]
            elif kind == "discrete":
                value = p["values"][p["probabilities"].index(max(p["probabilities"]))]
            else:
                value = p["value"]
            record.update(_constant(record, int(round(value)) if record.get("integer") else value))
    return result


def _trace_shared(trace):
    return {**trace["shared_inputs"], **trace["derived_inputs"]}


class MonteCarloTests(unittest.TestCase):
    def test_seed_reproducibility_and_common_random_numbers(self):
        spec = synthetic_example_spec(seed=4812026, iterations=24)
        first = run_monte_carlo(spec)
        second = run_monte_carlo(spec)
        self.assertEqual(first["status"], "complete", first.get("routes"))
        self.assertEqual(first["seed"], 4812026)
        self.assertEqual(first["successful_simulations"], 24)
        self.assertTrue(first["common_random_numbers"]["enabled"])
        self.assertEqual(first["common_random_numbers"]["shared_fields"],
                         sorted(spec["shared_distributions"]))
        self.assertEqual(first["routes"], second["routes"])
        self.assertEqual(first["sample_trace"], second["sample_trace"])
        self.assertGreater(first["runtime_ms"], 0)
        self.assertEqual(len(first["sample_trace"]), 3)
        for trace in first["sample_trace"]:
            self.assertEqual(set(trace["routes"]), {
                "development", "licensing", "localization", "rights_acquisition",
            })
            self.assertIn("existing_eligible", trace["shared_inputs"])
            self.assertIn("access_fraction", trace["shared_inputs"])
            self.assertIn("launch_probability", trace["shared_inputs"])
        for route in first["routes"].values():
            self.assertLessEqual(route["npv_p10"], route["npv_p50"])
            self.assertLessEqual(route["npv_p50"], route["npv_p90"])
            self.assertEqual(route["successful_simulations"], 24)

    def test_launch_event_probability_is_applied_exactly_once(self):
        spec = _constantize(synthetic_example_spec(seed=17, iterations=1))
        spec["shared_distributions"]["launch_probability"] = _constant(
            spec["shared_distributions"]["launch_probability"], 0.25
        )
        result = run_monte_carlo(spec)
        self.assertEqual(result["status"], "complete", result)
        trace = result["sample_trace"][0]
        shared = _trace_shared(trace)
        route_inputs = trace["route_inputs"]["development"]
        case = _build_route_case(spec, shared, "development", route_inputs)
        ordinary = calculate_cashflow(case["cashflow_model"])
        observed = trace["routes"]["development"]["izvarino"]
        self.assertAlmostEqual(
            ordinary["perspectives"]["izvarino"]["metrics"]["expected_npv"],
            observed["expected_npv"], places=5,
        )
        self.assertAlmostEqual(
            observed["expected_npv"],
            0.25 * observed["success_npv"] + 0.75 * observed["failure_npv"],
            places=5,
        )
        self.assertAlmostEqual(
            observed["probability_positive_npv"],
            0.25 * (observed["success_npv"] > 0) +
            0.75 * (observed["failure_npv"] > 0),
            places=9,
        )

    def test_fixed_inputs_match_ordinary_cashflow_engine(self):
        spec = _constantize(synthetic_example_spec(seed=2026, iterations=3))
        spec["shared_distributions"]["launch_probability"] = _constant(
            spec["shared_distributions"]["launch_probability"], 1.0
        )
        result = run_monte_carlo(spec)
        self.assertEqual(result["status"], "complete", result)
        trace = result["sample_trace"][0]
        case = _build_route_case(
            spec, _trace_shared(trace), "development",
            trace["route_inputs"]["development"],
        )
        ordinary = calculate_cashflow(case["cashflow_model"])
        expected = ordinary["perspectives"]["izvarino"]["metrics"]["expected_npv"]
        self.assertAlmostEqual(result["routes"]["development"]["expected_npv"], expected, places=5)
        self.assertAlmostEqual(result["routes"]["development"]["npv_p10"], expected, places=5)
        self.assertAlmostEqual(result["routes"]["development"]["npv_p50"], expected, places=5)
        self.assertAlmostEqual(result["routes"]["development"]["npv_p90"], expected, places=5)

    def test_missing_mandatory_input_preserves_blocking(self):
        spec = synthetic_example_spec(seed=1, iterations=5)
        del spec["shared_distributions"]["net_price_per_pack"]
        result = run_monte_carlo(spec)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["successful_simulations"], 0)
        self.assertEqual(result["routes"], {})
        self.assertTrue(any("net_price_per_pack" in item for item in result["blockers"]))

    def test_out_of_bounds_mandatory_fraction_blocks_before_simulation(self):
        spec = synthetic_example_spec(seed=3, iterations=5)
        spec["shared_distributions"]["access_fraction"]["bounds"] = [0.05, 1.2]
        result = run_monte_carlo(spec)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["successful_simulations"], 0)
        self.assertTrue(any("access_fraction" in item for item in result["blockers"]))

    def test_price_assumption_sensitivity_uses_paired_seed(self):
        spec = synthetic_example_spec(seed=71, iterations=80)
        revised = deepcopy(spec["shared_distributions"]["net_price_per_pack"])
        revised["parameters"]["median"] *= 1.25
        result = run_sensitivity(spec, "net_price_per_pack", revised)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["same_seed"], 71)
        for route in ("development", "licensing", "localization", "rights_acquisition"):
            self.assertGreater(result["delta_expected_npv"][route], 0, route)

    def test_every_distribution_has_unit_bounds_and_synthetic_basis(self):
        spec = synthetic_example_spec()
        for record in spec["shared_distributions"].values():
            self.assertTrue(record["unit"])
            self.assertEqual(len(record["bounds"]), 2)
            self.assertEqual(record["source"]["kind"], "synthetic_analyst_assumption")
            self.assertTrue(record["assumption"])
        for route in spec["route_distributions"].values():
            for record in route.values():
                self.assertTrue(record["unit"])
                self.assertEqual(len(record["bounds"]), 2)
                self.assertEqual(record["source"]["kind"], "synthetic_analyst_assumption")
                self.assertTrue(record["assumption"])
        self.assertTrue(spec["dependencies"])
        self.assertTrue(spec["independence_assumptions"])


if __name__ == "__main__":
    unittest.main()

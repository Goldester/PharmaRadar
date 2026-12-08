"""Regression tests for the explicit Monte Carlo overlay."""
from copy import deepcopy
import json
import unittest

from examples.monte_carlo_synthetic import build_synthetic_model
from radar.commercial.cashflow_engine import calculate as calculate_cashflow
from radar.commercial.monte_carlo import _apply_variable, run_monte_carlo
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
    def test_variable_provenance_tier_distinguishes_source_synthetic_and_assumption(self):
        model = build_synthetic_model(seed=117, simulations=10)
        variables = {item["id"]: item for item in model["variables"]}
        variables["existing_eligible"]["source"] = {
            "kind": "primary_source", "title": "Synthetic test source record",
            "url": "https://example.invalid/evidence",
        }
        variables["access_fraction"]["source"] = None
        variables["new_eligible_annual"]["source"] = "https://example.invalid/annual-cohort"
        result = run_monte_carlo(model)
        tiers = {item["id"]: item["provenance_tier"] for item in result["variables"]}
        self.assertEqual(tiers["existing_eligible"], "source")
        self.assertEqual(tiers["access_fraction"], "analyst_assumption")
        self.assertEqual(tiers["new_eligible_annual"], "source")
        self.assertEqual(tiers["share_fraction"], "synthetic")

        route = deepcopy(model["routes"]["development"])
        _apply_variable(route, "development", variables["access_fraction"], 0.4)
        assumption_record = _target_record(route, variables["access_fraction"]["target"])
        self.assertEqual(assumption_record["provenance_tier"], "analyst_assumption")
        self.assertNotIn("source", assumption_record)
        self.assertNotIn("method", assumption_record)

    def test_empty_source_references_cannot_be_mislabeled_as_evidence(self):
        for source in ("", "   ", {}, {"kind": "primary_source"},
                       {"kind": "synthetic", "label": "  "}):
            with self.subTest(source=source):
                model = build_synthetic_model(seed=118, simulations=2)
                variable = next(
                    item for item in model["variables"]
                    if item["id"] == "net_price_per_unit"
                )
                variable["source"] = source
                with self.assertRaisesRegex(ValueError, "source"):
                    run_monte_carlo(model)

    def test_synthetic_fixture_zeros_forecast_costs_not_transferred_to_cashflow(self):
        model = build_synthetic_model(seed=119, simulations=2)
        for route_id, route in model["routes"].items():
            for field in ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost"):
                with self.subTest(route=route_id, field=field):
                    self.assertEqual(route["forecast_inputs"][field]["value"], 0)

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
        event_ci = event["success_rate_when_attempted_ci95_wilson"]
        self.assertEqual(len(event_ci), 2)
        self.assertLessEqual(event_ci[0], event["success_rate_when_attempted"])
        self.assertGreaterEqual(event_ci[1], event["success_rate_when_attempted"])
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
        self.assertEqual(comparison["difference_p10"], 1000000)
        self.assertEqual(comparison["difference_p50"], 1000000)
        self.assertEqual(comparison["difference_p90"], 1000000)
        self.assertTrue(comparison["common_random_numbers"])

    def test_one_significant_assumption_changes_the_distribution(self):
        model = _constantize(build_synthetic_model(seed=95, simulations=10), launch_probability=1.0)
        baseline = run_monte_carlo(model)
        higher_price = deepcopy(model)
        price = next(spec for spec in higher_price["variables"] if spec["id"] == "net_price_per_unit")
        price["parameters"] = {"value": 12000}
        price["bounds"] = [12000, 12000]
        sensitivity = run_monte_carlo(higher_price)
        for route_id, route_result in baseline["routes"].items():
            for owner, metrics_before in route_result["perspectives"].items():
                metrics_after = sensitivity["routes"][route_id]["perspectives"][owner]
                if owner == "izvarino":
                    self.assertGreater(
                        metrics_after["expected_npv"], metrics_before["expected_npv"],
                        msg=f"{route_id}/{owner} should benefit from a 20% price increase",
                    )
                else:
                    self.assertAlmostEqual(
                        metrics_after["expected_npv"], metrics_before["expected_npv"], places=6,
                        msg=f"{route_id}/{owner} should not receive manufacturer net-price revenue",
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

    def test_duplicate_event_ids_are_rejected_before_sampling(self):
        model = build_synthetic_model(seed=101, simulations=10)
        events = model["routes"]["development"]["cashflow_model"]["events"]
        events.append(deepcopy(events[0]))
        with self.assertRaisesRegex(ValueError, "duplicate event ID"):
            run_monte_carlo(model)

    def test_event_probability_must_be_in_unit_interval(self):
        model = build_synthetic_model(seed=102, simulations=10)
        event = model["routes"]["development"]["cashflow_model"]["events"][0]
        event["conditional_probability"]["value"] = 1.01
        with self.assertRaisesRegex(ValueError, "probability must be between 0 and 1"):
            run_monte_carlo(model)

    def test_event_probability_distribution_must_be_in_unit_interval(self):
        model = build_synthetic_model(seed=103, simulations=10)
        spec = next(item for item in model["variables"] if item["id"] == "launch_probability")
        spec["parameters"] = {"low": 0.5, "mode": 0.7, "high": 1.1}
        spec["bounds"] = [0.5, 1.1]
        with self.assertRaisesRegex(ValueError, "event-probability distribution"):
            run_monte_carlo(model)

    def test_unknown_parent_and_cycles_are_rejected_before_sampling(self):
        unknown = build_synthetic_model(seed=104, simulations=10)
        unknown["routes"]["development"]["cashflow_model"]["events"][0]["parent_event_id"] = "missing"
        with self.assertRaisesRegex(ValueError, "unknown parent"):
            run_monte_carlo(unknown)

        cyclic = build_synthetic_model(seed=105, simulations=10)
        cyclic["routes"]["development"]["cashflow_model"]["events"][0]["parent_event_id"] = "commercial_launch"
        with self.assertRaisesRegex(ValueError, "cycle"):
            run_monte_carlo(cyclic)

    def test_child_event_is_attempted_only_after_parent_success(self):
        model = build_synthetic_model(seed=116, simulations=2500)
        for route in model["routes"].values():
            child = deepcopy(route["cashflow_model"]["events"][0])
            child.update(id="post_launch_event", parent_event_id="commercial_launch", year=1)
            child["conditional_probability"]["value"] = 1.0
            child["conditional_probability"]["assumption"] = (
                "Synthetic child event always succeeds if the parent launch succeeds."
            )
            route["cashflow_model"]["events"].append(child)

        result = run_monte_carlo(model)
        for route_id, route_result in result["routes"].items():
            events = route_result["event_outcomes"]
            parent = events["commercial_launch"]
            child = events["post_launch_event"]
            self.assertEqual(parent["attempted"], 2500)
            self.assertEqual(child["attempted"], parent["successes"])
            self.assertEqual(child["not_attempted"], 2500 - parent["successes"])
            self.assertEqual(child["attempted"] + child["not_attempted"], 2500)
            self.assertEqual(child["successes"], child["attempted"])
            self.assertEqual(child["failures"], 0)
            self.assertEqual(child["success_rate_when_attempted"], 1.0)
            self.assertEqual(child["success_rate_when_attempted_ci95_wilson"][1], 1.0)
            self.assertGreater(child["attempted"], 1500)
            self.assertLess(child["attempted"], 1750)

    def test_child_event_cannot_precede_its_parent(self):
        model = build_synthetic_model(seed=106, simulations=10)
        events = model["routes"]["development"]["cashflow_model"]["events"]
        events.append({
            "id": "late_parent", "parent_event_id": None, "year": 3,
            "conditional_probability": deepcopy(events[0]["conditional_probability"]),
        })
        events.append({
            "id": "early_child", "parent_event_id": "late_parent", "year": 1,
            "conditional_probability": deepcopy(events[0]["conditional_probability"]),
        })
        with self.assertRaisesRegex(ValueError, "occurs before its parent"):
            run_monte_carlo(model)

    def test_independent_of_must_reference_other_declared_variables(self):
        unknown = build_synthetic_model(seed=107, simulations=10)
        spec = next(item for item in unknown["variables"] if item["id"] == "new_eligible_annual")
        spec["dependence"]["independent_of"] = ["not_a_variable"]
        with self.assertRaisesRegex(ValueError, "unknown variables"):
            run_monte_carlo(unknown)

        self_ref = build_synthetic_model(seed=108, simulations=10)
        spec = next(item for item in self_ref["variables"] if item["id"] == "new_eligible_annual")
        spec["dependence"]["independent_of"] = ["new_eligible_annual"]
        with self.assertRaisesRegex(ValueError, "cannot be independent of itself"):
            run_monte_carlo(self_ref)

    def test_shared_uniform_groups_require_multiple_variables_and_exact_schema(self):
        singleton = build_synthetic_model(seed=109, simulations=10)
        spec = next(item for item in singleton["variables"] if item["id"] == "access_fraction")
        spec["dependence"] = deepcopy(spec["dependence"])
        spec["dependence"]["group"] = "single_member_group"
        with self.assertRaisesRegex(ValueError, "must contain at least two variables"):
            run_monte_carlo(singleton)

        contradictory = build_synthetic_model(seed=110, simulations=10)
        spec = next(item for item in contradictory["variables"] if item["id"] == "existing_eligible")
        spec["dependence"]["independent_of"] = ["access_fraction"]
        with self.assertRaisesRegex(ValueError, "shared_uniform requires exactly"):
            run_monte_carlo(contradictory)

    def test_invalid_route_owner_mapping_is_rejected(self):
        model = build_synthetic_model(seed=111, simulations=10)
        model["routes"]["development"]["cashflow_model"]["routes"]["izvarino"] = "contract_manufacturing"
        with self.assertRaisesRegex(ValueError, "supported Izvarino route"):
            run_monte_carlo(model)

    def test_monte_carlo_does_not_mutate_the_caller_model(self):
        model = build_synthetic_model(seed=114, simulations=50)
        original = deepcopy(model)
        run_monte_carlo(model)
        self.assertEqual(model, original)

    def test_shared_event_id_must_keep_parent_and_year_across_routes(self):
        model = build_synthetic_model(seed=115, simulations=10)
        for route in model["routes"].values():
            events = route["cashflow_model"]["events"]
            events.append({
                "id": "shared_auxiliary_event", "parent_event_id": None, "year": 0,
                "conditional_probability": deepcopy(events[0]["conditional_probability"]),
            })
        model["routes"]["licensing"]["cashflow_model"]["events"][-1]["year"] = 1
        with self.assertRaisesRegex(ValueError, "inconsistent parent/year"):
            run_monte_carlo(model)

    def test_default_four_route_example_and_price_sensitivity_emit_auditable_metrics(self):
        model = build_synthetic_model()
        baseline = run_monte_carlo(model)
        sensitivity_model = deepcopy(model)
        price = next(item for item in sensitivity_model["variables"] if item["id"] == "net_price_per_unit")
        price["parameters"] = {
            "low": price["parameters"]["low"] * 1.2,
            "mode": price["parameters"]["mode"] * 1.2,
            "high": price["parameters"]["high"] * 1.2,
        }
        price["bounds"] = [value * 1.2 for value in price["bounds"]]
        sensitivity = run_monte_carlo(sensitivity_model)

        def metrics(result):
            return {
                route: {
                    owner: {
                        key: value[key] for key in (
                            "expected_npv", "expected_npv_standard_error",
                            "expected_npv_ci95_normal_approx", "probability_positive_npv",
                            "probability_positive_npv_ci95_wilson", "npv_p10",
                            "npv_p50", "npv_p90", "successful_simulations",
                        )
                    }
                    for owner, value in data["perspectives"].items()
                }
                for route, data in result["routes"].items()
            }

        summary = {
            "seed": model["seed"],
            "simulations": model["simulations"],
            "baseline_runtime_seconds": baseline["runtime_seconds"],
            "price_plus_20_percent_runtime_seconds": sensitivity["runtime_seconds"],
            "baseline": metrics(baseline),
            "price_plus_20_percent": metrics(sensitivity),
        }
        print("MONTE_CARLO_EXAMPLE_SUMMARY=" + json.dumps(summary, sort_keys=True))
        self.assertEqual(baseline["successful_simulations"], 2500)
        self.assertEqual(sensitivity["successful_simulations"], 2500)
        self.assertEqual(set(baseline["routes"]), {
            "development", "licensing", "localization", "rights_acquisition",
        })
        self.assertGreater(
            sensitivity["routes"]["development"]["perspectives"]["izvarino"]["expected_npv"],
            baseline["routes"]["development"]["perspectives"]["izvarino"]["expected_npv"],
        )

    def test_confidence_intervals_and_rank_sensitivity_are_reported(self):
        result = run_monte_carlo(build_synthetic_model(seed=112, simulations=100))
        metrics = result["routes"]["development"]["perspectives"]["izvarino"]
        self.assertEqual(len(metrics["expected_npv_ci95_normal_approx"]), 2)
        self.assertEqual(len(metrics["probability_positive_npv_ci95_wilson"]), 2)
        self.assertGreaterEqual(metrics["probability_positive_npv_ci95_wilson"][0], 0)
        self.assertLessEqual(metrics["probability_positive_npv_ci95_wilson"][1], 1)
        sensitivity = {item["variable_id"]: item for item in metrics["input_sensitivity"]}
        self.assertIn("net_price_per_unit", sensitivity)
        self.assertEqual(sensitivity["net_price_per_unit"]["method"], "spearman_rank_correlation")

    def test_route_comparison_covers_each_common_owner(self):
        model = build_synthetic_model(seed=113, simulations=100)
        localization = deepcopy(model["routes"]["localization"])
        localization["cashflow_model"]["cash_flows"] = [
            flow for flow in localization["cashflow_model"]["cash_flows"]
            if flow["id"] != "partner_capex"
        ] + [deepcopy(next(
            flow for flow in model["routes"]["localization"]["cashflow_model"]["cash_flows"]
            if flow["id"] == "partner_capex"
        ))]
        partner_capex = next(
            flow for flow in localization["cashflow_model"]["cash_flows"]
            if flow["id"] == "partner_capex"
        )
        partner_capex["amount"]["value"] += 1_000_000
        model["routes"] = {
            "localization": model["routes"]["localization"],
            "localization_clone": localization,
        }
        model["variables"] = [
            spec for spec in model["variables"] if spec.get("routes", ["*"]) == "*"
        ]
        result = run_monte_carlo(model)
        pairs = {
            item["perspective"]: item
            for item in result["paired_route_comparisons"]
            if item["route_a"] == "localization" and item["route_b"] == "localization_clone"
        }
        self.assertEqual(set(pairs), {"izvarino", "manufacturing_partner"})
        self.assertEqual(pairs["izvarino"]["difference_p50"], 0)
        self.assertEqual(pairs["manufacturing_partner"]["difference_p50"], 1_000_000)


if __name__ == "__main__":
    unittest.main()

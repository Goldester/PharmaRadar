"""Partial-input semantics for the universal indication demand model."""

import unittest

from radar.commercial.market import calculate
from radar.commercial.preliminary_potential import exposure


def _entry(value, status="scenario", **extra):
    row = {"value": value, "status": status}
    if status == "scenario":
        row["assumption"] = "Explicit synthetic test assumption."
    elif status in {"verified", "estimate"}:
        row["source"] = {"url": "https://example.org/source"}
        row["method"] = "Synthetic test fixture."
    row.update(extra)
    return row


class MarketModelPartialInputsTest(unittest.TestCase):
    REQUIRED = {
        "chronic": ("existing_eligible", "new_eligible_annual"),
        "staged": ("existing_eligible", "new_eligible_annual"),
        "one_time": ("existing_eligible", "new_eligible_annual"),
        "acute": ("eligible_episodes_annual",),
        "prevention": ("eligible_due_annual",),
    }
    COMMON = (
        "access_fraction", "share_fraction", "units_per_month",
        "duration_months", "net_price_per_unit",
    )
    COSTS = ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost")

    def test_explicit_missing_markers_are_supported_for_every_demand_type(self):
        for kind, required in self.REQUIRED.items():
            with self.subTest(kind=kind):
                inputs = {
                    key: _entry(None, "missing", missing_reason="Not yet evidenced.")
                    for key in (*required, *self.COMMON, *self.COSTS)
                }
                result = calculate(kind, inputs)
                self.assertEqual(result["missing"], [*required, *self.COMMON])
                self.assertIsNone(result["eligible_annual"])
                self.assertIsNone(result["starts_annual"])
                self.assertIsNone(result["units_annual"])
                self.assertIsNone(result["revenue_annual"])
                self.assertIsNone(result["operating_balance_annual"])
                self.assertEqual(result["monthly"], [])

    def test_all_supported_demand_types_calculate_with_complete_inputs(self):
        expected_units = {
            "chronic": "patients",
            "staged": "patients",
            "one_time": "patients",
            "acute": "episodes",
            "prevention": "courses",
        }
        for kind, required in self.REQUIRED.items():
            with self.subTest(kind=kind):
                inputs = {
                    "existing_eligible": _entry(100, "verified"),
                    "new_eligible_annual": _entry(20, "estimate"),
                    "eligible_episodes_annual": _entry(120, "estimate"),
                    "eligible_due_annual": _entry(120, "estimate"),
                    "access_fraction": _entry(0.5),
                    "share_fraction": _entry(0.5),
                    "units_per_month": _entry(2),
                    "duration_months": _entry(1),
                    "net_price_per_unit": _entry(1000, "estimate"),
                }
                inputs = {key: inputs[key] for key in (*required, *self.COMMON)}
                result = calculate(kind, inputs)
                self.assertEqual(result["missing"], [])
                self.assertEqual(result["eligible_annual_unit"], expected_units[kind])
                self.assertEqual(result["eligible_annual"], 120)
                self.assertEqual(result["starts_annual"], 30)
                self.assertEqual(result["units_annual"], 60)
                self.assertEqual(result["revenue_annual"], 60000)
                self.assertEqual(len(result["monthly"]), 12)
                self.assertEqual(result["missing_optional"], list(self.COSTS))

    def test_partial_population_does_not_promote_one_known_component_to_total(self):
        inputs = {
            "existing_eligible": _entry(100, "verified"),
            "new_eligible_annual": _entry(None, "missing", missing_reason="No incidence estimate."),
        }
        result = calculate("chronic", inputs)
        self.assertIn("new_eligible_annual", result["missing"])
        self.assertIsNone(result["eligible_annual"])
        self.assertIsNone(result["revenue_annual"])
        self.assertEqual(result["monthly"], [])

    def test_known_population_is_preserved_when_net_price_is_missing(self):
        inputs = {
            "existing_eligible": _entry(100, "verified"),
            "new_eligible_annual": _entry(20, "estimate"),
            "access_fraction": _entry(0.5),
            "share_fraction": _entry(0.5),
            "units_per_month": _entry(1),
            "duration_months": _entry(1),
            "net_price_per_unit": _entry(None, "missing", missing_reason="No net price."),
        }
        result = calculate("chronic", inputs)
        self.assertEqual(result["eligible_annual"], 120)
        self.assertEqual(result["missing"], ["net_price_per_unit"])
        self.assertIsNone(result["starts_annual"])
        self.assertIsNone(result["revenue_annual"])
        self.assertEqual(result["monthly"], [])

    def test_missing_optional_costs_do_not_block_gross_revenue(self):
        inputs = {
            "existing_eligible": _entry(100, "verified"),
            "new_eligible_annual": _entry(20, "estimate"),
            "access_fraction": _entry(0.5),
            "share_fraction": _entry(0.5),
            "units_per_month": _entry(1),
            "duration_months": _entry(1),
            "net_price_per_unit": _entry(1000, "estimate"),
            "variable_cost_per_unit": _entry(None, "missing"),
            "royalty_fraction": _entry(None, "missing"),
            "fixed_annual_cost": _entry(None, "missing"),
        }
        result = calculate("chronic", inputs)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["missing_optional"], list(self.COSTS))
        self.assertEqual(result["eligible_annual"], 120)
        self.assertEqual(result["starts_annual"], 30)
        self.assertEqual(result["revenue_annual"], 30000)
        self.assertIsNone(result["operating_balance_annual"])

    def test_explicit_zero_is_not_missing(self):
        inputs = {
            "existing_eligible": _entry(0, "verified"),
            "new_eligible_annual": _entry(0, "estimate"),
            "access_fraction": _entry(0),
            "share_fraction": _entry(0),
            "units_per_month": _entry(1),
            "duration_months": _entry(1),
            "net_price_per_unit": _entry(1000, "estimate"),
        }
        result = calculate("chronic", inputs)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["eligible_annual"], 0)
        self.assertEqual(result["starts_annual"], 0)
        self.assertEqual(result["units_annual"], 0)
        self.assertEqual(result["revenue_annual"], 0)

    def test_preliminary_revenue_exposure_accepts_missing_markers_without_fabrication(self):
        inputs = {
            "eligible_patients": _entry(100, "verified"),
            "access_fraction": _entry(None, "missing", missing_reason="Access not established."),
            "share_fraction": _entry(0.25),
            "packs_per_treated_patient_year": _entry(None, "missing", missing_reason="Regimen not established."),
            "net_rub_per_pack": _entry(1200, "estimate"),
        }
        result = exposure(inputs)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["eligible_patients"], 100)
        self.assertIsNone(result["accessible_patients"])
        self.assertIsNone(result["treated_patient_year_equivalents"])
        self.assertIsNone(result["packs"])
        self.assertIsNone(result["revenue_rub"])
        self.assertEqual(result["missing"], ["access_fraction", "packs_per_treated_patient_year"])
        self.assertEqual(exposure({})["status"], "partial")

    def test_unverified_numeric_values_are_still_rejected(self):
        inputs = {
            "existing_eligible": {
                "value": 100, "status": "unverified",
                "source": {"url": "https://example.org/source"},
                "method": "Not accepted as model input.",
            },
        }
        with self.assertRaisesRegex(ValueError, "candidate or unverified inputs cannot be used"):
            calculate("chronic", inputs)


if __name__ == "__main__":
    unittest.main()

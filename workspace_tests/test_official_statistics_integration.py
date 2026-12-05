"""Clean workspace national statistics contract; no network needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pharmaradar import commerce
from pharmaradar.packages import Store
from radar.commercial import cohort_estimate


class OfficialStatisticsWorkspaceTest(unittest.TestCase):
    def test_group_facts_visible_without_eligible_population(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = Store(Path(tmp))
            bundle = commerce.bundle(store, store.home / "cache")
            self.assertGreaterEqual(bundle["official_statistics_index"]["built_in_facts"], 12)
            self.assertEqual(bundle["official_statistics_index"]["local"]["status"], "not_installed")
            for condition in ("chronic kidney disease", "epilepsy", "type 2 diabetes mellitus"):
                with self.subTest(condition=condition):
                    result = cohort_estimate.build_cohort_estimate(
                        {"indication": condition, "anchor_nct": "NCT00000000"},
                        ["SyntheticDrug"], [], [], {"published_scenarios": []},
                        {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                        bundle=bundle)
                    self.assertGreaterEqual(len(result["official_statistics"]), 4)
                    self.assertTrue(all(x["match_scope"] in {"related_group_not_exact", "exact_asserted_scope"} for x in result["official_statistics"]))
                    self.assertIsNone(result["eligible_patients"]["value"])
                    if condition == "type 2 diabetes mellitus":
                        self.assertEqual(result["matched_icd_codes"], ["E11"])
                        minzdrav = next(x for x in result["disease_denominators"] if x.get("source_provider") == "minzdrav")
                        self.assertEqual(minzdrav["value"], 5168374)
                        self.assertEqual(minzdrav["period"], "2023")
                        self.assertEqual(result["clinical_filter_assessment"]["applied_filters"], [])
                        self.assertIsNone(result["clinical_filter_assessment"]["joint_prevalence"]["value"])
                    self.assertIsNone(result["annual_new_starts"]["value"])
                    self.assertIsNone(result["access_fraction"]["value"])
                    self.assertFalse(result["usable_in_financial_model"])


if __name__ == "__main__":
    unittest.main()

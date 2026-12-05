"""Ordinary-profile L20 statistics integration; no network or demo profile."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pharmaradar import commerce
from pharmaradar.packages import Store
from radar.commercial import cohort_estimate


class DermatologyStatisticsWorkspaceTest(unittest.TestCase):
    def test_standard_bundle_exposes_age_scoped_l20_evidence_without_eligible_cohort(self):
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = Store(Path(tmp))
            bundle = commerce.bundle(store, store.home / "cache")
            local_source_status = bundle["official_statistics_index"]["local"]["status"]
            result = cohort_estimate.build_cohort_estimate(
                {"indication": "atopic dermatitis", "anchor_nct": "NCT00000000",
                 "territory": "RU", "period": "2026"},
                ["dupilumab"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                bundle=bundle,
            )

        rows = result["official_statistics"]
        self.assertEqual(local_source_status, "not_installed")
        self.assertEqual(len(rows), 11)
        self.assertTrue(all(x["match_scope"] == "exact_asserted_scope" for x in rows))
        self.assertEqual({x["population"] for x in rows},
                         {"Взрослое население 18 лет и старше", "Дети 0–17 лет", "Дети 0–14 лет", "Подростки 15–17 лет"})
        self.assertIsNone(result["eligible_patients"]["value"])
        self.assertIsNone(result["annual_new_starts"]["value"])
        self.assertTrue(any("age, subtype, severity, treatment line, contraindications" in x
                            for x in result["criteria"]))
        self.assertIn("Adult moderate/severe AD suitable for dupilumab", result["first_missing"])
        self.assertFalse(result["usable_in_financial_model"])
        self.assertGreaterEqual(result["source_coverage"]["official_statistics_index"]["built_in_facts"], 16)


if __name__ == "__main__":
    unittest.main()

"""Full workspace acceptance; independent from the old published index."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pharmaradar import commerce, ingest
from pharmaradar.jobs import Job
from pharmaradar.packages import Store
from radar.commercial import cohort_estimate, cohort_reference, cohort_reference_seed


class ReferenceWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))

    def estimate(self, condition):
        return cohort_estimate.build_cohort_estimate(
            {"indication": condition, "anchor_nct": "NCT00000000"},
            ["SyntheticDrug"], [], [], {"published_scenarios": []},
            {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
            bundle=commerce.bundle(self.store, self.store.home / "cache"))

    def test_reference_available_on_clean_profile_but_no_eligible_count(self):
        for condition in ("chronic kidney disease", "epilepsy"):
            with self.subTest(condition=condition):
                result = self.estimate(condition)
                self.assertEqual(len(result["reference_observations"]), 1)
                self.assertIsNone(result["eligible_patients"]["value"])
                self.assertIsNone(result["access_fraction"]["value"])
                self.assertIsNone(result["prescribing_share"]["value"])
                self.assertFalse(result["usable_in_financial_model"])

    def test_import_stays_reference_only(self):
        record = dict(cohort_reference_seed.RECORDS[0], id="synthetic-reference-import",
                      indications=["Synthetic indication"], status="verified",
                      usable_in_financial_model=True)
        path = self.store.home / "reference.json"
        path.write_text(json.dumps({"schema": cohort_reference.SCHEMA, "records": [record]}), encoding="utf8")
        ingest.upload(self.store, "europe_pmc", path, Job())
        out = self.estimate("Synthetic indication")
        ref, = out["reference_observations"]
        self.assertEqual(ref["status"], "reference_only")
        self.assertFalse(ref["usable_in_financial_model"])
        self.assertEqual(ref["provenance"], "operator_supplied_reference_not_independently_verified")
        self.assertIsNone(out["eligible_patients"]["value"])


if __name__ == "__main__":
    unittest.main()

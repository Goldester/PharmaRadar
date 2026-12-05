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
            self.assertGreaterEqual(bundle["official_statistics_index"]["built_in_facts"], 21)
            self.assertEqual(bundle["official_statistics_index"]["local"]["status"], "not_installed")
            for condition in ("chronic kidney disease", "epilepsy"):
                with self.subTest(condition=condition):
                    result = cohort_estimate.build_cohort_estimate(
                        {"indication": condition, "anchor_nct": "NCT00000000"},
                        ["SyntheticDrug"], [], [], {"published_scenarios": []},
                        {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                        bundle=bundle)
                    self.assertEqual(len(result["official_statistics"]), 4)
                    self.assertTrue(all(x["match_scope"] == "related_group_not_exact" for x in result["official_statistics"]))
                    self.assertIsNone(result["eligible_patients"]["value"])
                    self.assertIsNone(result["annual_new_starts"]["value"])
                    self.assertIsNone(result["access_fraction"]["value"])
                    self.assertFalse(result["usable_in_financial_model"])

    def test_registry_benchmark_reaches_cohort_without_becoming_eligible(self):
        from radar.commercial.official_statistics import discover
        from radar.commercial.molecule_dossier import _merge_official_statistics
        from radar.commercial.xlsx_export import _evidence_rows

        page = """<html><body>
        <h2>Распространенность СД 2 типа в РФ на 01.01.2026</h2>
        <table><tr><th>Регион</th><th>кол-во чел</th><th>на 100 тыс нас.</th></tr>
        <tr><td>РФ 89 регионов</td><td>5 366 995</td><td>3569</td></tr></table>
        </body></html>""".encode("utf-8")
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = Store(Path(tmp))
            bundle = commerce.bundle(store, store.home / "cache")
            def fetch(url):
                return page, {"url": url, "sha256": "a" * 64,
                              "retrieved_at": "2026-12-05T12:00:00+00:00"}, "downloaded"
            found = discover("Type 2 Diabetes Mellitus", fetch=fetch)
            self.assertEqual(found["status"], "found")
            self.assertEqual(_merge_official_statistics(bundle, found), 2)
            live = [x for x in bundle["official_statistics_records"] if x["id"].startswith("DIAREGISTRY:E11:")]
            self.assertEqual(len(live), 2)
            self.assertTrue(all(x["source"]["network_status"] == "downloaded" for x in live))
            rows = cohort_estimate.build_cohort_estimate(
                {"indication": "Type 2 Diabetes Mellitus", "anchor_nct": "NCT00000000"},
                ["SyntheticDrug"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                bundle=bundle)
            self.assertEqual({x["unit"]: x["value"] for x in rows["official_statistics"]},
                             {"persons": 5366995, "per_100000_population": 3569.0})
            self.assertTrue(all(x["status"] == "benchmark" for x in rows["official_statistics"]))
            self.assertTrue(all(x["match_scope"] == "related_group_not_exact" for x in rows["official_statistics"]))
            self.assertIsNone(rows["eligible_patients"]["value"])
            self.assertIsNone(rows["annual_new_starts"]["value"])
            self.assertFalse(rows["usable_in_financial_model"])
            self.assertIn("not a drug-eligible cohort", rows["first_missing"])
            evidence, sources = _evidence_rows({"cohort_estimate": rows})
            self.assertTrue(any(x[1] == 5366995 and x[3] == "benchmark" and x[9] for x in evidence))
            self.assertTrue(any(x[1] == "https://sd.diaregistry.ru/content/o-proekte.html" for x in sources))
            epilepsy = cohort_estimate.build_cohort_estimate(
                {"indication": "epilepsy", "anchor_nct": "NCT00000000"},
                ["SyntheticDrug"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                bundle=bundle)
            self.assertEqual(len(epilepsy["official_statistics"]), 4)
            self.assertEqual(epilepsy["source_coverage"]["official_statistics_index"]["live_searches"], [])


if __name__ == "__main__":
    unittest.main()

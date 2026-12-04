"""Dossier callback acceptance; all registry and literature objects are synthetic."""
from unittest.mock import patch
import unittest
from radar.commercial import molecule_dossier as dossier
from radar.commercial.sources import SourceError
from radar.commercial.cohort_discovery import discover


class Client:
    def get(self, url):
        raise SourceError("synthetic offline")

    def literature(self, query, size):
        raise SourceError("synthetic offline")


class DiscoveryIntegration(unittest.TestCase):
    def test_independent_cohort_search_on_failed_trial(self):
        client = Client()
        trial = dict(nct="NCT00000001", phases=["PHASE3"], status="COMPLETED",
                     conditions=["Synthetic disease"], matched_intervention_types=["DRUG"])
        registry = dict(exact_matches=[trial], candidate_matches=[])
        events = []
        with patch.object(dossier, "discover_program", return_value=registry), \
             patch.object(dossier, "discover", side_effect=SourceError("trial unavailable")), \
             patch.object(dossier, "condition_priority", return_value=0), \
             patch.object(dossier, "comparator_queries", return_value=[]), \
             patch.object(dossier, "build_potential", return_value={}), \
             patch.object(dossier, "coverage_summary", return_value={}), \
             patch.object(dossier, "load_bundle", return_value={"records": [], "published_records": []}):
            result = dossier.collect_molecule(client, "SyntheticDrug", cohort_search=discover,
                                              progress=events.append)
        row, = result["indication_dossiers"]
        self.assertIsNotNone(row["error"])
        self.assertEqual(row["cohort_discovery"]["status"], "source_unavailable")
        self.assertEqual(len(row["cohort_discovery"]["searches"]), 3)
        self.assertTrue(any(e["stage"] == "cohort_literature" for e in events))
        self.assertIsNone(result["financial_inputs"]["russian_eligible_population"])

    def test_disabled_callback_does_not_add_search(self):
        client = Client()
        registry = dict(exact_matches=[], candidate_matches=[])
        with patch.object(dossier, "discover_program", return_value=registry), \
             patch.object(dossier, "comparator_queries", return_value=[]), \
             patch.object(dossier, "coverage_summary", return_value={}), \
             patch.object(dossier, "load_bundle", return_value={"records": [], "published_records": []}):
            result = dossier.collect_molecule(client, "SyntheticDrug")
        self.assertEqual(result["indication_dossiers"], [])


if __name__ == "__main__":
    unittest.main()

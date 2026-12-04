from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pharmaradar import therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Store


class TherapyPopulationIntegration(unittest.TestCase):
    def test_diagnosis_reports_keep_population_context_on_clean_profile_and_cache_replay(self):
        cases = {
            "N18": ("Chronic kidney disease", "Хроническая болезнь почек", "KYH-CKD-2015-2018"),
            "G40": ("Epilepsy", "Эпилепсия", "UVOS-SLES-2017-2020"),
        }
        # This fixture provides the ICD labels only. The bundled observations and
        # all explicit offline/source-unavailable behavior are exercised as shipped.
        reference = ({code: en for code, (en, _, _) in cases.items()},
                     {code: [ru] for code, (_, ru, _) in cases.items()}, {})
        for code, (_, name, reference_id) in cases.items():
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                store = Store(Path(tmp))
                self.assertFalse((store.home / "therapy_map_index.json").exists())
                with patch.object(therapy, "reference", return_value=reference):
                    for query, mode in ((code, "local_and_discovery"), (name, "personal_cache")):
                        result = therapy.build(store, Operation(kind="therapy", query=query), Job())
                        self.assertEqual(result["resolution"]["selected"]["code"], code)
                        self.assertEqual(result["mode"], mode)
                        self.assertEqual({page["country"] for page in result["countries"]}, {"RU", "US", "JP", "CN"})
                        context = result["population_context"]
                        self.assertEqual(context["literature"]["status"], "source_unavailable")
                        self.assertEqual([r["id"] for r in context["reference_observations"]], [reference_id])
                        self.assertEqual(len(context["official_statistics"]), 4)
                        for row in context["official_statistics"]:
                            self.assertEqual(row["match_scope"], "related_group_not_exact")
                            self.assertFalse(row["usable_in_financial_model"])

    def test_empty_profile_without_classifiers_returns_unresolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = therapy.build(Store(Path(tmp)), Operation(kind="therapy", query="N18"), Job())
            self.assertEqual(result["resolution"]["status"], "needs_manual_review")
            self.assertIsNone(result["resolution"]["selected"])

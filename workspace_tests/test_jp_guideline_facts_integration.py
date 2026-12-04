"""Clean-profile integration: JSN N18 facts stay separate and never leak to G40."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pharmaradar import therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Store


class FakeNet:
    def __init__(self, store, live, job):
        self.live = False
        self.log = {}
    def stage(self, *args, **kwargs): pass
    def note(self, *args, **kwargs): pass


def empty_page(country):
    return dict(country=country, documents=[], recommendations=[], guideline_evidence=[],
                therapy_evidence=[], modality_evidence=[], guideline_candidates=[],
                related_document_evidence=[], discovery={"sources": []})


class JapanGuidelineIntegration(unittest.TestCase):
    def run_clean(self, code):
        selected = dict(code=code, family_code=code, family_name_en="Synthetic condition",
                        family_name_ru="Синтетическое заболевание")
        resolution = dict(status="resolved", selected=selected, input=code)
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            with (
                patch.object(therapy, "Network", FakeNet),
                patch.object(therapy, "cache_version", return_value="synthetic-version"),
                patch.object(therapy.library, "team_index", return_value={}),
                patch.object(therapy, "read_index", return_value={}),
                patch.object(therapy, "resolve", return_value=resolution),
                patch.object(therapy, "reference", return_value=({}, {}, {
                    "en": {"status": "found", "sha256": "a" * 64},
                    "ru": {"status": "found", "sha256": "b" * 64}})),
                patch.object(therapy, "personal"),
                patch.object(therapy, "population_context", return_value={}),
                patch.object(therapy, "attach"),
                patch.object(therapy.links, "series", return_value=[]),
                patch.object(therapy.engine, "build", return_value={
                    "resolution": resolution,
                    "countries": [empty_page(c) for c in ("RU", "US", "JP", "CN")]}),
                patch.object(therapy.guidelines, "russian", return_value={"documents": [], "discovery": {"sources": []}}),
                patch.object(therapy, "load_authorized_asia", return_value={}),
                patch.object(therapy, "labels", return_value={}),
                patch.object(therapy.spl, "discover", return_value={}),
                patch.object(therapy, "primary", return_value={}),
                patch.object(therapy, "va_catalogue", return_value={}),
                patch.object(therapy, "regional", return_value={}),
                patch.object(therapy, "official_asia", return_value={}),
            ):
                return therapy.build(store, Operation(kind="therapy", query=code), Job())

    def test_n18_has_two_separate_source_checked_jsn_questions(self):
        result = self.run_clean("N18")
        jp = next(p for p in result["countries"] if p["country"] == "JP")
        docs = [d for d in jp["documents"] if d.get("id") == "JP:JSN:CKD:2023:2024-english-digest"]
        rows = [r for r in jp["guideline_evidence"] if r.get("doc_id") == "JP:JSN:CKD:2023:2024-english-digest"]
        self.assertEqual(len(docs), 1)
        self.assertEqual([(r["locator"]["cq"], r["strength"]) for r in rows], [("4-5", "1A"), ("11-3", "1B")])
        self.assertNotEqual(rows[0]["cohort"], rows[1]["cohort"])
        for row in rows:
            self.assertEqual(row["review_status"], "source_checked_needs_clinical_review")
            self.assertEqual(row["timing"]["edition"], "2023")
            self.assertFalse(row["consumer_drug_projection_allowed"])
            self.assertFalse(row["redistribution_allowed"])
            self.assertEqual(row["inns"], [])
            self.assertEqual(row["source_url"], docs[0]["url"])

    def test_g40_does_not_inherit_jsn_ckd_facts(self):
        result = self.run_clean("G40")
        jp = next(p for p in result["countries"] if p["country"] == "JP")
        self.assertFalse(any(d.get("id") == "JP:JSN:CKD:2023:2024-english-digest" for d in jp["documents"]))
        self.assertFalse(any(r.get("doc_id") == "JP:JSN:CKD:2023:2024-english-digest" for r in jp["guideline_evidence"]))


if __name__ == "__main__":
    unittest.main()

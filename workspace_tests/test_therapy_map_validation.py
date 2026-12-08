from pathlib import Path
import tempfile
from unittest.mock import patch

from pharmaradar import therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Store
from radar import cn_guideline_facts, jp_guideline_facts, ru_guideline_facts, us_guideline_facts
from radar.therapy_map import resolve

THERAPY_CASES = (
    ("E11", "control"),
    ("C34", "control"),
    ("I27.0", "control"),
    ("G20", "new_therapeutic_area"),
    ("K50", "new_therapeutic_area"),
)
TEXT_CASES = (
    ("Parkinson's disease", "G20"),
    ("Crohn's disease", "K50"),
)
AMBIGUOUS_QUERY = "malignant neoplasm"
MOLECULE_CASES = ("levodopa", "macitentan")

import unittest


class TestTherapyMapValidation(unittest.TestCase):
    def test_live_matrix_contains_required_controls_and_a_preselected_new_area(self):
        self.assertEqual({code for code, _ in THERAPY_CASES}, {"E11", "C34", "I27.0", "G20", "K50"})
        self.assertEqual(dict(THERAPY_CASES)["G20"], "new_therapeutic_area")
        self.assertEqual(dict(THERAPY_CASES)["K50"], "new_therapeutic_area")
        self.assertEqual(set(TEXT_CASES), {("Parkinson's disease", "G20"), ("Crohn's disease", "K50")})
        self.assertEqual(AMBIGUOUS_QUERY, "malignant neoplasm")
        self.assertEqual(set(MOLECULE_CASES), {"levodopa", "macitentan"})

    def test_text_names_resolve_and_ambiguous_query_requires_the_selected_candidate_id(self):
        index = {
            "diseases": [
                {"id": "g20", "code": "G20", "codes": ["G20"], "name_en": "Parkinson disease",
                 "name_ru": "Болезнь Паркинсона", "aliases": ["Parkinson's disease"]},
                {"id": "k50", "code": "K50", "codes": ["K50"], "name_en": "Crohn disease",
                 "name_ru": "Болезнь Крона", "aliases": ["Crohn's disease"]},
                {"id": "c34-lung-cancer", "code": "C34", "codes": ["C34"],
                 "name_en": "Malignant neoplasm of bronchus and lung",
                 "name_ru": "Злокачественное новообразование бронхов и лёгкого", "aliases": []},
                {"id": "c50-breast-cancer", "code": "C50", "codes": ["C50"],
                 "name_en": "Malignant neoplasm of breast",
                 "name_ru": "Злокачественное новообразование молочной железы", "aliases": []},
            ],
            "ambiguities": {
                AMBIGUOUS_QUERY: ["c34-lung-cancer", "c50-breast-cancer"],
            },
        }
        for query, code in TEXT_CASES:
            result = resolve(query, index)
            self.assertEqual(result["status"], "resolved")
            self.assertEqual(result["selected"]["code"], code)

        ambiguous = resolve(AMBIGUOUS_QUERY, index)
        self.assertEqual(ambiguous["status"], "ambiguous")
        self.assertIsNone(ambiguous["selected"])
        candidate = next(row for row in ambiguous["candidates"] if row["code"] == "C34")
        selected = resolve(AMBIGUOUS_QUERY, index, selection=candidate["id"])
        self.assertEqual(selected["status"], "resolved")
        self.assertEqual(selected["selected"]["id"], candidate["id"])
        self.assertEqual(selected["selected"]["code"], "C34")

    def test_japan_and_china_metadata_does_not_create_unreviewed_recommendations(self):
        for code, _ in THERAPY_CASES:
            ru_docs, ru_rows = ru_guideline_facts.checked_facts({"code": code})
            us_docs, us_rows = us_guideline_facts.checked_facts({"code": code})
            jp_docs, jp_rows = jp_guideline_facts.checked_facts({"code": code})
            cn_docs, cn_rows = cn_guideline_facts.checked_facts({"code": code})
            self.assertEqual(ru_rows, [])
            self.assertEqual(jp_rows, [])
            self.assertEqual(cn_rows, [])
            self.assertEqual(len(us_rows), 5 if code == "G20" else 0)
            self.assertTrue(all(row["status"] == "needs_manual_review" for row in ru_docs + us_docs + jp_docs + cn_docs))
            self.assertTrue(all(row["source_status"] == "found_metadata_only" for row in ru_docs + jp_docs + cn_docs))

    def test_new_ckd_and_epilepsy_scope_remains_conservative(self):
        jp_docs, jp_rows = jp_guideline_facts.checked_facts({"code": "N18"})
        self.assertEqual(len(jp_rows), 2)
        for row in jp_rows:
            self.assertEqual(row["review_status"], "source_checked_needs_clinical_review")
            self.assertEqual(row["line_status"], "not_stated_in_source")
            self.assertIsNone(row["line"])
            self.assertEqual(row["inns"], [])
            self.assertFalse(row["consumer_drug_projection_allowed"])
        for source in (jp_guideline_facts, cn_guideline_facts):
            docs, rows = source.checked_facts({"code": "G40"})
            self.assertTrue(docs)
            self.assertEqual(rows, [])
            self.assertTrue(all(row["source_status"] == "found_metadata_only" for row in docs))

    def test_g20_clean_profile_attaches_japan_and_china_documents_without_projecting_them_as_recommendations(self):
        reference = (
            {"G20": "Parkinson disease"},
            {"G20": ["Болезнь Паркинсона"]},
            {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            self.assertFalse((store.home / "therapy_map_index.json").exists())
            with patch.object(therapy, "reference", return_value=reference):
                result = therapy.build(
                    store, Operation(kind="therapy", query="G20"), Job()
                )

        pages = {page["country"]: page for page in result["countries"]}
        ru_ids = {row["id"] for row in pages["RU"]["documents"]}
        us_ids = {row["id"] for row in pages["US"]["documents"]}
        jp_ids = {row["id"] for row in pages["JP"]["documents"]}
        cn_ids = {row["id"] for row in pages["CN"]["documents"]}
        self.assertIn("RU:CR:716_2", ru_ids)
        self.assertIn("US:AAN:PD:2021", us_ids)
        self.assertIn("JP:JSN:PD:2018", jp_ids)
        self.assertIn("CN:CMA:PD:2026:5", cn_ids)
        self.assertEqual(len(pages["US"]["guideline_evidence"]), 5)
        self.assertEqual(pages["JP"]["status"], "needs_manual_review")
        self.assertEqual(pages["CN"]["status"], "needs_manual_review")
        self.assertTrue(any(row.get("source") == ru_guideline_facts.SOURCE_NAME for row in pages["RU"]["discovery"]["sources"]))
        self.assertTrue(any(row.get("source") == us_guideline_facts.SOURCE_NAME for row in pages["US"]["discovery"]["sources"]))
        self.assertFalse(any(row.get("doc_id") == "RU:CR:716_2" for row in pages["RU"]["recommendations"]))
        self.assertFalse(any(row.get("doc_id") == "US:AAN:PD:2021" for row in pages["US"]["recommendations"]))
        self.assertFalse(any(row.get("doc_id") == "JP:JSN:PD:2018" for row in pages["JP"]["recommendations"]))
        self.assertFalse(any(row.get("doc_id") == "CN:CMA:PD:2026:5" for row in pages["CN"]["recommendations"]))

    def test_k50_us_crohn_catalogue_metadata_attaches_without_projecting_recommendations(self):
        reference = (
            {"K50": "Crohn disease"},
            {"K50": ["Болезнь Крона"]},
            {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            with patch.object(therapy, "reference", return_value=reference):
                result = therapy.build(
                    store, Operation(kind="therapy", query="K50"), Job()
                )

        pages = {page["country"]: page for page in result["countries"]}
        us_page = pages["US"]
        doc_ids = {row["id"] for row in us_page["documents"]}
        self.assertTrue({"US:ACG:CD:2025", "US:AGA:CD:2025"}.issubset(doc_ids))
        self.assertFalse(any(
            row.get("doc_id") in {"US:ACG:CD:2025", "US:AGA:CD:2025"}
            for row in us_page["recommendations"]
        ))
        self.assertTrue(any(
            row.get("source") == us_guideline_facts.SOURCE_NAME
            for row in us_page["discovery"]["sources"]
        ))

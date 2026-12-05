from pathlib import Path
import tempfile
from unittest.mock import patch

from pharmaradar import therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Store
from radar import cn_guideline_facts, jp_guideline_facts, ru_guideline_facts, us_guideline_facts

THERAPY_CASES = (
    ("E11", "control"),
    ("C34", "control"),
    ("I27.0", "control"),
    ("G20", "new_therapeutic_area"),
)
MOLECULE_CASES = ("levodopa", "macitentan")
import unittest

class TestTherapyMapValidation(unittest.TestCase):
    def test_live_matrix_contains_required_controls_and_a_preselected_new_area(self):
        assert {code for code, _ in THERAPY_CASES} == {"E11", "C34", "I27.0", "G20"}
        assert dict(THERAPY_CASES)["G20"] == "new_therapeutic_area"
        assert set(MOLECULE_CASES) == {"levodopa", "macitentan"}
    
    
    def test_japan_and_china_metadata_does_not_create_unreviewed_recommendations(self):
        for code, _ in THERAPY_CASES:
            ru_docs, ru_rows = ru_guideline_facts.checked_facts({"code": code})
            us_docs, us_rows = us_guideline_facts.checked_facts({"code": code})
            jp_docs, jp_rows = jp_guideline_facts.checked_facts({"code": code})
            cn_docs, cn_rows = cn_guideline_facts.checked_facts({"code": code})
            assert ru_rows == []
            assert jp_rows == []
            assert cn_rows == []
            assert len(us_rows) == (5 if code == "G20" else 0)
            assert all(row["status"] == "needs_manual_review" for row in ru_docs + us_docs + jp_docs + cn_docs)
            assert all(row["source_status"] == "found_metadata_only" for row in ru_docs + jp_docs + cn_docs)
    
    
    def test_g20_clean_profile_attaches_japan_and_china_documents_without_projecting_them_as_recommendations(self):
        reference = (
            {"G20": "Parkinson disease"},
            {"G20": ["Болезнь Паркинсона"]},
            {},
        )
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            assert not (store.home / "therapy_map_index.json").exists()
            with patch.object(therapy, "reference", return_value=reference):
                result = therapy.build(
                    store, Operation(kind="therapy", query="G20"), Job()
                )
    
        pages = {page["country"]: page for page in result["countries"]}
        ru_ids = {row["id"] for row in pages["RU"]["documents"]}
        us_ids = {row["id"] for row in pages["US"]["documents"]}
        jp_ids = {row["id"] for row in pages["JP"]["documents"]}
        cn_ids = {row["id"] for row in pages["CN"]["documents"]}
        assert "RU:CR:716_2" in ru_ids
        assert "US:AAN:PD:2021" in us_ids
        assert "JP:JSN:PD:2018" in jp_ids
        assert "CN:CMA:PD:2026:5" in cn_ids
        assert len(pages["US"]["guideline_evidence"]) == 5
        assert pages["JP"]["status"] == "needs_manual_review"
        assert pages["CN"]["status"] == "needs_manual_review"
        assert any(row.get("source") == ru_guideline_facts.SOURCE_NAME for row in pages["RU"]["discovery"]["sources"])
        assert any(row.get("source") == us_guideline_facts.SOURCE_NAME for row in pages["US"]["discovery"]["sources"])
        assert not any(row.get("doc_id") == "RU:CR:716_2" for row in pages["RU"]["recommendations"])
        assert not any(row.get("doc_id") == "US:AAN:PD:2021" for row in pages["US"]["recommendations"])
        assert not any(row.get("doc_id") == "JP:JSN:PD:2018" for row in pages["JP"]["recommendations"])
        assert not any(row.get("doc_id") == "CN:CMA:PD:2026:5" for row in pages["CN"]["recommendations"])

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
        assert {"US:ACG:CD:2025", "US:AGA:CD:2025"}.issubset(doc_ids)
        assert not any(
            row.get("doc_id") in {"US:ACG:CD:2025", "US:AGA:CD:2025"}
            for row in us_page["recommendations"]
        )
        assert any(
            row.get("source") == us_guideline_facts.SOURCE_NAME
            for row in us_page["discovery"]["sources"]
        )

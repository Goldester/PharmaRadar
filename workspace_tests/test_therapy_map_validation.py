from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
from unittest.mock import patch

from pharmaradar import therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Store
from radar import cn_guideline_facts, jp_guideline_facts
_MATRIX_SPEC = spec_from_file_location(
    "pharmaradar_accept_therapy_map_cases",
    Path(__file__).resolve().parents[1] / "tools" / "accept_therapy_map_cases.py",
)
if _MATRIX_SPEC is None or _MATRIX_SPEC.loader is None:
    raise ImportError("Cannot load accept_therapy_map_cases.py")
_MATRIX = module_from_spec(_MATRIX_SPEC)
_MATRIX_SPEC.loader.exec_module(_MATRIX)
MOLECULE_CASES = _MATRIX.MOLECULE_CASES
THERAPY_CASES = _MATRIX.THERAPY_CASES


def test_live_matrix_contains_required_controls_and_a_preselected_new_area():
    assert {code for code, _ in THERAPY_CASES} == {"E11", "C34", "I27.0", "G20"}
    assert dict(THERAPY_CASES)["G20"] == "new_therapeutic_area"
    assert set(MOLECULE_CASES) == {"levodopa", "macitentan"}


def test_japan_and_china_metadata_does_not_create_unreviewed_recommendations():
    for code, _ in THERAPY_CASES:
        jp_docs, jp_rows = jp_guideline_facts.checked_facts({"code": code})
        cn_docs, cn_rows = cn_guideline_facts.checked_facts({"code": code})
        assert jp_rows == []
        assert cn_rows == []
        assert all(row["status"] == "needs_manual_review" for row in jp_docs + cn_docs)
        assert all(row["source_status"] == "found_metadata_only" for row in jp_docs + cn_docs)


def test_g20_clean_profile_attaches_japan_and_china_documents_without_projecting_them_as_recommendations():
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
    jp_ids = {row["id"] for row in pages["JP"]["documents"]}
    cn_ids = {row["id"] for row in pages["CN"]["documents"]}
    assert "JP:JSN:PD:2018" in jp_ids
    assert "CN:CMA:PD:2026:5" in cn_ids
    assert pages["JP"]["status"] == "needs_manual_review"
    assert pages["CN"]["status"] == "needs_manual_review"
    assert not any(row.get("doc_id") == "JP:JSN:PD:2018" for row in pages["JP"]["recommendations"])
    assert not any(row.get("doc_id") == "CN:CMA:PD:2026:5" for row in pages["CN"]["recommendations"])

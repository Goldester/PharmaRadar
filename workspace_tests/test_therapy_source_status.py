"""Country-level therapy status must preserve search, review and outage distinctions."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from pharmaradar.network import SourceError
from pharmaradar.therapy import attach, configure_therapy_literature_budget, population_context
from tools.accept_sources_live import source_states


COVERAGE = {
    "indexed_reviewed": 0,
    "source_checked": 0,
    "machine_extracted": 0,
    "modality_evidence": 0,
}


class TherapyCountryStatusTests(unittest.TestCase):
    def page(self, statuses, documents=None, guideline_evidence=None):
        return {
            "country": "CN",
            "documents": list(documents or []),
            "guideline_evidence": list(guideline_evidence or []),
            "discovery": {
                "sources": [
                    {"source": f"catalogue-{index}", "status": status}
                    for index, status in enumerate(statuses)
                ]
            },
        }

    def attach(self, page):
        store = SimpleNamespace(active=lambda: None)
        with patch("pharmaradar.therapy.va_guidelines.coverage", return_value=dict(COVERAGE)):
            attach(page, store)
        return page

    def test_live_therapy_map_uses_shared_europe_pmc_budget(self):
        class FakeNetwork:
            live = True

            def __init__(self):
                self.budget = None

            def limit_optional_literature(
                self, seconds=45, attempt_timeout=8, *, full_text_seconds=45, full_text_attempt_timeout=12
            ):
                self.budget = {
                    "search": (seconds, attempt_timeout),
                    "full_text": (full_text_seconds, full_text_attempt_timeout),
                }

        net = FakeNetwork()
        configure_therapy_literature_budget(net)
        self.assertEqual(net.budget["search"], (45, 8))
        self.assertEqual(net.budget["full_text"], (45, 12))

    def test_offline_therapy_map_does_not_create_live_budget(self):
        class FakeNetwork:
            live = False

            def limit_optional_literature(self, **kwargs):
                self.fail("offline map must not configure a live request budget")

        configure_therapy_literature_budget(FakeNetwork())

    def test_population_context_keeps_exact_timeout_as_partial_source_status(self):
        store = SimpleNamespace(home=Path("/tmp/pharmaradar-test"))
        net = SimpleNamespace(live=False, stage=lambda label: None)
        error = SourceError("www.ebi.ac.uk · истекло время ожидания ответа")
        error.source_outcome = "timeout"
        selected = {
            "code": "N18",
            "name_en": "chronic kidney disease",
            "name_ru": "хроническая болезнь почек",
        }
        with patch(
            "pharmaradar.commerce.bundle",
            return_value={"reference_records": [], "official_statistics_records": []},
        ), patch(
            "radar.commercial.cohort_discovery.discover",
            side_effect=error,
        ), patch(
            "radar.commercial.cohort_reference.matching",
            return_value=[],
        ), patch(
            "radar.commercial.official_statistics.matching",
            return_value=[],
        ):
            context = population_context(store, net, selected)

        self.assertEqual(context["literature"]["status"], "source_unavailable")
        self.assertEqual(context["literature"]["source_outcome"], "timeout")
        self.assertEqual(context["literature"]["reason"], str(error))
        self.assertFalse(context["literature"]["usable_in_financial_model"])

    def test_completed_search_without_match_is_not_found(self):
        page = self.attach(self.page(["not_found_in_checked_search"]))
        self.assertEqual(page["status"], "not_found_in_checked_search")

    def test_all_unavailable_sources_remain_unavailable(self):
        page = self.attach(self.page(["source_unavailable", "source_unavailable"]))
        self.assertEqual(page["status"], "source_unavailable")

    def test_checked_and_unavailable_sources_are_partial(self):
        page = self.attach(self.page(["not_found_in_checked_search", "source_unavailable"]))
        self.assertEqual(page["status"], "partial")
        self.assertEqual(page["source_status_counts"]["not_found_in_checked_search"], 1)
        self.assertEqual(page["source_status_counts"]["source_unavailable"], 1)

    def test_manual_review_is_not_collapsed_into_no_match(self):
        page = self.attach(self.page(["needs_manual_review", "source_unavailable"]))
        self.assertEqual(page["status"], "needs_manual_review")

    def test_legacy_no_matches_and_zero_result_searches_are_normalized(self):
        page = self.page([])
        page["discovery"]["sources"] = [
            {"source": "openFDA", "status": "no_matches", "checked": 0},
            {"source": "Europe PMC · US", "status": "found", "total": 0},
        ]
        page = self.attach(page)
        self.assertEqual(page["status"], "not_found_in_checked_search")
        self.assertTrue(all(
            row["status"] == "not_found_in_checked_search"
            for row in page["discovery"]["sources"]
        ))

    def test_missing_status_is_conservative_when_no_search_was_recorded(self):
        page = self.page([])
        page["discovery"]["sources"] = [
            {"source": "DailyMed", "checked": 0, "matched": 0}
        ]
        page = self.attach(page)
        self.assertEqual(page["status"], "needs_manual_review")
        self.assertEqual(
            page["discovery"]["sources"][0]["status"], "needs_manual_review"
        )

    def test_metadata_document_requires_manual_review(self):
        page = self.attach(self.page(
            ["found"],
            documents=[{"id": "metadata-only", "status": "needs_manual_review"}],
        ))
        self.assertEqual(page["status"], "needs_manual_review")

    def test_extracted_evidence_is_reported_as_found(self):
        page = self.attach(self.page(
            ["found"],
            guideline_evidence=[{
                "doc_id": "doc", "polarity": "positive",
                "review_status": "source_checked_needs_clinical_review",
                "inns": [], "section": "synthetic",
            }],
        ))
        self.assertEqual(page["status"], "found")

    def test_indexed_verified_recommendation_has_verified_mention_status(self):
        page = self.page(["found"], documents=[{
            "id": "doc", "edition": "2025", "url": "https://example.org/guideline"
        }])
        page["recommendations"] = [{
            "doc_id": "doc", "polarity": "positive",
            "review_status": "indexed_verified", "inns": ["levodopa"],
            "section": "initial therapy", "source_url": "https://example.org/guideline",
        }]
        store = SimpleNamespace(active=lambda: None)
        with patch("pharmaradar.therapy.va_guidelines.coverage", return_value=dict(COVERAGE)), \
             patch("pharmaradar.therapy.links.links_for", return_value=[]), \
             patch("pharmaradar.therapy.links.records", return_value=[]):
            attach(page, store)
        self.assertEqual(page["recommendations"][0]["guideline_mention"]["status"], "verified")

    def test_source_rows_preserve_exact_timeout_outcome_without_sha(self):
        rows = source_states([{
            "source": "Europe PMC full text · PMC9810467",
            "status": "source_unavailable", "source_outcome": "timeout",
            "url": "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC9810467/fullTextXML",
            "sha256": None,
        }])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_outcome"], "timeout")
        self.assertIsNone(rows[0]["sha256"])


if __name__ == "__main__":
    unittest.main()

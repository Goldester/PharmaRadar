import unittest

from pharmaradar.therapy import (
    _guideline_mention_fact,
    _market_availability_fact,
    _registration_fact,
)


class TestTherapyRegulatoryStatus(unittest.TestCase):
    def test_reviewed_guideline_recommendation_is_separate_from_label_mention(self):
        page = {"country": "RU", "documents": [
            {"id": "ru-guideline", "url": "https://example.org/guideline", "edition": "2024"}
        ]}
        reviewed = _guideline_mention_fact("recommendations", {
            "doc_id": "ru-guideline", "polarity": "positive", "review_status": "reviewed",
            "source_url": "https://example.org/guideline", "section": "3.2",
        }, page)
        label = _guideline_mention_fact("therapy_evidence", {
            "doc_id": "us-label", "polarity": "positive", "kind": "regulatory_label_indication",
        }, {"country": "US", "documents": []})
        self.assertEqual(reviewed["status"], "verified")
        self.assertEqual(reviewed["value"], "positive_recommendation")
        self.assertEqual(reviewed["date"], "2024")
        self.assertEqual(label["status"], "missing")
        self.assertIn("not a clinical-guideline", label["reason"])

    def test_ru_registration_requires_exact_active_grls_record(self):
        snapshot = {
            "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
            "receipt": "receipt-1", "sha256": "abc", "as_of": "2026-01-01",
            "products": [{"inn": "dupilumab", "registration": "LP-001", "product": "Example", "registered": "2024-01-01",
                          "status": "Действующий", "holder": "Holder"}],
            "status_products": [],
        }
        fact = _registration_fact(None, "RU", "dupilumab", {"documents": []},
                                  grls_lookup=lambda name: snapshot)
        self.assertEqual(fact["status"], "verified")
        self.assertEqual(fact["value"], "registered_active")
        self.assertEqual(fact["date"], "2026-01-01")
        self.assertEqual(fact["source"]["receipt"], "receipt-1")

    def test_no_grls_match_is_unknown_not_proof_of_nonregistration(self):
        snapshot = {
            "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
            "receipt": "receipt-2", "sha256": "def", "as_of": "2026-01-01",
            "products": [], "status_products": [],
        }
        fact = _registration_fact(None, "RU", "mavacamten", {"documents": []},
                                  grls_lookup=lambda name: snapshot)
        self.assertEqual(fact["status"], "missing")
        self.assertIsNone(fact["value"])
        self.assertIn("not proof", fact["reason"])

    def test_fda_application_in_spl_is_a_benchmark_not_current_approval(self):
        page = {
            "documents": [{"id": "US:SPL:1", "url": "https://dailymed.nlm.nih.gov/example",
                           "applications": ["NDA123456"], "edition": "2025-01-01"}],
            "therapy_evidence": [{"doc_id": "US:SPL:1", "generic_names": ["exampledrug"],
                                  "active_substances": ["exampledrug"]}],
        }
        fact = _registration_fact(None, "US", "exampledrug", page)
        self.assertEqual(fact["status"], "benchmark")
        self.assertEqual(fact["value"], "FDA_application_number_listed")
        self.assertIn("not an independent current", fact["reason"])

    def test_price_ceiling_is_a_market_signal_not_market_availability(self):
        records = [{
            "url": "https://example.org/price-register", "receipt": "price-receipt",
            "since": "2026-01-01",
            "details": {"inn": "dupilumab", "ceiling_rub_ex_vat": 12000,
                        "effective_raw": "2026-01-01", "source_date": "2026-01-01"},
        }, {
            "url": "https://example.org/other-price", "receipt": "other-receipt",
            "details": {"inn": "mavacamten", "ceiling_rub_ex_vat": 9999},
        }]
        availability, signals = _market_availability_fact("RU", "dupilumab", records)
        self.assertEqual(availability["status"], "missing")
        self.assertIsNone(availability["value"])
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0]["status"], "benchmark")
        self.assertEqual(signals[0]["value"], 12000)

    def test_manual_review_recommendation_is_benchmark_not_verified(self):
        page = {
            "country": "US",
            "documents": [{"id": "guideline", "edition": "2026"}],
        }
        row = {
            "polarity": "positive",
            "review_status": "needs_manual_review",
            "doc_id": "guideline",
            "source_url": "https://example.test/guideline",
            "section": "recommendations",
            "receipt": {"sha256": "fixture"},
        }

        fact = _guideline_mention_fact("recommendations", row, page)

        self.assertEqual(fact["status"], "benchmark")
        self.assertEqual(fact["review_status"], "needs_manual_review")
        self.assertEqual(fact["reason"], "Source-backed candidate/extraction; clinical review is still required.")

from pharmaradar.therapy import (
    _guideline_mention_fact,
    _market_availability_fact,
    _registration_fact,
)


def test_reviewed_guideline_recommendation_is_separate_from_label_mention():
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
    assert reviewed["status"] == "verified"
    assert reviewed["value"] == "positive_recommendation"
    assert reviewed["date"] == "2024"
    assert label["status"] == "missing"
    assert "not a clinical-guideline" in label["reason"]


def test_ru_registration_requires_exact_active_grls_record():
    snapshot = {
        "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
        "receipt": "receipt-1", "sha256": "abc", "as_of": "2026-01-01",
        "products": [{"registration": "LP-001", "product": "Example", "registered": "2024-01-01",
                      "status": "Действующий", "holder": "Holder"}],
        "status_products": [],
    }
    fact = _registration_fact(None, "RU", "dupilumab", {"documents": []},
                              grls_lookup=lambda name: snapshot)
    assert fact["status"] == "verified"
    assert fact["value"] == "registered_active"
    assert fact["date"] == "2026-01-01"
    assert fact["source"]["receipt"] == "receipt-1"


def test_no_grls_match_is_unknown_not_proof_of_nonregistration():
    snapshot = {
        "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
        "receipt": "receipt-2", "sha256": "def", "as_of": "2026-01-01",
        "products": [], "status_products": [],
    }
    fact = _registration_fact(None, "RU", "mavacamten", {"documents": []},
                              grls_lookup=lambda name: snapshot)
    assert fact["status"] == "missing"
    assert fact["value"] is None
    assert "not proof" in fact["reason"]


def test_fda_application_in_spl_is_a_benchmark_not_current_approval():
    page = {
        "documents": [{"id": "US:SPL:1", "url": "https://dailymed.nlm.nih.gov/example",
                       "applications": ["NDA123456"], "edition": "2025-01-01"}],
        "therapy_evidence": [{"doc_id": "US:SPL:1", "generic_names": ["exampledrug"],
                              "active_substances": ["exampledrug"]}],
    }
    fact = _registration_fact(None, "US", "exampledrug", page)
    assert fact["status"] == "benchmark"
    assert fact["value"] == "FDA_application_number_listed"
    assert "not an independent current" in fact["reason"]


def test_price_ceiling_is_a_market_signal_not_market_availability():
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
    assert availability["status"] == "missing"
    assert availability["value"] is None
    assert len(signals) == 1
    assert signals[0]["status"] == "benchmark"
    assert signals[0]["value"] == 12000

def test_manual_review_recommendation_is_benchmark_not_verified():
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

    assert fact["status"] == "benchmark"
    assert fact["review_status"] == "needs_manual_review"
    assert fact["reason"] == "Source-backed candidate/extraction; clinical review is still required."

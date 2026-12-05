"""Every emitted therapy-discovery source receipt carries an explicit status."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
import unittest

from pharmaradar import guidelines, labels
from radar.guideline_discovery import discover_guidelines


class TherapySourceReceiptTests(unittest.TestCase):
    def test_russian_catalog_receipt_reports_metadata_search_status(self):
        loaded = (([], {}, "a" * 64, []), None)
        store = SimpleNamespace(home=Path("."))
        with patch("pharmaradar.guidelines.library_files.catalog_loader", return_value=loaded), \
             patch("pharmaradar.guidelines.connections.records", return_value=[]), \
             patch("pharmaradar.guidelines.connections.status", return_value={}):
            result = guidelines.russian(store, {"code": "C34", "family_code": "C34"}, object())
        source = result["discovery"]["sources"][0]
        self.assertEqual(source["status"], "not_found_in_checked_search")
        self.assertEqual(source["url"], "https://data.mendeley.com/datasets/jcpbp85rph/1")
        self.assertEqual(source["sha256"], "a" * 64)

    def test_primary_us_extraction_receipt_is_not_left_unclassified(self):
        item = {
            "pmid": "12345678",
            "title": "American Thoracic Society Clinical Practice Guideline for lung cancer",
            "authorString": "American Thoracic Society",
            "pubYear": "2025",
        }
        def loader(url):
            if "search?" in url:
                return {"resultList": {"result": [item]}, "hitCount": 1}, "b" * 64
            raise OSError("Synthetic bounded source unavailable")
        result = discover_guidelines(
            {"family_name_en": "lung cancer", "code": "C34", "family_code": "C34"},
            loader,
        )
        receipt = next(x for x in result[2] if x["source"] == "primary US guideline extraction")
        self.assertEqual(receipt["status"], "needs_manual_review")
        self.assertEqual(receipt["primary_candidates"], 1)


class DailyMedNet:
    def __init__(self, unavailable=()):
        self.unavailable = set(unavailable)

    def json(self, url, ttl):
        target = parse_qs(urlparse(url).query)["drug_name"][0]
        if target in self.unavailable:
            raise OSError("Synthetic DailyMed outage")
        return SimpleNamespace(payload={"data": []})


class DailyMedAggregateReceiptTests(unittest.TestCase):
    def discover(self, targets, unavailable=(), imported=()):
        store = SimpleNamespace(home=Path("."))
        with patch("pharmaradar.labels.products", return_value=list(targets)), \
             patch("pharmaradar.labels.connections.records", return_value=list(imported)):
            result = labels.discover(store, {"family_name_en": "lung cancer"}, DailyMedNet(unavailable))
        return result["discovery"]["sources"][-1]

    def test_empty_targets_are_explicitly_not_requested(self):
        receipt = self.discover([])
        self.assertEqual(receipt["status"], "not_requested")

    def test_completed_search_without_indication_match_is_not_found(self):
        receipt = self.discover(["osimertinib"])
        self.assertEqual(receipt["status"], "not_found_in_checked_search")

    def test_mixed_completed_and_unavailable_targets_are_partial(self):
        receipt = self.discover(["osimertinib", "macitentan"], unavailable={"macitentan"})
        self.assertEqual(receipt["status"], "partial")

    def test_mixed_receipts_remain_partial_even_when_one_target_matches(self):
        status = labels._aggregate_dailymed_status(
            ["osimertinib", "macitentan"],
            [{"status": "checked"}, {"status": "source_unavailable"}],
            [{"indication": "synthetic match"}],
            [],
        )
        self.assertEqual(status, "partial")

    def test_all_unavailable_targets_are_source_unavailable(self):
        receipt = self.discover(["osimertinib"], unavailable={"osimertinib"})
        self.assertEqual(receipt["status"], "source_unavailable")


if __name__ == "__main__":
    unittest.main()

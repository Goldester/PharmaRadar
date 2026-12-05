"""Every emitted therapy-discovery source receipt carries an explicit status."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from pharmaradar import guidelines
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
        self.assertEqual(source["status"], "no_matches")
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


if __name__ == "__main__":
    unittest.main()

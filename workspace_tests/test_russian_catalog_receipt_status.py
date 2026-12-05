"""Russian guideline catalogue must label an empty checked search explicitly."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pharmaradar import guidelines


class RussianCatalogueReceiptTests(unittest.TestCase):
    def test_russian_catalogue_receipt_reports_checked_no_match(self):
        loaded = (([], {}, "a" * 64, []), None)
        store = SimpleNamespace(home=Path("."))
        with patch("pharmaradar.guidelines.library_files.catalog_loader", return_value=loaded), \
             patch("pharmaradar.guidelines.connections.records", return_value=[]), \
             patch("pharmaradar.guidelines.connections.status", return_value={}):
            result = guidelines.russian(
                store,
                {"code": "C34", "family_code": "C34"},
                object(),
            )

        source = result["discovery"]["sources"][0]
        self.assertEqual(source["status"], "not_found_in_checked_search")
        self.assertEqual(
            source["url"], "https://data.mendeley.com/datasets/jcpbp85rph/1"
        )
        self.assertEqual(source["sha256"], "a" * 64)

    def test_russian_catalogue_receipt_reports_found_match(self):
        loaded = (([], {}, "b" * 64, []), None)
        store = SimpleNamespace(home=Path("."))
        document = {"locator": {"code_version": "716_2"}}
        empty_report = {
            "documents": [], "guideline_evidence": [], "modality_evidence": [],
            "guideline_candidates": [], "related_document_evidence": [],
        }
        with patch("pharmaradar.guidelines.library_files.catalog_loader", return_value=loaded), \
             patch("pharmaradar.guidelines.connections.records", return_value=[]), \
             patch("pharmaradar.guidelines.connections.status", return_value={}), \
             patch("pharmaradar.guidelines.discovery.select", return_value=[document]), \
             patch("pharmaradar.guidelines.discovery.discover_ru", return_value=empty_report):
            result = guidelines.russian(
                store,
                {"code": "G20", "family_code": "G20"},
                object(),
            )

        source = result["discovery"]["sources"][0]
        self.assertEqual(source["status"], "found")
        self.assertEqual(source["matched"], 1)
        self.assertEqual(source["checked"], 1)
        self.assertEqual(source["sha256"], "b" * 64)


if __name__ == "__main__":
    unittest.main()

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


if __name__ == "__main__":
    unittest.main()

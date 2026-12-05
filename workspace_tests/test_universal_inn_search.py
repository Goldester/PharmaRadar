import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pharmaradar.commerce import identity as resolve_workspace_identity
from radar.commercial.identity_resolution import resolve_molecule
from radar.commercial.molecule_dossier import auto_collect_molecule


class OfflineChEMBL:
    def get(self, _url):
        raise OSError("synthetic ChEMBL offline")


class EmptyChEMBL:
    def get(self, url):
        return SimpleNamespace(
            payload={"molecules": [], "page_meta": {"total_count": 0, "next": None}},
            reference=lambda: {"url": url, "source_date": "2026-12-05"},
        )


class UniversalInnSearchTests(unittest.TestCase):
    def resolve(self, query, products=None):
        return resolve_molecule(
            EmptyChEMBL(),
            query,
            grls_loader=lambda _query, identity_lookup=False: {"products": products or []},
            crosswalk_path=None,
        )

    def test_unmapped_russian_inns_still_produce_bounded_clinical_search_terms(self):
        # Three unrelated therapy areas; no prepared molecule cards, crosswalk
        # records or ChEMBL exact-name hits are supplied.
        for inn in ("мацитентан", "канакинумаб", "ралинепаг"):
            with self.subTest(inn=inn):
                result = self.resolve(inn, [{"inn": inn, "product": "synthetic GRLS product"}])
                self.assertEqual(result["status"], "russian_name_candidate")
                self.assertTrue(result["clinical_search_terms"])
                self.assertLessEqual(len(result["clinical_search_terms"]), 7)
                self.assertEqual(result["clinical_search_terms_basis"], "unverified_transliteration_search_hints")
                self.assertFalse(result["clinical_search_terms_verified"])
                self.assertEqual(result["russian_inn_candidate"], inn)
                self.assertEqual(result["russian_inn_basis"], "grls_or_local_crosswalk")

    def test_unknown_russian_name_without_grls_still_runs_search_only(self):
        result = self.resolve("ксенобромалин")
        self.assertEqual(result["status"], "unresolved")
        self.assertTrue(result["clinical_search_terms"])
        self.assertEqual(result["clinical_search_terms_basis"], "unverified_transliteration_search_hints")
        self.assertIsNone(result["russian_inn_candidate"])
        self.assertIsNone(result["russian_inn_basis"])

    def test_search_only_identity_reaches_general_dossier_collector(self):
        identity = self.resolve("мацитентан", [{"inn": "мацитентан"}])
        with patch(
            "radar.commercial.molecule_dossier.collect_molecule",
            return_value={"schema": "pharmaradar.commercial.molecule_dossier.v1",
                          "status": "preliminary_not_approved", "indication_dossiers": []},
        ) as collect:
            result = auto_collect_molecule(
                object(), "мацитентан", resolver=lambda *_: identity,
            )
        collect.assert_called_once()
        self.assertEqual(collect.call_args.kwargs["ru_inn"], "мацитентан")
        self.assertTrue(result["identity_search_only"])
        self.assertEqual(result["identity_resolution_status"], "russian_name_candidate")
        self.assertIn("не подтверждение международной идентичности", result["identity_warning"])
        self.assertEqual(result["identity_resolution"], identity)

    def test_unavailable_chembl_identifier_remains_a_search_hint(self):
        result = resolve_molecule(
            OfflineChEMBL(), "CHEMBL1234567",
            grls_loader=lambda _query, identity_lookup=False: {"products": []},
            crosswalk_path=None,
        )
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["clinical_search_terms"], ["CHEMBL1234567"])
        self.assertEqual(result["clinical_search_terms_basis"], "unverified_search_hints")
        self.assertFalse(result["clinical_search_terms_verified"])

    def test_unknown_russian_query_is_forwarded_to_ru_market_search_without_grls(self):
        identity = self.resolve("ксенобромалин")
        with patch(
            "radar.commercial.molecule_dossier.collect_molecule",
            return_value={"schema": "pharmaradar.commercial.molecule_dossier.v1",
                          "status": "preliminary_not_approved", "indication_dossiers": []},
        ) as collect:
            auto_collect_molecule(
                object(), "ксенобромалин", resolver=lambda *_: identity,
            )
        self.assertEqual(collect.call_args.kwargs["ru_inn"], "ксенобромалин")

    def test_unmapped_latin_inn_or_research_code_remains_searchable_and_unverified(self):
        result = self.resolve("NEW-INN-42")
        self.assertEqual(result["status"], "literal_registry_search_only")
        self.assertEqual(result["clinical_search_terms"], ["NEW-INN-42"])
        self.assertEqual(result["clinical_search_terms_basis"], "unverified_search_hints")
        self.assertFalse(result["clinical_search_terms_verified"])

    def test_catalog_identity_survives_price_rows_without_optional_inn(self):
        class Cursor:
            def fetchone(self):
                return ("Retatrutide", json.dumps({"aliases": {}, "external_ids": {}}))

        class CatalogDb:
            def execute(self, query, _params=()):
                if "SELECT display,identity_data FROM molecule" in query:
                    return Cursor()
                return []

        @contextmanager
        def read_catalog(_folder):
            yield CatalogDb()

        with tempfile.TemporaryDirectory() as directory:
            store = SimpleNamespace(home=Path(directory), active=lambda: "synthetic-demo-catalog")
            with (
                patch("pharmaradar.commerce.links.find", return_value=["CHEMBL1234567"]),
                patch("pharmaradar.commerce.links.series", return_value=[]),
                patch("pharmaradar.commerce.links.records", return_value=[{"details": {}}]),
                patch("pharmaradar.commerce.catalog.read", side_effect=read_catalog),
            ):
                result = resolve_workspace_identity(
                    store, SimpleNamespace(), "Retatrutide",
                    lambda *_args, **_kwargs: {"products": []},
                )
        self.assertEqual(result["status"], "local_catalog")
        self.assertTrue(result["clinical_search_terms"])

    def test_multiple_russian_registration_candidates_remain_ambiguous(self):
        result = self.resolve("неоднозначное мно", [
            {"inn": "вещество-а"}, {"inn": "вещество-б"},
        ])
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["clinical_search_terms"], [])
        self.assertEqual(len(result["russian_name_candidates"]), 2)


if __name__ == "__main__":
    unittest.main()

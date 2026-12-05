import unittest

from pharmaradar.market import _annotate_price_pack_matches, pack
from radar.commercial.preliminary_potential import price_anchors
from radar.commercial.xlsx_export import _evidence_rows


class RegisteredPricePackMatchingTest(unittest.TestCase):
    def price_row(self, presentation, registry_id, *, parsed=None, active=True):
        return {
            "inn": "дапаглифлозин",
            "registration": "ЛП-0001",
            "presentation": presentation,
            "parsed_pack": parsed if parsed is not None else pack(presentation),
            "effective_raw": "2026-01-01",
            "registry_id": registry_id,
            "ceiling_rub_ex_vat": "1000.00",
            "active_marker": active,
            "status_label": "Действует" if active else "Не действует",
            "registry_url": f"https://pots.minzdrav.gov.ru/public_price_limits/{registry_id}",
            "source": {
                "url": "https://pots.minzdrav.gov.ru/public_price_limits?q%5Bmnn_or_inn_ru_name_cont%5D=дапаглифлозин",
                "sha256": "a" * 64,
                "retrieved_at": "2026-12-05T12:00:00+00:00",
            },
        }

    def grls(self, forms=None):
        record = {"registration": "ЛП-0001", "product": "Example", "inn": "дапаглифлозин"}
        if forms is not None:
            record["forms"] = forms
        return record

    def report(self, matches, without=None, status="complete"):
        return {
            "inn": "дапаглифлозин",
            "price_rows_matched_to_grls": matches,
            "price_rows_without_grls_match": without or [],
            "price_registry": {"status": status, "complete": status == "complete"},
            "summary": {},
        }

    def test_generic_package_parser_extracts_form_strength_and_units(self):
        tablet = pack("таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные")
        self.assertEqual((tablet["form"], tablet["strength"], tablet["strength_unit"],
                          tablet["units_per_pack"], tablet["unit"]),
                         ("tablet", "10", "мг", 30, "tablet"))
        comma_decimal = pack("таблетки, покрытые пленочной оболочкой, 10 мг, 30,0 шт. — упаковки ячейковые контурные (1) — пачки картонные")
        self.assertEqual(comma_decimal["units_per_pack"], 30)
        blister_pack = pack("таблетки, покрытые пленочной оболочкой, 5 мг, 60.0 шт. — блистеры (15) — пачки картонные")
        self.assertEqual((blister_pack["units_per_pack"], blister_pack["units_per_blister"],
                          blister_pack["blisters_per_pack"]), (60, 15, 4))
        self.assertIsNone(pack("таблетки, покрытые пленочной оболочкой, 5 мг, 15.0 шт. — блистеры (4) — пачки картонные"))
        self.assertIsNone(pack("таблетки, покрытые пленочной оболочкой, 5 мг, 30.0 шт. — банки (2) — пачки картонные"))
        capsule = pack("Капсулы, 50 мг, 30,0 шт. — блистеры (2) — пачки картонные")
        self.assertEqual((capsule["form"], capsule["strength"], capsule["strength_unit"],
                          capsule["units_per_pack"], capsule["unit"],
                          capsule["units_per_blister"], capsule["blisters_per_pack"]),
                         ("capsule", "50", "мг", 30, "capsule", 2, 15))
        ampoule = pack("Раствор для инъекций, 10 мг/мл, 5 мл — ампулы (5) — пачка картонная")
        self.assertEqual((ampoule["form"], ampoule["strength"], ampoule["strength_unit"],
                          ampoule["volume_ml"], ampoule["units_per_pack"], ampoule["unit"]),
                         ("solution_for_injection", "10", "мг/мл", "5", 5, "ampoule"))
        inhaler = pack("Порошок для ингаляций, 100 мкг/доза, 200 доз, 1 ингалятор")
        self.assertEqual((inhaler["form"], inhaler["strength"], inhaler["strength_unit"],
                          inhaler["units_per_pack"], inhaler["unit"], inhaler["doses_per_pack"]),
                         ("powder_for_inhalation", "100", "мкг/доза", 1, "inhaler", 200))
        self.assertIsNone(pack("Капсулы, 50 мг"))

    def test_only_exact_registration_and_parsed_pack_reaches_price_anchors(self):
        exact = self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные", "REG-1")
        mismatch = self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные", "REG-2")
        unparsed = self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг", "REG-3")
        inactive = self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные", "REG-5", active=False)
        report = self.report([
            {"price": exact, "grls_match": self.grls(), "match_basis": "exact registration"},
            {"price": mismatch, "grls_match": self.grls("таблетки, покрытые пленочной оболочкой, 5 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные"), "match_basis": "exact registration"},
            {"price": unparsed, "grls_match": self.grls(), "match_basis": "exact registration"},
            {"price": inactive, "grls_match": self.grls(), "match_basis": "exact registration"},
        ], without=[self.price_row("Капсулы, 50 мг, 30 шт.", "REG-4")])
        _annotate_price_pack_matches(report)
        self.assertEqual(len(report["price_rows_matched_to_grls"]) +
                         len(report["price_rows_needing_pack_review"]) +
                         len(report["price_rows_inactive"]), 4)
        self.assertNotIn("price_rows_matched_to_grls_all", report)
        self.assertEqual(len(report["price_rows_matched_to_grls"]), 1)
        self.assertEqual(len(report["price_rows_needing_pack_review"]), 2)
        self.assertEqual(len(report["price_rows_inactive"]), 1)
        self.assertEqual(report["price_rows_inactive"][0]["pack_match_status"], "inactive_price_row")
        self.assertEqual(report["price_rows_matched_to_grls"][0]["pack_match_status"],
                         "exact_registration_pack_parsed")
        self.assertIsNone(report["price_rows_matched_to_grls"][0]["presentation_match"])
        self.assertEqual(report["price_rows_needing_pack_review"][0]["pack_match_status"],
                         "package_mismatch")
        self.assertEqual(report["price_rows_needing_pack_review"][1]["pack_match_status"],
                         "needs_manual_review")
        self.assertEqual(report["price_rows_without_grls_match"][0]["pack_match_status"],
                         "no_grls_registration_match")
        anchors = price_anchors({"query": "дапаглифлозин", "result": report}, "target")
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0]["kind"], "registered_ceiling")
        self.assertFalse(anchors[0]["usable_as_target_net_price"])
        self.assertEqual(exact["status"], "benchmark")
        self.assertEqual(exact["value"], "1000.00")
        evidence, sources = _evidence_rows({"market": report})
        self.assertTrue(any(x[1] == "1000.00" and x[3] == "benchmark" and x[9] for x in evidence))
        self.assertTrue(any("pots.minzdrav.gov.ru" in str(x[1]) for x in sources))
        self.assertEqual(report["price_pack_match_summary"]["manual_import_endpoint"],
                         "/api/source-import?source=prices&consent=true&date=YYYY-MM-DD")

    def test_incomplete_registry_search_is_not_reported_as_exhaustive(self):
        report = self.report([
            {"price": self.price_row("Капсулы, 50 мг, 30 шт.", "REG-1"),
             "grls_match": self.grls(), "match_basis": "exact registration"},
        ], status="partial")
        report["price_registry"]["complete"] = False
        _annotate_price_pack_matches(report)
        self.assertEqual(report["price_pack_match_summary"]["status"], "partial_source_with_exact_options")
        self.assertFalse(report["price_pack_match_summary"]["source_complete"])
        self.assertEqual(len(report["price_rows_matched_to_grls"]), 1)

    def test_multiple_exact_package_options_are_returned_without_selection(self):
        rows = [
            {"price": self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные", "REG-1"),
             "grls_match": self.grls(), "match_basis": "exact registration"},
            {"price": self.price_row("таблетки, покрытые пленочной оболочкой, 10 мг, 60.0 шт. — банки (1) — пачки картонные", "REG-2"),
             "grls_match": self.grls(), "match_basis": "exact registration"},
        ]
        report = self.report(rows)
        _annotate_price_pack_matches(report)
        self.assertEqual(report["price_pack_match_summary"]["status"], "multiple_exact_pack_options")
        self.assertEqual(len(report["price_pack_match_summary"]["options"]), 2)
        self.assertEqual(len(report["price_rows_matched_to_grls"]), 2)
        self.assertTrue(all(row["presentation_match"] is None for row in report["price_rows_matched_to_grls"]))
        anchors = price_anchors({"query": "дапаглифлозин", "result": report}, "target")
        self.assertEqual(len(anchors), 2)

    def test_exact_grls_presentation_is_marked_and_structural_only_match_is_not_promoted(self):
        presentation = "таблетки, покрытые пленочной оболочкой, 10 мг, 30.0 шт. — упаковки ячейковые контурные (1) — пачки картонные"
        exact = {"price": self.price_row(presentation, "REG-1"),
                 "grls_match": self.grls(presentation), "match_basis": "exact registration"}
        report = self.report([exact])
        _annotate_price_pack_matches(report)
        self.assertEqual(report["price_rows_matched_to_grls"][0]["presentation_match"], "exact_text")
        self.assertEqual(report["price_rows_matched_to_grls"][0]["pack_match_status"],
                         "exact_cross_source_pack_match")

        different_text_same_pack = "таблетки, покрытые пленочной оболочкой, 10 мг, 30 шт. — упаковки ячейковые контурные (1) — пачки картонные"
        candidate = {"price": self.price_row(presentation, "REG-2"),
                     "grls_match": self.grls(different_text_same_pack), "match_basis": "exact registration"}
        report = self.report([candidate])
        _annotate_price_pack_matches(report)
        self.assertEqual(report["price_rows_matched_to_grls"], [])
        self.assertEqual(report["price_rows_needing_pack_review"][0]["pack_match_status"],
                         "structured_match_requires_review")
        self.assertEqual(report["price_rows_needing_pack_review"][0]["presentation_match"],
                         "not_established")
        anchors = price_anchors({"query": "дапаглифлозин", "result": report}, "target")
        self.assertEqual(anchors, [])

    def test_unavailable_source_exposes_existing_import_route(self):
        report = self.report([], status="unavailable_or_blocked")
        _annotate_price_pack_matches(report)
        summary = report["price_pack_match_summary"]
        self.assertEqual(summary["status"], "source_unavailable_or_import_required")
        self.assertFalse(summary["source_complete"])
        self.assertIn("Sources", summary["manual_import_path"])
        self.assertEqual(summary["manual_import_endpoint"],
                         "/api/source-import?source=prices&consent=true&date=YYYY-MM-DD")


if __name__ == "__main__":
    unittest.main()

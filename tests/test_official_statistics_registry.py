import unittest

from radar.commercial.official_statistics import DIAREGISTRY_SOURCE, discover, matching
from radar.commercial.molecule_dossier import _search_official_statistics


PAGE = """<html><body>
<h2>Распространенность СД 2 типа в РФ на 01.01.2026</h2>
<table>
<tr><th>Регион</th><th>кол-во чел</th><th>на 100 тыс нас.</th></tr>
<tr><td>РФ 89 регионов</td><td>5 366 995</td><td>3569</td></tr>
</table>
</body></html>""".encode("utf-8")


class FakeNetwork:
    live = True

    def __init__(self):
        self.log = {}
        self.stage_value = None

    def stage(self, value):
        self.stage_value = value

    def read(self, url, check, *, ttl, limit):
        meta = {"final": url}
        check(PAGE, meta)
        self.log["registry"] = {"url": url, "status": "downloaded"}
        return PAGE, {"url": url, "sha256": "a" * 64,
                      "retrieved_at": "2026-12-05T12:00:00+00:00"}


class FakeClient:
    def __init__(self):
        self.net = FakeNetwork()


class FederalDiabetesRegistryTest(unittest.TestCase):
    def fetch(self, url):
        self.assertEqual(url, DIAREGISTRY_SOURCE["url"])
        return PAGE, {"url": url, "sha256": "a" * 64,
                      "retrieved_at": "2026-12-05T12:00:00+00:00"}, "downloaded"

    def test_public_t2d_row_is_a_dated_benchmark(self):
        result = discover("Type 2 Diabetes Mellitus", fetch=self.fetch)
        self.assertEqual(result["status"], "found")
        self.assertEqual({r["unit"]: r["value"] for r in result["records"]},
                         {"persons": 5366995, "per_100000_population": 3569.0})
        for row in result["records"]:
            self.assertEqual(row["year"], 2026)
            self.assertEqual(row["source_date"], "2026-01-01")
            self.assertEqual(row["status"], "benchmark")
            self.assertEqual(row["scope"], "reported_group")
            self.assertEqual(row["codes"], ["E11"])
            self.assertEqual(row["source"]["network_status"], "downloaded")
            self.assertEqual(row["source"]["sha256"], "a" * 64)
            self.assertIsNone(row["eligible_population"])
            self.assertFalse(row["usable_as_eligible_population"])
            self.assertFalse(row["usable_in_financial_model"])
        self.assertEqual(matching(result["records"], "E11", str.casefold)[0]["match_scope"],
                         "related_group_not_exact")
        self.assertEqual(matching(result["records"], "E11.9", str.casefold), [])

    def test_shared_network_client_is_used_by_standard_search_helper(self):
        client = FakeClient()
        result = _search_official_statistics(client, "Type 2 Diabetes Mellitus")
        self.assertEqual(result["status"], "found")
        self.assertEqual(client.net.stage_value, "Российская статистика · Type 2 Diabetes Mellitus")
        self.assertEqual(result["search"]["network_status"], "downloaded")

    def test_registry_row_can_be_parsed_from_non_table_text(self):
        page = """<html><body>
        <h2>Распространенность СД 2 типа в РФ на 01.01.2026</h2>
        <div>РФ 89 регионов | 5 366 995 | 3569</div>
        </body></html>""".encode("utf-8")
        result = discover("E11", fetch=lambda url: (page, {"url": url}, "downloaded"),
                          aliases=None, codes=None)
        self.assertEqual({r["unit"]: r["value"] for r in result["records"]},
                         {"persons": 5366995, "per_100000_population": 3569.0})

    def test_unmatched_indication_does_not_query_registry(self):
        calls = []
        for indication in ("retatrutide obesity", "pulmonary arterial hypertension", "obesity"):
            with self.subTest(indication=indication):
                result = discover(indication, fetch=lambda url: calls.append(url))
                self.assertEqual(result["status"], "no_matching_source")
                self.assertEqual(result["search"]["network_status"], "not_queried")
        self.assertEqual(calls, [])

    def test_supplier_failure_is_partial(self):
        result = discover("СД2", fetch=lambda url: (_ for _ in ()).throw(OSError("offline")),
                          network_enabled=False)
        self.assertEqual(result["status"], "source_unavailable")
        self.assertEqual(result["records"], [])
        self.assertEqual(result["search"]["network_status"], "error")

    def test_changed_page_requires_manual_review(self):
        result = discover("E11", fetch=lambda url: (b"<html><body>updated layout</body></html>",
                          {"url": url, "sha256": "b" * 64, "retrieved_at": "2026-12-05"}, "downloaded"))
        self.assertEqual(result["status"], "needs_manual_review")
        self.assertEqual(result["records"], [])


if __name__ == "__main__":
    unittest.main()

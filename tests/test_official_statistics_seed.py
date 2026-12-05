import unittest
from radar.commercial.official_statistics import matching
from radar.commercial.official_statistics_seed import records


class NationalFactsTest(unittest.TestCase):
    def test_national_group_counts_and_rates(self):
        for term, count, rate, page in [('N18', 182976, 124.9, 136), ('G40', 392412, 268.0, 38)]:
            with self.subTest(term=term):
                rows = matching(records(), term, str.casefold)
                self.assertEqual(len(rows), 4)
                self.assertEqual({r['unit']: r['value'] for r in rows if r['year']==2023}, {'persons':count, 'per_100000_population':rate})
                for r in rows:
                    self.assertEqual(r['match_scope'], 'related_group_not_exact')
                    self.assertEqual(r['locator']['page'], page)
                    self.assertFalse(r['usable_in_financial_model'])
                    self.assertIsNone(r['eligible_population'])

    def test_no_subtype_projection_or_duplicate_ids(self):
        rows = records()
        self.assertEqual(len({r['id'] for r in rows}), 10)
        self.assertEqual(matching(rows, 'N18.4', str.casefold), [])
        self.assertEqual(matching(rows, 'G40.0', str.casefold), [])
        self.assertEqual(matching(rows, 'E11.9', str.casefold), [])

    def test_diaregistry_t2d_snapshot_is_benchmark_only(self):
        rows = matching(records(), "type 2 diabetes mellitus", str.casefold)
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["unit"]: r["value"] for r in rows},
                         {"persons": 5366995, "per_100000_population": 3569.0})
        self.assertTrue(all(r["match_scope"] == "related_group_not_exact" for r in rows))
        self.assertTrue(all(r["status"] == "benchmark" for r in rows))
        self.assertTrue(all(r["year"] == 2026 and r["source_date"] == "2026-01-01" for r in rows))
        self.assertTrue(all(r["geography"] == "Российская Федерация" for r in rows))
        self.assertTrue(all(r["population"] and r["denominator_definition"] for r in rows))
        self.assertTrue(all(r["source"]["url"] == "https://sd.diaregistry.ru/content/o-proekte.html" for r in rows))
        self.assertTrue(all(r["usable_in_financial_model"] is False for r in rows))
        self.assertTrue(all(r["eligible_population"] is None for r in rows))


if __name__ == '__main__': unittest.main()

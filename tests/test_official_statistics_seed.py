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
        self.assertGreaterEqual(len({r['id'] for r in rows}), 12)
        e11 = matching(rows, 'E11', str.casefold)
        self.assertGreaterEqual(len(e11), 4)
        self.assertEqual({r['value'] for r in e11 if r['year'] == 2023 and r['unit'] == 'persons'}, {5168374})
        self.assertEqual(matching(rows, 'N18.4', str.casefold), [])
        self.assertEqual(matching(rows, 'G40.0', str.casefold), [])


if __name__ == '__main__': unittest.main()

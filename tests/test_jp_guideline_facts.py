import unittest
from radar.jp_guideline_facts import checked_facts, LICENSE


class JapanGuidelineFactsTest(unittest.TestCase):
    def test_edition_and_license_and_distinct_cohorts(self):
        docs, rows = checked_facts({'code': 'N18'})
        self.assertEqual(docs[0]['edition'], '2023')
        self.assertEqual(docs[0]['publication_date'], '2024-05-07')
        self.assertEqual([(r['locator']['cq'], r['strength']) for r in rows], [('4-5', '1A'), ('11-3', '1B')])
        self.assertIn('None D', rows[1]['limitations'])
        self.assertNotEqual(rows[0]['cohort'], rows[1]['cohort'])
        for r in rows:
            self.assertEqual(r['attribution']['license_url'], LICENSE)
            self.assertFalse(r['consumer_drug_projection_allowed'])
            self.assertFalse(r['redistribution_allowed'])
            self.assertIsNone(r['timing']['exact_date'])
            self.assertEqual(r['inns'], [])

    def test_no_extension_to_subtype_or_other_disease(self):
        for code in ('N18.4', 'G40', None):
            self.assertEqual(checked_facts({'code':code}), ([], []))

if __name__ == '__main__': unittest.main()

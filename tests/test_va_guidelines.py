import unittest
from radar.va_guidelines import catalogue, checked_facts, coverage


class VAGuidelinesTest(unittest.TestCase):
    def test_generic_catalogue(self):
        html = b'''<a href="/guidelines/">Guidelines</a>
        <a href="/guidelines/cd/synth/">Synthetic disease (2025)</a>
        <a href="/guidelines/cd/synth/index.asp">Synthetic disease</a>
        <a href="https://www.healthquality.va.gov.evil.invalid/guidelines/cd/synth/">Synthetic disease</a>
        <a href="/guidelines/cd/synth/document.pdf">Synthetic disease</a>'''
        rows = catalogue(html, 'Synthetic disease')
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['edition'])
        self.assertEqual(rows[0]['status'], 'needs_manual_review')
        self.assertEqual(catalogue(html, 'Other disease'), [])

    def test_invalid_catalogue(self):
        with self.assertRaises(ValueError): catalogue(b'<a href="/login">Sign in</a>', 'Disease')

    def test_facts_no_subtype_or_finance_projection(self):
        docs, rows = checked_facts({'code':'N18'})
        self.assertEqual(len(docs), 1)
        self.assertEqual([r['locator']['recommendation'] for r in rows], [15, 16, 18])
        for r in rows:
            self.assertFalse(r['consumer_drug_projection_allowed'])
            self.assertIsNone(r['timing']['exact_date'])
            self.assertEqual(r['inns'], [])
            self.assertEqual(r['review_status'], 'source_checked_needs_clinical_review')
        self.assertEqual(checked_facts({'code':'N18.4'}), ([], []))
        self.assertEqual(checked_facts({'code':'G40'}), ([], []))

    def test_distinct_coverage(self):
        _, rows = checked_facts({'code':'N18'})
        result = coverage(dict(therapy_evidence=[{}]*14, guideline_evidence=rows,
                               recommendations=[dict(review_status='needs_manual_review')]))
        self.assertEqual(result['regulatory_label_evidence'], 14)
        self.assertEqual(result['source_checked'], 3)
        self.assertEqual(result['indexed_reviewed'], 0)
        self.assertEqual(result['unreviewed_transcriptions'], 1)

if __name__ == '__main__': unittest.main()

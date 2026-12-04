import unittest
from radar.commercial.cohort_reference_seed import records
from radar.commercial.cohort_reference import matching


class OpenPublicationReferences(unittest.TestCase):
    def test_ckd_standardized_rate_is_not_a_patient_count(self):
        row, = matching(records(), 'N18', str.casefold)
        self.assertEqual(row['value'], 6.5)
        self.assertEqual(row['confidence_interval_95'], [5.4, 7.7])
        self.assertIsNone(row['denominator']['count'])
        self.assertIsNone(row['denominator']['numerator_count'])
        self.assertFalse(row['national_extrapolation_allowed'])

    def test_epilepsy_symptoms_are_not_active_epilepsy(self):
        row, = matching(records(), 'G40', str.casefold)
        self.assertEqual(row['value'], 1.51)
        self.assertEqual(row['denominator']['count'], 1523)
        self.assertEqual(row['denominator']['numerator_count'], 23)
        self.assertIn('Lifetime', row['outcome'])
        self.assertFalse(row['usable_in_financial_model'])

    def test_exact_alias_only(self):
        self.assertEqual(matching(records(), 'focal epilepsy', str.casefold), [])
        self.assertEqual(matching(records(), 'N18.4', str.casefold), [])


if __name__ == '__main__': unittest.main()

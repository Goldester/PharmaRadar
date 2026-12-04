"""Synthetic workspace source snapshots; no real registry or patient data."""
import unittest
from copy import deepcopy

from pharmaradar.ru_sources import collect, FUND, ACCESS_SCHEMA


class WorkspaceSourcesTest(unittest.TestCase):
    def setUp(self):
        self.inn = 'Синтетический препарат'
        self.snapshot = dict(status='snapshot_parsed', as_of='2000-01-02', sha256='a'*64,
                             receipt='receipt-a', origin='user_supplied', coverage={'rows_scanned': 2},
                             products=[dict(inn=self.inn, receipt='receipt-a', snapshot_date='2000-01-02',
                                            status='Действующий', source_row=4, registration='SYNTHETIC', product='SYNTHETIC')])
        self.access = dict(schema=ACCESS_SCHEMA, status='found', source=dict(url=FUND, observed_on='2000-01-02',
                           sha256='b'*64, library_receipt='receipt-b', counts={'1': 2, '2': 2}),
                           records=[dict(raw_name=self.inn, source_url=FUND, status_as_of='2000-01-02',
                                         locator={'list': 2, 'row': 1}, board_meeting_dates=['2000-01-01'],
                                         eligibility=['fabricated'], funded_patients=123)], funded_share=0.7)

    def collect(self, **changes):
        args = dict(grls_lookup=lambda _: deepcopy(self.snapshot), access_lookup=lambda _: deepcopy(self.access),
                    normalize=str.casefold, identity_basis='transliteration_search_only')
        return collect(self.inn, **dict(args, **changes))

    def test_found_sources_do_not_feed_finance(self):
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'found')
        self.assertEqual(r['registration']['records'][0]['status_as_of'], '2000-01-02')
        self.assertEqual(r['access_programs'][0]['records'][0]['board_meeting_dates'], ['2000-01-01'])
        self.assertEqual(r['access_programs'][0]['records'][0]['eligibility'], [])
        self.assertIsNone(r['access_programs'][0]['records'][0]['funded_patients'])
        self.assertIsNone(r['access_programs'][0]['funded_share'])
        self.assertFalse(r['finance_ready'])
        self.assertFalse(r['query']['molecule_link_verified'])

    def test_no_imports_not_negative(self):
        r = self.collect(grls_lookup=lambda _: {'status': 'not_installed'}, access_lookup=None)
        self.assertEqual(r['registration']['status'], 'source_unavailable')
        self.assertEqual(r['access_programs'][0]['status'], 'source_unavailable')
        self.assertEqual(r['registration']['coverage'], 'none')

    def test_valid_bounded_no_match(self):
        self.snapshot['products'] = []
        self.access.update(status='not_found_in_checked_edition', records=[])
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'not_found_in_checked_snapshot')
        self.assertEqual(r['access_programs'][0]['status'], 'not_found_in_checked_edition')
        self.assertEqual(r['registration']['coverage'], 'partial')
        self.assertIsNone(r['funded_patients'])

    def test_bad_receipt_no_positive_or_negative(self):
        self.snapshot['products'][0]['receipt'] = 'other'
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'needs_manual_review')
        self.assertEqual(r['registration']['records'], [])
        self.assertEqual(r['access_programs'][0]['status'], 'found')

    def test_nonexact_inn(self):
        self.snapshot['products'][0]['inn'] += ' + another'
        self.access['records'][0]['raw_name'] += ' + another'
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'needs_manual_review')
        self.assertEqual(r['access_programs'][0]['status'], 'needs_manual_review')

    def test_future_or_invalid_snapshot(self):
        self.snapshot['as_of'] = '2999-01-01'
        self.access['source']['observed_on'] = 'invalid'
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'needs_manual_review')
        self.assertEqual(r['access_programs'][0]['status'], 'needs_manual_review')

    def test_source_failure_independent(self):
        def broken(_):
            raise OSError('private path')
        r = self.collect(access_lookup=broken)
        self.assertEqual(r['registration']['status'], 'found')
        self.assertEqual(r['access_programs'][0]['status'], 'source_unavailable')
        self.assertNotIn('private path', str(r))

    def test_empty_or_inconsistent_counts(self):
        self.snapshot['coverage']['rows_scanned'] = 0
        self.access['source']['counts']['2'] = 0
        r = self.collect()
        self.assertEqual(r['registration']['status'], 'needs_manual_review')
        self.assertEqual(r['access_programs'][0]['status'], 'needs_manual_review')

    def test_invalid_decision_after_observation(self):
        self.access['records'][0]['board_meeting_dates'] = ['2000-01-03']
        self.assertEqual(self.collect()['access_programs'][0]['status'], 'needs_manual_review')


if __name__ == '__main__':
    unittest.main()

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date
import unittest
from openpyxl import Workbook
from radar.commercial.official_statistics import load, matching, digest, SCHEMA


class OfficialStatisticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / 'source.xlsx'
        self.row = dict(id='synthetic', disease='Synthetic disease', geography='Российская Федерация',
                        population='All ages', denominator_definition='Reported population', geography_level='national',
                        scope='exact_icd', codes=['X00'], aliases=['Synthetic disease'], metric='registered_total',
                        metric_label='Registered total', unit='persons', unit_label='persons', year=2000,
                        sheet='Sheet', cell='G1', anchors=dict(disease='A1', geography='B1', population='C1', year='D1', metric='E1', unit='F1'))
        self.make(125)

    def make(self, value):
        wb = Workbook()
        wb.active.append(['Synthetic disease', 'Российская Федерация', 'All ages', 2000, 'Registered total', 'persons', value])
        wb.save(self.path)
        wb.close()

    def result(self, *, row=None, **changes):
        entry = dict(provider='rosstat', url='https://rosstat.gov.ru/synthetic-fixture', title='Synthetic fixture',
                     path='source.xlsx', sha256=digest(self.path.read_bytes()), observed_on='2001-01-01',
                     rights=dict(local_processing_allowed=True, basis='synthetic fixture', reviewed_on='2001-01-01'),
                     observations=[row if row is not None else self.row])
        entry.update(changes)
        (self.root/'manifest.json').write_text(json.dumps(dict(schema=SCHEMA, files=[entry])), encoding='utf8')
        return load(self.root, today=date(2026,12,4))

    def test_reference_only(self):
        rows, meta = self.result()
        self.assertEqual(meta['status'], 'loaded_reference_only')
        r, = rows
        self.assertEqual(r['value'], 125)
        self.assertFalse(r['usable_in_financial_model'])
        self.assertEqual(r['locator']['cell'], 'G1')
        self.assertEqual(len(matching(rows, 'X00', str.casefold)), 1)
        self.assertEqual(matching(rows, 'X00.1', str.casefold), [])

    def test_group_is_not_exact(self):
        rows, _ = self.result(row=dict(self.row, scope='reported_group', codes=['X00','X01']))
        self.assertEqual(matching(rows, 'X00', str.casefold)[0]['match_scope'], 'related_group_not_exact')

    def test_missing_not_zero(self):
        self.make('-')
        rows, _ = self.result()
        self.assertIsNone(rows[0]['value'])
        self.assertEqual(rows[0]['status'], 'missing_in_source')
        self.make(0)
        self.assertEqual(self.result()[0][0]['value'], 0)

    def test_bad_label(self):
        self.assertEqual(self.result(row=dict(self.row, metric_label='First diagnosis'))[1]['status'], 'needs_manual_review')

    def test_hash_rights_host(self):
        for change in (dict(sha256='a'*64),dict(rights={}),dict(url='https://rosstat.gov.ru.evil.invalid/')):
            with self.subTest(change=change):
                self.assertEqual(self.result(**change)[0], [])

    def test_formula_and_fraction_count_rejected(self):
        for v in ('=1+1', 1.5, -1, '#N/A'):
            with self.subTest(value=v):
                self.make(v)
                self.assertEqual(self.result()[0], [])

    def test_bad_year_and_unit(self):
        for change in (dict(year=2027),dict(unit='percent'),dict(scope='exact_icd',codes=['X00','X01'])):
            with self.subTest(change=change):
                self.assertEqual(self.result(row=dict(self.row,**change))[0], [])

    def test_duplicate_and_atomic_reject(self):
        self.assertEqual(self.result(observations=[self.row,self.row])[0], [])
        self.assertEqual(self.result(observations=[self.row,dict(self.row,id='other',cell='G999999')])[0], [])

    def test_missing_manifest(self):
        self.assertEqual(load(self.root)[1]['status'], 'not_installed')


if __name__ == '__main__': unittest.main()

import hashlib
import unittest
from radar.ru_directive_scope import assess, matches_query, norm

DOC = dict(id='fixture', matched_codes=['X00','X01','X00.1'], locator={'code_version':'1_2'})
RECEIPT = dict(sha256='a'*64, title_identity={'status':'found'})


def make(text, section='3.1 Лечение', doc=DOC):
    locator = dict(code_version='1_2', document_sha256=RECEIPT['sha256'],
                   statement_sha256=hashlib.sha256(norm(text).encode()).hexdigest())
    return dict(doc_id=doc['id'], section=section, locator=locator,
                directive_scope=assess(text,section,doc,RECEIPT,locator))


class ScopeTest(unittest.TestCase):
    def test_explicit_patient_code(self):
        for text in ('Пациентам с X00 рекомендуется назначение статинов.',
                     'Пациентам с кодом МКБ-10 X00 рекомендуется назначение статинов.',
                     'Пациентам с синтетическим заболеванием (МКБ-10: X00) рекомендовано назначение статинов.',
                     'Рекомендуется пациентам с диагнозом X00 назначение статинов.'):
            with self.subTest(text=text):
                r=make(text)
                self.assertTrue(matches_query(r,DOC,{'code':'X00'},RECEIPT))
                self.assertFalse(matches_query(r,DOC,{'code':'X01'},RECEIPT))
                self.assertFalse(r['directive_scope']['clinical_applicability_verified'])

    def test_heading_only(self):
        r=make('Рекомендуется назначение статинов.','3.1 X00')
        self.assertEqual(r['directive_scope']['status'],'heading_code_candidate')
        self.assertFalse(matches_query(r,DOC,{'code':'X00'},RECEIPT))

    def test_conflicting_or_multiple_codes(self):
        for text, heading in [('Пациентам с X00 рекомендуется назначение статинов.','3.1 X01'),
                              ('Пациентам с X00 или X01 рекомендуется назначение статинов.','3.1'),
                              ('Пациентам с X00–X01 рекомендуется назначение статинов.','3.1'),
                              ('Пациентам с X00 рекомендуется назначение статинов при X01.','3.1')]:
            with self.subTest(text=text):
                r=make(text,heading)
                self.assertEqual(r['directive_scope']['status'],'ambiguous')
                self.assertFalse(matches_query(r,DOC,{'code':'X00'},RECEIPT))

    def test_differential_risk_exclusion_context(self):
        for text in ('Пациентам с подозрением на заболевание (МКБ-10: X00) рекомендуется назначение статинов.',
                     'Пациентам с X00 без симптомов рекомендуется назначение статинов.',
                     'Рекомендуется назначение статинов после лечения X00.',
                     'Рекомендуется при X00 назначение статинов.',
                     'Пациентам с риском заболевания (МКБ-10: X00) рекомендовано назначение статинов.'):
            with self.subTest(text=text): self.assertFalse(matches_query(make(text),DOC,{'code':'X00'},RECEIPT))

    def test_no_subtype_inheritance(self):
        r=make('Пациентам с X00.1 рекомендуется назначение статинов.')
        self.assertTrue(matches_query(r,DOC,{'code':'X00.1'},RECEIPT))
        self.assertFalse(matches_query(r,DOC,{'code':'X00'},RECEIPT))

    def test_code_not_in_catalog(self):
        r=make('Пациентам с Y00 рекомендуется назначение статинов.')
        self.assertEqual(r['directive_scope']['reason'],'code_not_in_document_catalog')
        self.assertFalse(matches_query(r,DOC,{'code':'Y00'},RECEIPT))

    def test_unchecked_document_or_changed_hash(self):
        r=make('Пациентам с X00 рекомендуется назначение статинов.')
        for extraction in ({},dict(RECEIPT,sha256='b'*64),dict(RECEIPT,title_identity={'status':'needs_manual_review'})):
            self.assertFalse(matches_query(r,DOC,{'code':'X00'},extraction))
        self.assertFalse(matches_query(dict(r,section='3.2'),DOC,{'code':'X00'},RECEIPT))
        self.assertFalse(matches_query(dict(r,locator=dict(r['locator'],statement_sha256='c'*64)),DOC,{'code':'X00'},RECEIPT))

    def test_no_name_only_match(self):
        r=make('Пациентам с синтетической болезнью рекомендуется назначение статинов.')
        self.assertEqual(r['directive_scope']['status'],'unresolved')
        self.assertFalse(matches_query(r,DOC,{'code':'X00'},RECEIPT))

    def test_multiple_verbs_and_non_latin_code(self):
        for text in ('Пациентам с X00 рекомендуется обследование. Рекомендуется назначение статинов.',
                     'Пациентам с Х00 рекомендуется назначение статинов.'):
            self.assertFalse(matches_query(make(text),DOC,{'code':'X00'},RECEIPT))


if __name__=='__main__': unittest.main()

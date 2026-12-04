import hashlib
import unittest
from radar.ru_directive_names import NameIndex
from radar.ru_class_directives import extract_rows
from radar.ru_directive_scope import assess, matches_query, norm

SOURCES = {k: dict(status='found', sha256=c*64) for k,c in [('en','a'),('ru','b')]}
EN = {'X00':'Synthetic one','X01':'Synthetic two','X00.1':'Synthetic subtype','X02':'Synthetic other'}
RU = {'X00':['Синтетическая болезнь органа'],'X01':['Синтетическая анемия'],'X00.1':['Синтетическая болезнь органа 1 степени'],'X02':['Синтетическая болезнь другого органа']}
DOC = dict(id='fixture',matched_codes=['X00','X01','X00.1'],locator={'code_version':'1_2'})


def make(text, section='3.1 Лечение', index=None, doc=DOC):
    index = index or NameIndex(EN,RU,SOURCES)
    receipt=dict(sha256='c'*64,title_identity={'status':'found'},directive_name_reference=index.receipt)
    loc=dict(code_version='1_2', document_sha256=receipt['sha256'], statement_sha256=hashlib.sha256(norm(text).encode()).hexdigest())
    row=dict(doc_id=doc['id'],section=section,locator=loc,directive_scope=assess(text,section,doc,receipt,loc,name_index=index))
    return row,receipt


class NameScopeTest(unittest.TestCase):
    def test_entire_instrumental_cohort(self):
        r,p=make('Пациентам с синтетической болезнью органа рекомендуется назначение статинов.')
        self.assertEqual(r['directive_scope']['status'],'explicit_cohort_reference_name')
        self.assertTrue(matches_query(r,DOC,{'code':'X00'},p))
        self.assertFalse(matches_query(r,DOC,{'code':'X00.1'},p))
        self.assertFalse(r['directive_scope']['clinical_applicability_verified'])

    def test_quoted_reference_label(self):
        r,p=make('Пациентам с диагнозом «Синтетическая анемия» рекомендовано назначение диуретиков.')
        self.assertTrue(matches_query(r,DOC,{'code':'X01'},p))

    def test_after_verb(self):
        r,p=make('Рекомендуется пациентам с синтетической анемией назначение диуретиков.')
        self.assertTrue(matches_query(r,DOC,{'code':'X01'},p))

    def test_collision_outside_document(self):
        idx=NameIndex(EN,dict(RU,X02=['Синтетическая анемия']),SOURCES)
        r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.',index=idx)
        self.assertEqual(r['directive_scope']['reason'],'reference_name_has_multiple_codes')
        self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))

    def test_missing_or_invalid_reference(self):
        for sources in ({},dict(SOURCES,ru={'status':'found','sha256':'bad'})):
            idx=NameIndex(EN,RU,sources)
            r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.',index=idx)
            self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))

    def test_qualifiers_never_truncated(self):
        for phrase in ('синтетической анемией тяжелой степени','синтетической анемией и другой болезнью','риском синтетической анемии','СА','синтетической анемией без симптомов'):
            with self.subTest(phrase=phrase):
                r,p=make('Пациентам с '+phrase+' рекомендуется назначение диуретиков.')
                self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))

    def test_conflicting_heading(self):
        r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.','3.1 X00')
        self.assertEqual(r['directive_scope']['status'],'ambiguous')
        self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))

    def test_missing_who_code_and_catalog_scope(self):
        idx=NameIndex({'X00':EN['X00']},RU,SOURCES)
        r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.',index=idx)
        self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))
        r,p=make('Пациентам с диагнозом «Синтетическая болезнь другого органа» рекомендуется назначение статинов.')
        self.assertEqual(r['directive_scope']['reason'],'name_code_not_in_document_catalog')

    def test_labelled_code_conflicts_with_dictionary(self):
        r,p=make('Пациентам с синтетической анемией (МКБ-10: X00) рекомендуется назначение статинов.')
        self.assertEqual(r['directive_scope']['reason'],'reference_name_conflicts_with_code_or_heading')
        self.assertFalse(matches_query(r,DOC,{'code':'X00'},p))

    def test_heading_name_only_and_conflict(self):
        section='3.1 Синтетическая анемия'
        r,p=make('Рекомендуется назначение диуретиков.',section)
        self.assertEqual(r['directive_scope']['status'],'heading_name_candidate')
        self.assertFalse(matches_query(r,DOC,{'code':'X01'},p))
        r,p=make('Пациентам с синтетической болезнью органа рекомендуется назначение статинов.',section)
        self.assertEqual(r['directive_scope']['reason'],'reference_name_conflicts_with_code_or_heading')
        self.assertFalse(matches_query(r,DOC,{'code':'X00'},p))

    def test_receipt_changed(self):
        r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.')
        self.assertFalse(matches_query(r,DOC,{'code':'X01'},dict(p,directive_name_reference=dict(p['directive_name_reference'],nsi_sha256='d'*64))))

    def test_real_class_extractor_with_name_index(self):
        index=NameIndex(EN,RU,SOURCES)
        doc=dict(DOC,edition='2',url='https://example.invalid/fixture.pdf',match_basis='exact_code')
        receipt=dict(sha256='c'*64,title_identity={'status':'found'},directive_name_reference=index.receipt,grls={'status':'not_installed'})
        lines=[('3.1 Лечение','Пациентам с синтетической анемией рекомендуется назначение диуретиков.'),('3.1 Лечение','УУР A (УДД 2)')]
        row,=extract_rows([(9,lines)],doc,receipt,lambda *_:dict(age=None,severity=None,stage=None,population=[]),name_index=index)
        self.assertTrue(matches_query(row,doc,{'code':'X01'},receipt))
        self.assertFalse(matches_query(row,doc,{'code':'X00'},receipt))
        self.assertFalse(row['consumer_drug_projection_allowed'])

    def test_no_literal_diagnosis_exported(self):
        r,p=make('Пациентам с синтетической анемией рекомендуется назначение диуретиков.')
        self.assertNotIn('синтетической анемией',str(r['directive_scope']))
        self.assertEqual(len(r['directive_scope']['name_evidence']['name_sha256']),64)

if __name__=='__main__': unittest.main()

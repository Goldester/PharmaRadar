import hashlib
import unittest
from radar.ru_class_directives import directive, extract_rows

DOC = dict(id='synthetic', title='Synthetic', edition='2', url='https://example.invalid/fixture.pdf',
           locator={'code_version':'1_2'}, match_basis='exact_code')
RECEIPT = {'sha256':'a'*64, 'grls':{'status':'not_installed'}}
GRADE = 'УУР A (УДД 2)'


def blocks(*lines):
    return [(9, [('3.1 Синтетический раздел', line) for line in lines])]


def run(*lines):
    return extract_rows(blocks(*lines), DOC, RECEIPT, lambda *_: dict(age=None, severity=None, stage=None,population=[]))


class ClassesTest(unittest.TestCase):
    def test_empty_grls_class_action_and_receipt(self):
        text='Пациентам синтетической группы рекомендуется назначение ингибиторов НГЛТ-2.'
        row,=run(text,GRADE)
        self.assertEqual(row['class_id'],'ru_lexical:sglt2_inhibitors')
        self.assertEqual(row['kind'],'class')
        self.assertEqual(row['strength'],dict(system='RU_UUR_UDD',uur='A',udd=2))
        self.assertEqual(row['locator']['statement_sha256'],hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(row['locator']['pdf_page'],9)
        self.assertIsNone(row['timing']['exact_date'])
        self.assertEqual(row['grls_name_reference']['status'],'not_installed')
        self.assertEqual(row['inns'],[])
        self.assertFalse(row['consumer_drug_projection_allowed'])
        self.assertFalse(row['redistribution_allowed'])
        self.assertIsNone(row['fragment'])

    def test_classes_not_disease_specific(self):
        for s,key in [('Рекомендуется назначение статинов.','statins'),
                      ('Рекомендуется применение ингибиторов протонной помпы.','proton_pump_inhibitors'),
                      ('Рекомендуется иНГЛТ-2.','sglt2_inhibitors'),
                      ('Рекомендуются ингибиторы натрий-глюкозного котранспортера 2-го типа.','sglt2_inhibitors'),
                      ('Рекомендуются ингибиторы натрийзависимого глюкозного котранспортера 2.','sglt2_inhibitors')]:
            with self.subTest(s=s):
                self.assertEqual(directive(s)['target']['class_id'],'ru_lexical:'+key)

    def test_class_subject_and_therapeutic_group(self):
        r,=run('Противоэпилептические препараты рекомендуются взрослым.',GRADE)
        self.assertEqual(r['class_kind'],'therapeutic_group')
        self.assertEqual(r['polarity'],'positive')

    def test_background_not_second_recommendation(self):
        r,=run('Рекомендуется применение ингибиторов НГЛТ-2 на фоне иАПФ.',GRADE)
        self.assertEqual(r['polarity'],'positive')
        self.assertEqual(r['class_mentions'][1]['relation'],'explicit_background_or_comparison_context')
        self.assertFalse(r['complete_regimen_verified'])

    def test_background_or_diagnosis_only_is_not_class_action(self):
        for s in ('Рекомендуется обследование пациентов на фоне статинов.',
                  'Рекомендуется назначить синтетическое средство вместо статинов.',
                  'Рекомендуется при неэффективности статинов назначить другое средство.',
                  'Рекомендуется мониторинг при применении статинов.'):
            with self.subTest(s=s): self.assertEqual(run(s,GRADE),[])

    def test_alternative_negative_and_combination_are_candidates(self):
        for s in ('Рекомендуется назначение статинов или диуретиков.',
                  'Не рекомендуется назначение статинов.',
                  'Не рекомендовано назначение статинов.',
                  'Рекомендуется назначение статинов и синтетического средства.',
                  'Рекомендуется назначение статинов + синтетического средства.'):
            with self.subTest(s=s):
                r,=run(s,GRADE)
                self.assertEqual(r['evidence_status'],'class_context_candidate')
                self.assertIsNone(r['polarity'])
                self.assertIsNone(r['cohort']['age'])

    def test_no_grade_no_row_and_no_comment_reuse(self):
        self.assertEqual(run('Рекомендуется назначение статинов.'),[])
        self.assertEqual(run('Рекомендуется назначение статинов.','Комментарий: синтетический текст',GRADE),[])
        self.assertEqual(run('Комментарий: рекомендуется назначение статинов.',GRADE),[])

    def test_grade_does_not_leak_across_directives(self):
        rows=run('Рекомендуется назначение статинов.',GRADE,'Рекомендуется обследование.',GRADE)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['class_id'],'ru_lexical:statins')

    def test_longest_specific_class(self):
        r,=run('Рекомендуется применение нестероидных антагонистов минералокортикоидных рецепторов.',GRADE)
        self.assertEqual(r['class_id'],'ru_lexical:nonsteroidal_mra')
        self.assertEqual(len(r['class_mentions']),1)

    def test_two_directives_no_borrowed_target(self):
        self.assertEqual(run('Рекомендуется обследование. Рекомендуется назначение статинов.',GRADE),[])

    def test_case_and_cyrillic_grade(self):
        r,=run('Рекомендуется назначение БЕТА-БЛОКАТОРОВ.','УУР В (УДД 3)')
        self.assertEqual(r['strength']['uur'],'B')
        self.assertEqual(r['strength']['udd'],3)

    def test_panel_voice_with_preceding_background_and_postverb_cohort(self):
        r,=run('В дополнение к терапии иАПФ или БРА мы рекомендуем у пациентов с синтетическим заболеванием недиабетической этиологии с СКФ ≥20 мл/мин/1,73 м² применение иНГЛТ-2.', GRADE)
        self.assertEqual(r['class_id'],'ru_lexical:sglt2_inhibitors')
        self.assertEqual(r['polarity'],'positive')
        self.assertEqual(len(r['class_mentions']),3)
        self.assertTrue(all(x['relation']=='explicit_background_or_comparison_context' for x in r['class_mentions'][1:]))
        self.assertEqual(r['cohort']['egfr_mentions_in_block'],[dict(operator='≥',value='20',unit='mL/min/1.73m2')])
        self.assertEqual(r['cohort']['etiology_mentions_in_block'],['недиабетической этиологии'])

    def test_passive_verb_and_panel_subject(self):
        for s in ('Рекомендовано назначение статинов.','Мы рекомендуем применение статинов.', 'У пациентов синтетической группы рекомендованы статины.'):
            with self.subTest(s=s):
                r,=run(s,GRADE)
                self.assertEqual(r['class_id'],'ru_lexical:statins')

    def test_postverb_background_or_diagnostic_action_not_promoted(self):
        for s in ('Рекомендуется у пациентов на фоне статинов применение синтетического средства.',
                  'Рекомендовано пациентам исследование крови перед назначением статинов.'):
            with self.subTest(s=s): self.assertEqual(run(s,GRADE),[])

    def test_no_grade_from_different_section(self):
        b=[(9,[('3.1','Рекомендуется назначение статинов.'),('3.2',GRADE)])]
        self.assertEqual(extract_rows(b,DOC,RECEIPT,lambda *_:{}),[])


if __name__=='__main__': unittest.main()

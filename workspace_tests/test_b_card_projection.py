import json
import unittest
from io import BytesIO
from openpyxl import load_workbook
from pharmaradar.card_projection import project, workbook, STAGES, DOSSIER, SCHEMA, COLS


def fixture(name, indication, nct, values):
    source={'url':'https://example.invalid/synthetic','source_date':'2026-01-01'}
    def stage(v,k): return {'id':k,'value':v,'unit':'synthetic_unit','status':'synthetic','source':source}
    def chain(vals): return {'stages':[stage(v,k) for k,v in zip(STAGES,vals)]}
    f={'schema':SCHEMA,'usable_in_financial_model':False,'scope':{'indication':indication,'anchor_nct':nct},'actual':chain([None]*6),
       'scenario_groups':[{'basis':'target_ceiling_stress_test','scenarios':[dict(chain(v),scenario_id=s) for s,v in zip(('pessimistic','base','optimistic'),([None]*6,values,[None]*6))]}]}
    return {'schema':DOSSIER,'status':'preliminary_not_approved','molecule':name,'indication_dossiers':[{'indication':indication,'anchor_nct':nct,'preliminary_potential':{'indication_funnel':f}}],
            'access':{'status':'not_found_in_checked_edition','source':source,'records':[]},'desktop_ru_evidence':{'registration':{'status':'source_unavailable','source':source}}}


class CardProjectionTests(unittest.TestCase):
    def test_missing_target_and_rejected_source_survive_excel(self):
        dossier = fixture('Synthetic molecule', 'Synthetic condition', 'NCT00000001', [None]*6)
        funnel = dossier['indication_dossiers'][0]['preliminary_potential']['indication_funnel']
        funnel['cohort_estimate'] = {
            'first_missing': 'Confirm target definition', 'scope': {'period': '2026'},
            'candidate_assessment': [{'decision': 'rejected', 'reason': 'Regional sample',
                                      'source': 'https://example.invalid/synthetic'}]}
        projection = project(dossier)
        rows = [r for r in projection['cards'][0]['rows'] if r['group'] == 'Экспертный разбор когорты']
        self.assertEqual(rows[0]['value'], 'Confirm target definition')
        self.assertIsNone(rows[1]['value'])
        draft = json.loads(rows[2]['value'])
        self.assertEqual(draft['schema'], 'pharmaradar.commercial.target_definition_review.v1')
        self.assertEqual(draft['territory'], 'RU')
        self.assertTrue(all(value is None for value in draft['criteria'].values()))
        self.assertFalse(any(draft['checks'].values()))
        self.assertEqual(rows[3]['value'], 'Regional sample')
        self.assertEqual(rows[3]['links'], 'https://example.invalid/synthetic')
        sheet = load_workbook(BytesIO(workbook(projection))).active
        exported = [dict(zip(COLS, cells)) for cells in sheet.values]
        self.assertEqual([(r['path'], r['value'], r['status']) for r in rows],
                         [(r['path'], r['value'], r['status']) for r in exported
                          if r['group'] == 'Экспертный разбор когорты'])

    def test_global_literature_timeout_is_visible_in_preliminary_card_and_xlsx(self):
        dossier = fixture('Synthetic molecule', 'Synthetic condition', 'NCT00000001', [None]*6)
        dossier['global_literature'] = {
            'status': 'partial', 'source': {'url': 'https://www.ebi.ac.uk/europepmc/webservices/rest/search'},
            'error': 'www.ebi.ac.uk · истекло время ожидания ответа', 'source_outcome': 'timeout',
        }
        projection = project(dossier)
        row = next(r for r in projection['cards'][0]['rows'] if r['path'] == '/global_literature')
        self.assertEqual(row['status'], 'partial')
        self.assertIn('истекло время ожидания ответа', row['reason'])
        self.assertIn('timeout', row['reason'])
        self.assertIn('https://www.ebi.ac.uk/europepmc', row['links'])
        sheet = load_workbook(BytesIO(workbook(projection))).active
        exported = [dict(zip(COLS, values)) for values in sheet.values]
        visible = next(r for r in exported if r['path'] == '/global_literature')
        self.assertEqual(visible['reason'], row['reason'])

    def test_review_draft_retains_receipt_and_leaves_expert_decisions_open(self):
        dossier = fixture('Synthetic molecule', 'Synthetic condition', 'NCT00000001', [None]*6)
        observation = dict(id='candidate-1', metric='clinical_eligibility', unit_family='percent',
                           search_scope='RU_SEARCH', status='candidate', usable_in_financial_model=False,
                           raw_value='40%', source={'sha256': 'a'*64}, flags=[])
        dossier['indication_dossiers'][0]['market_research'] = {
            'usable_in_financial_model': False,
            'publications': [{'numeric_candidates': [observation, dict(observation, flags=['range'])]}]}
        projection = project(dossier)
        sheet = load_workbook(BytesIO(workbook(projection))).active
        exported = [dict(zip(COLS, values)) for values in sheet.values]
        drafts = [json.loads(r['value']) for r in exported if r['field'] == 'Черновик решения по наблюдению']
        self.assertEqual(len(drafts), 1)
        draft = drafts[0]
        self.assertEqual((draft['candidate_id'], draft['source_sha256']), ('candidate-1', 'a'*64))
        self.assertFalse(draft['cohort_match'])
        self.assertIsNone(draft['period'])
        self.assertTrue(all(value is None for value in draft['criteria'].values()))

    def test_two_mnns_card_xlsx_parity(self):
        for name,ind,nct,values in [('ралинепаг','PAH','NCT00000001',[120,120,36,None,468,163800000]),('дупилумаб','Atopic Dermatitis','NCT00000002',[1000,500,100,2600,1300,123000])]:
            with self.subTest(name=name):
                p=project(fixture(name,ind,nct,values)); rows=p['cards'][0]['rows']; base=[r for r in rows if r['group'].endswith(' · base')]
                self.assertEqual([r['value'] for r in base],values)
                self.assertTrue(all('2026-01-01' in r['dates'] and 'example.invalid' in r['links'] for r in base))
                self.assertEqual([r['value'] for r in rows[:6]],[None]*6)
                self.assertIn('source_unavailable',[r['status'] for r in rows]); self.assertIn('not_found_in_checked_edition',[r['status'] for r in rows])
                w=load_workbook(BytesIO(workbook(p))); actual=list(w.active.values)
                self.assertEqual(actual[0],COLS)
                self.assertEqual(actual[1:],[tuple(r[k] if r[k]!='' else None for k in COLS) for r in rows]); self.assertFalse(any(c.data_type=='f' for row in w.active for c in row)); w.close()
    def test_missing_scope_and_ambiguity(self):
        d=fixture('a','x','NCT00000001',[1]*6); d['indication_dossiers'][0]['anchor_nct']='NCT00000002'
        self.assertTrue(all(r['value'] is None for r in project(d)['cards'][0]['rows'][:24]))
        d['schema']='pharmaradar.commercial.identity_choice.v1'
        with self.assertRaises(ValueError): project(d)
    def test_comparator_cannot_fill_target_packs_revenue(self):
        d=fixture('a','x','NCT00000001',[1]*6); d['indication_dossiers'][0]['preliminary_potential']['indication_funnel']['scenario_groups'][0]['basis']='comparator_annual_cost_positioning_only'
        rows=[r for r in project(d)['cards'][0]['rows'] if r['group'].endswith(' · base')]
        self.assertEqual([r['value'] for r in rows][-2:],[None,None])
    def test_formula_injection(self):
        d=fixture('a','=1+1','NCT00000001',[1]*6); w=load_workbook(BytesIO(workbook(project(d))))
        self.assertEqual(w.active['A2'].data_type,'s'); self.assertEqual(w.active['A2'].value,'=1+1'); w.close()

    def test_range_programme_and_decision_scope(self):
        d=fixture('a','x','NCT00000001',[1]*6)
        p=d['indication_dossiers'][0]['preliminary_potential']
        f=p['indication_funnel']; actual=f['actual']
        actual['stages'][0].update(low=100,high=200,status='estimate_range')
        actual['first_blocked_stage']='access'
        import copy
        actual['range_calculations']={bound:copy.deepcopy(actual) for bound in ('low','high')}
        for bound,value in (('low',100),('high',200)):
            actual['range_calculations'][bound]['stages'][0]['value']=value
        f['published_cohort_funnels']=[{'scope':{'population':'historical programme'},'funnel':copy.deepcopy(actual)}]
        group=f['scenario_groups'][0];group['basis']='comparator_annual_cost_positioning_only'
        group['scenarios'][1]['conditional_price_positioning_rub']={'low':20,'high':40,'status':'scenario_only','unit':'RUB_per_100_patient_years'}
        p['next_action']={'action':'check_license_terms','basis':'synthetic','changes_if':['clinical benefit','net price']}
        rows=project(d,ranking_context={'rank':5,'score_date':'2026-01-01'})['cards'][0]['rows']
        self.assertEqual([r['value'] for r in rows if r['group']=='Фактическая / предварительная воронка · диапазон'],[100,200])
        self.assertIsNone(rows[0]['value'])
        self.assertEqual([r['value'] for r in rows if r['group'].endswith(' · только позиционирование')],[20,40])
        self.assertEqual([r['value'] for r in rows if r['field']=='Что изменит решение'],['clinical benefit','net price'])
        self.assertEqual([r['value'] for r in rows if r['field']=='Первый незакрытый этап'],['Доступ'])
        self.assertEqual([r['value'] for r in rows if r['group']=='Происхождение рейтинга'],[5,'2026-01-01'])
        self.assertTrue(any(r['group'].startswith('Историческая программная когорта') for r in rows))

    def test_checked_snapshot_distinguishes_empty_and_unavailable(self):
        d=fixture('a','x','NCT00000001',[1]*6)
        d.pop('desktop_ru_evidence')
        for products,status in (([],'not_found_in_checked_snapshot'),([{'registration':'synthetic'}],'found_in_checked_snapshot')):
            d['russian_market_evidence']=[{'role':'target','result':{'grls':{'status':'snapshot_parsed','as_of':'2026-01-01','source_url':'https://example.invalid/synthetic','products':products}}}]
            rows=project(d)['cards'][0]['rows']
            r=next(r for r in rows if r['group']=='ГРЛС')
            self.assertEqual(r['status'],status);self.assertIn('2026-01-01',r['dates']);self.assertIn('https://example.invalid',r['links'])

    def test_large_xlsx_cells_preserve_all_text(self):
        d=fixture('a','x','NCT00000001',[1]*6)
        p=project(d)
        long='=1+1'+'🧪'*20000+'tail'
        p['cards'][0]['rows'][0]['context']=long
        w=load_workbook(BytesIO(workbook(p)))
        self.assertIn('Длинные поля',w.sheetnames)
        self.assertEqual(''.join(r[3] for r in list(w['Длинные поля'].values)[1:] if r[0]==2 and r[1]=='context'),long)
        self.assertFalse(any(c.data_type=='f' for sheet in w for row in sheet for c in row))
        w.close()

    def test_molecule_and_fixture_marker_survive_export(self):
        d=fixture('ралинепаг','x','NCT00000001',[1]*6)
        d['identity_resolution']={'query':'ралинепаг','status':'unique_source_candidate'}
        d['test_fixture']=True
        p=project(d)
        self.assertEqual(p['molecule'],'ралинепаг');self.assertTrue(p['test_fixture'])
        rows=p['cards'][0]['rows']
        self.assertEqual(next(r['value'] for r in rows if r['field']=='Молекула'),'ралинепаг')
        self.assertEqual(next(r['value'] for r in rows if r['field']=='Исходный запрос'),'ралинепаг')
        marker=next(r for r in rows if r['status']=='test_fixture')
        self.assertIn('НЕ ДАННЫЕ РЫНКА',marker['value'])
        w=load_workbook(BytesIO(workbook(p)))
        self.assertIn(marker['value'],[v[4] for v in list(w.active.values)[1:]])
        w.close()

    def test_new_source_contract_precedence_and_snapshot_semantics(self):
        d=fixture('synthetic','x','NCT00000001',[1]*6)
        src={'url':'https://example.invalid/source','observed_on':'2026-01-02'}
        d['ru_source_bundle']={'schema':'pharmaradar.ru_source_bundle.v1','finance_ready':False,
            'registration':{'schema':'pharmaradar.ru_registration_evidence.v1','status':'found','source':src,
                'records':[{'registration_number':'synthetic','registration_status':'listed_pending_confirmation','status_as_of':'2026-01-02','source_url':src['url']}]},
            'access_programs':[{'schema':'pharmaradar.ru_access_evidence.v1','status':'found','source':src,
                'records':[{'status':'listed_in_checked_snapshot','funded_share':None,'status_as_of':'2026-01-02'}]},
                {'schema':'pharmaradar.ru_access_evidence.v1','status':'source_unavailable','source':src,'records':[]}]}
        rows=project(d)['cards'][0]['rows']
        reg=[r for r in rows if r['group']=='ГРЛС']
        self.assertEqual(reg[0]['status'],'found')
        self.assertEqual(reg[0]['path'],'/ru_source_bundle/registration')
        self.assertIn('2026-01-02',reg[1]['dates'])
        access=[r for r in rows if r['group']=='Программы доступа']
        self.assertEqual([r['status'] for r in access],['found','listed_in_checked_snapshot','source_unavailable'])
        self.assertEqual(access[2]['path'],'/ru_source_bundle/access_programs/1')
        self.assertTrue(all(r['value'] is None for r in rows[:6]))

    def test_optional_scoped_funnel_and_reference_only_rows(self):
        d=fixture('synthetic','x','NCT00000001',[1]*6)
        row=d['indication_dossiers'][0];f=row['preliminary_potential']['indication_funnel']
        scope={'indication':'x','population_id':'synthetic','metric':'eligible_courses','period':'2026'}
        source={'url':'https://example.invalid/fixture','source_date':'2026-01-01'}
        f['cohort_estimate']={'scope':scope,'official_statistics':[{'value':1000,'unit':'persons','metric':'registered_total','year':2023,'source':source,'usable_in_financial_model':False}],
                              'reference_observations':[{'value':0.1,'unit':'fraction','metric':'prevalence','observation_years':[2015,2018],'source':source,'usable_in_financial_model':False}]}
        f['scoped_market_funnel']={'schema':'pharmaradar.commercial.scoped_market_funnel.v1','scope':scope,
            'usable_in_financial_model':False,'status':'partial','basis':'single_course','first_blocked_stage':'manufacturer_revenue',
            'stages':[{'id':k,'value':v,'unit':u,'status':'derived_estimate' if v is not None else 'unknown','source':source}
                for k,v,u in zip(STAGES,[100,50,10,500,50,None],['courses_per_year','courses_per_year','completed_courses_per_year','mg_per_year','pack_equivalents_per_year','RUB_per_year'])]}
        f['regimen_exposure']={'usable_in_financial_model':False,'status':'conditional_exposure','observations':[
            {'usable_in_financial_model':False,'exposure':{'administered_quantity':'50','dosage_unit':'mg','pack_equivalents':'5','whole_packs_for_one_exposure':5},
             'source_record':source,'price_references':[{'price_basis':'registered_ceiling_ex_vat','price_per_pack':'100','source':source,'manufacturer_net_price':None}]}]}
        f['foreign_price_references']={'usable_in_financial_model':False,'status':'reference_only','observations':[
            {'usable_in_financial_model':False,'rub_per_comparable_exposure':{'value':10000,'unit':'RUB_per_exposure','status':'reference_only','source':source}}]}
        row['cohort_discovery']={'status':'ok','candidates':[{'raw_value':333,'unit_hint':'persons','source':source,'usable_in_financial_model':False}]}
        p=project(d);rows=p['cards'][0]['rows']
        self.assertTrue(all(r['value'] is None for r in rows[:6]))
        scoped=[r for r in rows if r['group']=='Уточнённая воронка · фиксированная экспозиция']
        self.assertEqual([r['value'] for r in scoped[1:7]],[100,50,10,500,50,None])
        self.assertEqual(scoped[5]['unit'],'pack_equivalents_per_year')
        self.assertEqual(scoped[3]['field'],'Назначения / эквиваленты экспозиции')
        self.assertEqual(scoped[3]['unit'],'completed_courses_per_year')
        self.assertIn('2026-01-01',scoped[5]['dates'])
        for title in ['Официальная статистика — справочный контекст','Публикации — справочная эпидемиология','Зарубежные цены — только сравнение','Режим и упаковка — условная экспозиция','Поиск публикаций']:
            self.assertTrue(any(r['group']==title for r in rows),title)
        official=next(r for r in rows if r['group']=='Официальная статистика — справочный контекст')
        self.assertEqual((official['value'],official['unit'],official['status']),(1000,'persons','reference_only'))
        self.assertIn('year: 2023',official['dates'])
        ref=next(r for r in rows if r['group']=='Публикации — справочная эпидемиология')
        self.assertEqual(ref['value'],0.1);self.assertIn('observation_years: 2015',ref['dates'])
        self.assertFalse(p['usable_in_financial_model'])
        w=load_workbook(BytesIO(workbook(p)))
        self.assertEqual(list(w.active.values)[1:],[tuple(r[k] if r[k]!='' else None for k in COLS) for r in rows]); w.close()
        f['scoped_market_funnel']['scope']={'indication':'other'}
        rows=project(d)['cards'][0]['rows']
        scoped=[r for r in rows if r['group']=='Уточнённая воронка · фиксированная экспозиция']
        self.assertEqual([r['value'] for r in scoped],['scope_not_verified'])
        # Equal nested scopes alone do not prove this is the same indication.
        f['cohort_estimate']['scope']=f['scoped_market_funnel']['scope']
        scoped=[r for r in project(d)['cards'][0]['rows'] if r['group']=='Уточнённая воронка · фиксированная экспозиция']
        self.assertEqual([r['value'] for r in scoped],['scope_not_verified'])
        scope={'indication':'x','anchor_nct':'NCT00000002'}
        f['cohort_estimate']['scope']=f['scoped_market_funnel']['scope']=scope
        scoped=[r for r in project(d)['cards'][0]['rows'] if r['group']=='Уточнённая воронка · фиксированная экспозиция']
        self.assertEqual([r['value'] for r in scoped],['scope_not_verified'])


    def test_label_only_dossier_projects_without_fabricated_nct(self):
        d = fixture('synthetic molecule', 'unused', 'NCT00000001', [None]*6)
        d['indication_dossiers'] = []
        d['label_indication_dossiers'] = {'dossiers': [{
            'indication': 'synthetic label topic', 'anchor_nct': None,
            'evidence_basis': 'label_topic_only',
            'first_blocked_stage': 'indication_and_cohort_review',
        }]}
        p = project(d)
        self.assertEqual(len(p['cards']), 1)
        self.assertEqual(p['cards'][0]['indication'], 'synthetic label topic')
        self.assertIsNone(p['cards'][0]['nct'])
        self.assertTrue(any(r['field'] == 'Первый незакрытый этап' and
                            r['value'] == 'indication_and_cohort_review'
                            for r in p['cards'][0]['rows']))
        sheet = load_workbook(BytesIO(workbook(p))).active
        self.assertTrue(any(row[0] == 'synthetic label topic' and row[1] is None
                            for row in list(sheet.values)[1:]))
        sheet.parent.close()


if __name__=='__main__': unittest.main()

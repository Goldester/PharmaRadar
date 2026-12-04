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

if __name__=='__main__': unittest.main()

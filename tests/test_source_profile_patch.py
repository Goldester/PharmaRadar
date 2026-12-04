import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

from radar.source_profile import load_therapy_index, rebuild_access, write_new_json
from radar.asia_catalog_probe import discover_asia, allowed
from radar.ru_source_contract import collect


class SourceProfileTest(unittest.TestCase):
    def test_missing_map(self):
        with TemporaryDirectory() as d, patch.dict(os.environ, {'PHARMARADAR_THERAPY_INDEX':str(Path(d)/'missing.json')}):
            data, r = load_therapy_index('ignored')
            self.assertEqual(r['status'],'missing')
            self.assertEqual(data['rows'],[])
    def test_invalid_map(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'bad.json'; p.write_text('{}')
            with patch.dict(os.environ,{'PHARMARADAR_THERAPY_INDEX':str(p)}):
                self.assertEqual(load_therapy_index('ignored')[1]['status'],'invalid_or_unreadable')
    def test_explicit_snapshot(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'local.json'; data=dict(diseases=[],ambiguities={},documents=[],rows=[])
            write_new_json(p,data)
            with patch.dict(os.environ,{'PHARMARADAR_THERAPY_INDEX':str(p)}):
                result,receipt=load_therapy_index('ignored')
                self.assertEqual(result,data); self.assertEqual(receipt['status'],'loaded'); self.assertEqual(len(receipt['sha256']),64)
            with self.assertRaises(FileExistsError): write_new_json(p,data)
    def test_rebuild_without_enrichment(self):
        rows=[dict(list=g,row=1,name='SYNTHETIC',decision_dates=['2000-01-01']) for g in (1,2)]
        data=rebuild_access(b'SYNTHETIC','2000-01-02',{'1':1,'2':1},parser=lambda raw,m:rows,source_url='https://example.invalid/')
        self.assertIsNone(data['general_age_rule']); self.assertEqual(data['counts'],{'1':1,'2':1})
        self.assertIn('unverified',data['provenance']); self.assertEqual(len(data['raw_sha256']),64)
    def test_rebuild_rejects_truncation(self):
        with self.assertRaises(ValueError):
            rebuild_access(b'', '2000-01-02',{'1':1,'2':1},parser=lambda raw,m:[],source_url='https://example.invalid/')
    def test_rebuild_rejects_zero_bounds(self):
        with self.assertRaises(ValueError):
            rebuild_access(b'', '2000-01-02',{'1':0,'2':0},parser=lambda raw,m:[],source_url='https://example.invalid/')
    def test_rebuild_rejects_future_decision(self):
        rows=[dict(list=g,row=1,name='SYNTHETIC',decision_dates=['2000-01-03']) for g in (1,2)]
        with self.assertRaises(ValueError):
            rebuild_access(b'', '2000-01-02',{'1':1,'2':1},parser=lambda raw,m:rows,source_url='https://example.invalid/')
    def test_catalogue_jp_metadata_not_recommendation(self):
        def loader(url,hosts):
            if 'wp-json' in url:
                return json.dumps([dict(title='SYNTHETIC ガイドライン',url='https://minds.jcqhc.or.jp/summary/synthetic/')]).encode(),'application/json',url
            return b'<html></html>','text/html',url
        d=discover_asia({'family_name_en':'SYNTHETIC','family_name_ja':'SYNTHETIC'},'JP',loader=loader,catalogue_permissions=('minds.jcqhc.or.jp',))
        self.assertEqual(len(d['documents']),1); self.assertEqual(d['guideline_evidence'],[]); self.assertIsNone(d['documents'][0]['edition']); self.assertEqual(len(d['source_receipts']),2)
    def test_catalogue_cn_no_network_is_not_negative(self):
        def loader(url,hosts): raise OSError('fixture')
        d=discover_asia({'family_name_en':'SYNTHETIC'},'CN',loader=loader)
        self.assertEqual(d['status'],'source_unavailable'); self.assertEqual(len(d['source_receipts']),3)
    def test_catalogue_cn_unknown_payload_not_no_matches(self):
        d=discover_asia({'family_name_en':'SYNTHETIC','family_name_zh':'SYNTHETIC'},'CN',loader=lambda u,h:(b'{}','application/json',u),catalogue_permissions=('cs.medjournals.cn',))
        self.assertEqual(d['status'],'needs_manual_review'); self.assertTrue(all(r['status']=='needs_manual_review' for r in d['source_receipts']))
    def test_catalogue_cn_html_and_offhost(self):
        body=b'<a href="/synthetic">SYNTHETIC guideline</a><a href="https://example.invalid/x">SYNTHETIC guideline</a>'
        d=discover_asia({'family_name_en':'SYNTHETIC','family_name_zh':'SYNTHETIC'},'CN',loader=lambda u,h:(body,'text/html',u),catalogue_permissions=('cs.medjournals.cn',))
        self.assertEqual(len(d['documents']),2); self.assertTrue(all('example.invalid' not in x['url'] for x in d['documents']))
        self.assertFalse(allowed('https://www.nhc.gov.cn.evil.invalid/',{'www.nhc.gov.cn'}))
    def test_contract_independent_failures(self):
        import radar
        def fail(*a,**k): raise FileNotFoundError('fixture')
        g=SimpleNamespace(search=fail,SCHEMA='reg',PORTAL='https://example.invalid/reg')
        a=SimpleNamespace(search=lambda *a,**k:dict(status='found',records=[dict(synthetic=True)],source=dict(observed_on='2000-01-02')),SCHEMA='access',URL='https://example.invalid/access',INDEX='missing')
        with patch.object(radar,'ru_registration',g,create=True),patch.object(radar,'ru_access',a,create=True):
            r=collect('SYNTHETIC')
        self.assertEqual(r['registration']['status'],'source_unavailable'); self.assertEqual(r['access_programs'][0]['status'],'found'); self.assertIsNone(r['funded_patients']); self.assertFalse(r['finance_ready'])
        self.assertEqual(r['registration']['source']['url'],g.PORTAL); self.assertIsNone(r['registration']['source']['snapshot_date'])

if __name__=='__main__': unittest.main()

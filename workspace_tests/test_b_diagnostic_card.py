"""Incomplete arbitrary-molecule outcomes remain useful without fabricated clinical scope."""
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
from openpyxl import load_workbook
from pharmaradar.card_projection import project, workbook, COLS, DOSSIER
from pharmaradar.api import create_app
from workspace_tests.b_http_client import TestClient
from workspace_tests import test_b_card_api
from workspace_tests.test_b_card_projection import fixture

def incomplete(name, ambiguous=False):
    return dict(schema="pharmaradar.commercial.identity_choice.v1" if ambiguous else DOSSIER,
        status="identity_resolution_required" if ambiguous else "preliminary_not_approved",
        molecule=name, test_fixture=True, indication_dossiers=[],
        identity_resolution=dict(query=name,status="ambiguous" if ambiguous else "unique_source_candidate",
            clinical_search_terms=[] if ambiguous else ["SYNTHETIC"],
            chembl={"exact":[{"chembl_id":"CHEMBL000000","preferred_name":"synthetic"}]} if ambiguous else {}),
        registry_coverage={} if ambiguous else {"status":"searched_bounded","page_truncated":True},
        label_evidence={} if ambiguous else {"status":"found","records":[{
            "set_id":"synthetic","source_date":"2026-01-01","url":"https://example.invalid/label",
            "source":{"sha256":"a"*64},"usable_in_financial_model":False,
            "indication_text_candidates":["Do not export this text"]}]},
        ru_source_bundle={"registration":{"status":"source_unavailable"},
                          "access_programs":[{"status":"not_found_in_checked_edition"}]},
        sources=[{"url":"https://example.invalid/source","status":"source_unavailable","checked_at":"2026-01-01"}])

class DiagnosticTests(unittest.TestCase):
    def test_projection_and_xlsx_never_invent_indication(self):
        for ambiguous in (False,True):
            with self.subTest(ambiguous=ambiguous):
                d=incomplete("фенозувир",ambiguous)
                p=project(d); c=p["cards"][0]; rows=c["rows"]
                self.assertTrue(p["diagnostic"]);self.assertFalse(p["usable_in_financial_model"])
                self.assertIsNone(c["indication"]); self.assertIsNone(c["nct"])
                self.assertEqual([r["value"] for r in rows if r["group"]=="Воронка не построена"],[None]*6)
                self.assertEqual(next(r["value"] for r in rows if r["field"]=="Первый блокер"),"identity" if ambiguous else "registry/indication")
                self.assertNotIn("Do not export",str(p))
                self.assertTrue(any("2026-01-01" in r["dates"] for r in rows))
                w=load_workbook(BytesIO(workbook(p)))
                self.assertEqual(list(w.active.values)[1:],[tuple(r[k] if r[k]!="" else None for k in COLS) for r in rows]);w.close()

    def test_real_http_queue_diagnostic_exports(self):
        helper=test_b_card_api.CardApiTests()
        def fake(store,op,job):
            return incomplete(op.query,op.query=="цимелотан")
        with TemporaryDirectory() as home, patch("pharmaradar.analysis.task",side_effect=fake), TestClient(create_app(home)) as client:
            for name in ("цимелотан","юмифлоксан"):
                ident,_=helper.wait_job(client,client.post("/api/v1/jobs",json={"kind":"commercial","query":name},headers={"X-PharmaRadar":"1"}))
                rows=helper.compare_card(client,ident)
                self.assertTrue(any(r["group"]=="Воронка не построена" for r in rows))
                self.assertTrue(all(r["nct"] is None for r in rows))

    def test_numeric_candidate_visible_but_never_becomes_model_input(self):
        d=fixture("arbitrary","Arbitrary condition","NCT00000001",[None]*6)
        row=d["indication_dossiers"][0]
        row["cohort_discovery"]={"status":"needs_manual_review","coverage_summary":{"numeric_candidates":1},
          "searches":[{"kind":"epidemiology","hit_count":30,"status":"found","truncated":True}],
          "candidates":[{"raw_value":1234,"unit_hint":"persons_or_cases_unverified","usable_in_financial_model":False}]}
        row["market_research"]={"usable_in_financial_model":False,"numeric_candidate_count":1,
           "publications":[{"numeric_candidates":[{"raw_value":"20 patients","metric":"eligible_population",
             "unit_family":"patients","usable_in_financial_model":False,"source":{"url":"https://example.invalid/p","retrieved_at":"2026-01-01"}}]}]}
        rows=project(d)["cards"][0]["rows"]
        self.assertTrue(all(r["value"] is None for r in rows[:6]))
        self.assertEqual(next(r["value"] for r in rows if r["group"]=="Поиск рыночных доказательств · кандидаты"),"20 patients")
        self.assertEqual(next(r["value"] for r in rows if r["field"]=="Кандидат — не вход модели"),1234)
if __name__=="__main__": unittest.main()

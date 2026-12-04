"""Exercise the actual HTTP routes and queue with synthetic source responses."""
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch
import unittest

from workspace_tests.b_http_client import TestClient
from openpyxl import load_workbook
from pharmaradar import catalog
from pharmaradar.api import create_app
from pharmaradar.card_projection import COLS
from pharmaradar.packages import Store
from workspace_tests.test_b_card_projection import fixture


class CardApiTests(unittest.TestCase):
    def wait_job(self, client, response):
        self.assertEqual(response.status_code,200,response.text)
        ident=response.json()["id"]; deadline=monotonic()+10
        while monotonic()<deadline:
            r=client.get(f"/api/v1/jobs/{ident}"); self.assertEqual(r.status_code,200,r.text)
            state=r.json()
            if state["status"]=="done": return ident,state["result"]
            if state["status"] not in ("queued","running"): self.fail(str(state))
            sleep(.01)
        self.fail("Synthetic job did not finish")

    def compare_card(self, client, ident, suffix=""):
        card=client.get(f"/api/v1/jobs/{ident}/card"+suffix)
        self.assertEqual(card.status_code,200,card.text)
        rows=[r for c in card.json()["cards"] for r in c["rows"]]
        file=client.get(f"/api/v1/jobs/{ident}/card.xlsx"+suffix)
        self.assertEqual(file.status_code,200)
        book=load_workbook(BytesIO(file.content))
        try:
            self.assertEqual(list(book.active.values)[1:],[tuple(r[k] if r[k]!="" else None for k in COLS) for r in rows])
            self.assertFalse(any(c.data_type=="f" for row in book.active for c in row))
        finally: book.close()
        return rows

    def test_russian_inn_job_card_xlsx(self):
        cases={"ралинепаг":("PAH","NCT00000001",[120,120,36,None,468,163800000]),
               "дупилумаб":("Atopic Dermatitis","NCT00000002",[1000,500,100,2600,1300,123000])}
        def fake(store,op,job):
            self.assertEqual(op.kind,"commercial"); self.assertFalse(op.live)
            return fixture(op.query,*cases[op.query])
        with TemporaryDirectory() as home, patch("pharmaradar.analysis.task",side_effect=fake), TestClient(create_app(home),base_url="http://localhost") as client:
            for name,(_,_,values) in cases.items():
                with self.subTest(name=name):
                    ident,_=self.wait_job(client,client.post("/api/v1/jobs",json={"kind":"commercial","query":name},headers={"X-PharmaRadar":"1"}))
                    rows=self.compare_card(client,ident)
                    self.assertEqual([r["value"] for r in rows if r["group"].endswith(" · base")],values)
                    self.assertIn("source_unavailable",[r["status"] for r in rows])
                    self.assertTrue(any("2026-01-01" in r["dates"] and "example.invalid" in r["links"] for r in rows))

    def test_batch_http_rank_provenance_and_individual_export(self):
        with TemporaryDirectory() as home:
            folder=Path(home)/"synthetic";folder.mkdir()
            with closing(catalog.create(folder/"catalog.sqlite")) as db, db:
                meta={"model_id":"test","score_date":"2026-01-01","issued_on":"2026-01-02","model_sha256":"synthetic"}
                db.execute("INSERT INTO model VALUES(?,?)",("test",catalog.dump(meta)))
                for rank in range(1,4):
                    mid=f"M-{rank:032x}"
                    catalog.insert_molecule(db,mid,f"Test {rank}",1,0,[],[],{})
                    db.execute("INSERT INTO score VALUES(?,?,?,?,?)",("test",rank,mid,f"Test {rank}",.1))
            def fake(store,op,job):
                self.assertFalse(op.live)
                if op.query.endswith("2"): raise RuntimeError("synthetic failure")
                return fixture(op.query,"Test","NCT00000001",[1,1,1,1,1,1])
            with patch.object(Store,"active",return_value=folder), patch("pharmaradar.analysis.task",side_effect=fake), TestClient(create_app(home),base_url="http://localhost") as client:
                body={"filters":{"model_id":"test","top":3,"offset":2},"score_date":"2026-01-01","model_sha256":"synthetic"}
                ident,result=self.wait_job(client,client.post("/api/v1/commercial-batch",json=body,headers={"X-PharmaRadar":"1"}))
                self.assertEqual([x["rank"] for x in result["items"]],[1,2,3])
                self.assertEqual([x["status"] for x in result["items"]],["preliminary","failed","preliminary"])
                self.assertEqual(result["ranking"]["score_date"],"2026-01-01")
                self.compare_card(client,ident,"?item=2")
                self.assertEqual(client.get(f"/api/v1/jobs/{ident}/batch/1/result").status_code,409)
                self.assertEqual(client.get(f"/api/v1/jobs/{ident}/card?item=1").status_code,409)
                body["score_date"]="2026-01-02"
                self.assertEqual(client.post("/api/v1/commercial-batch",json=body,headers={"X-PharmaRadar":"1"}).status_code,409)


if __name__=="__main__": unittest.main()

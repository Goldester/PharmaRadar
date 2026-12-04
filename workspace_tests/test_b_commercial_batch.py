"""Synthetic Top-N acceptance; no live registry calls or private indexes."""
import unittest
from types import SimpleNamespace

from pharmaradar.commercial_batch import ranked_selection, run_batch, MAX_BATCH
from pharmaradar.jobs import Cancelled


class Filters(SimpleNamespace):
    def model_copy(self, update):
        return Filters(**{**vars(self),**update})


class Catalog:
    def __init__(self, count=60):
        self.rows=[{"molecule_id":f"synthetic-{i}","display":f"Test {i}","rank":i,"score":0.1} for i in range(1,count+1)]

    def models(self,db):
        return [{"model_id":"synthetic-model","score_date":"2026-01-01","model_sha256":"test","issued_on":"2026-01-02"}]

    def listing(self,db,f,mid):
        assert f.offset==0 and f.sort=="rank" and f.order=="asc"
        rows=[r for r in self.rows if r["rank"]<=f.top]
        return {"total":len(rows),"items":rows[:f.limit]}


def filters(top):
    return Filters(top=top,model_id="synthetic-model",offset=50,limit=50,sort="score",order="desc",as_of=None,known_by=None)


class Job:
    def __init__(self):
        self.previews=[]

    def progress(self,text):
        pass

    def preview(self,title,value):
        self.previews.append(value)


def dossier():
    return {"schema":"pharmaradar.commercial.molecule_dossier.v1","status":"preliminary_not_approved","indication_dossiers":[{"indication":"Test"}]}


class BatchTests(unittest.TestCase):
    def test_top_n_across_pages_and_snapshot(self):
        for n in (3,5,10,60):
            snapshot,rows=ranked_selection(Catalog(),None,filters(n),"2026-01-01","test")
            self.assertEqual([r["rank"] for r in rows],list(range(1,n+1)))
            self.assertEqual(snapshot["score_date"],"2026-01-01")
        for n in (None,0,MAX_BATCH+1):
            with self.assertRaises(ValueError): ranked_selection(Catalog(),None,filters(n),"2026-01-01")
        with self.assertRaises(ValueError): ranked_selection(Catalog(),None,filters(3),"2026-01-02")
        with self.assertRaises(ValueError): ranked_selection(Catalog(),None,filters(3),"2026-01-01","changed")

    def test_partial_success_retains_all_rows(self):
        snapshot,rows=ranked_selection(Catalog(),None,filters(5),"2026-01-01")
        seen=[]
        def collect(mid,job):
            seen.append(mid)
            job.progress("synthetic")
            if mid.endswith("-2"): raise RuntimeError("secret fake error")
            if mid.endswith("-3"): return {"status":"identity_resolution_required"}
            if mid.endswith("-4"): return {**dossier(),"sources":[{"error":"unavailable"}]}
            if mid.endswith("-5"): return {**dossier(),"indication_dossiers":[]}
            return dossier()
        job=Job(); result=run_batch(rows,snapshot,collect,job)
        self.assertEqual(seen,[r["molecule_id"] for r in rows])
        self.assertEqual([r["status"] for r in result["items"]],["preliminary","failed","identity_resolution_required","partial","no_indications"])
        self.assertNotIn("secret fake error",str(result))
        self.assertFalse(result["usable_in_financial_model"])
        self.assertEqual(result["ranking"],snapshot)
        self.assertTrue(all("result" not in r for r in job.previews[-1]))

    def test_cancellation_is_not_item_failure(self):
        snapshot,rows=ranked_selection(Catalog(),None,filters(3),"2026-01-01")
        seen=[]
        def collect(mid,job):
            seen.append(mid)
            raise Cancelled()
        with self.assertRaises(Cancelled): run_batch(rows,snapshot,collect,Job())
        self.assertEqual(len(seen),1)


if __name__=="__main__": unittest.main()

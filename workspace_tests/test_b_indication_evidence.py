"""Registry and label candidates must not imply RU authorization."""
import unittest
from io import BytesIO
from openpyxl import load_workbook
from pharmaradar.labels import indication_mentions
from pharmaradar.card_projection import project,workbook,COLS
from workspace_tests.test_b_card_projection import fixture

class IndicationEvidenceTests(unittest.TestCase):
    def label(self,**overrides):
        return dict(dict(identity_scope="exact_active_ingredient_candidate",jurisdiction="US",
            usable_in_financial_model=False,source_date="2026-01-01",set_id="synthetic",
            source={"url":"https://example.invalid/label","sha256":"a"*64},
            section_locator="SPL 34067-9",indication_text_candidates=["Not indicated for arbitrary beta condition."]),
            **overrides)
    def test_even_negated_text_is_only_candidate(self):
        evidence=indication_mentions({"status":"found","records":[self.label()]},"Arbitrary Beta Condition")
        self.assertEqual(evidence["status"],"dated_us_label_text_mention")
        self.assertEqual(evidence["russian_indication_status"],"not_verified")
        self.assertFalse(evidence["usable_in_financial_model"])
        self.assertNotIn("indication_text_candidates",evidence["matches"][0])
    def test_exclusions_and_unknown(self):
        for record in [self.label(identity_scope="combination_context_only"),self.label(source_date=None),
                       self.label(usable_in_financial_model=True),self.label(jurisdiction="RU")]:
            self.assertEqual(indication_mentions({"records":[record]},"Arbitrary Beta Condition")["matches"],[])
        self.assertEqual(indication_mentions({"records":[]},"Other")["status"],"label_evidence_unavailable")
        self.assertEqual(indication_mentions({"records":[self.label()]},"Beta Cond")["matches"],[])
    def test_card_and_xlsx_have_same_label_status_without_raw_text(self):
        d=fixture("synthetic","Arbitrary Beta Condition","NCT00000001",[1]*6)
        d["indication_dossiers"][0]["indication_evidence"]=indication_mentions({"status":"found","records":[self.label()]},"Arbitrary Beta Condition")
        p=project(d)
        rows=p["cards"][0]["rows"]
        status=[r for r in rows if r["group"]=="Статус показания"]
        self.assertEqual([r["status"] for r in status],["not_approved","needs_review","not_verified","reference_only"])
        self.assertIsNone(status[2]["value"])
        self.assertIn("2026-01-01",status[3]["dates"])
        self.assertNotIn("Not indicated",str(status))
        with BytesIO(workbook(p)) as stream:
            w=load_workbook(stream)
            self.assertEqual(list(w.active.values)[1:],[tuple(r[k] if r[k]!="" else None for k in COLS) for r in rows])
            w.close()
if __name__=="__main__":unittest.main()

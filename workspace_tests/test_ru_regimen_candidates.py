"""Synthetic official PDF directive candidates and review boundaries."""
from datetime import date
from hashlib import sha256
import unittest
from radar.commercial.ru_regimen_candidates import extract, from_report
from radar.commercial.regimen_candidates import prepare_import
from workspace_tests.test_regimen_candidates import fixture

TODAY = date(2026,12,4)
DOC = dict(url="https://apicr.minzdrav.gov.ru/API.ashx?op=GetClinrecPdf&id=123_4", id="RU:CR:123_4",
           edition="4", match_basis="exact_code", matched_code_families=["A01"], catalog_status="fixture")
RECEIPT = dict(sha256="a"*64, source=dict(url=DOC["url"], sha256="a"*64), title_identity=dict(status="found"),
               edition_metadata=dict(approval_year=2025, stated_end_year=2027))


def candidate(sentence="Рекомендуется назначить arbitrary substance по 5 мг внутрь 2 раза в сутки в течение 10 дней.", **changes):
    row = dict(regimen_mentions=["arbitrary substance"], regimen_scope="single_named_medicine_not_monotherapy_claim",
               evidence_status="machine_extracted_directive", polarity="positive", source_url=DOC["url"]+"#page=7",
               cohort={"age":"synthetic"}, section="3. Лечение", locator=dict(pdf_page=7, code_version="123_4",
                  document_sha256="a"*64, statement_sha256=sha256(sentence.encode()).hexdigest()))
    row.update(changes)
    return extract(sentence,row,DOC,RECEIPT,as_of=TODAY)


class RussianRegimenTest(unittest.TestCase):
    def test_literal_directive(self):
        c = candidate()[0]
        self.assertEqual((c["dose"],c["route"],c["interval_hours"],c["explicit_duration_days"]),("5","oral",12,10))
        self.assertEqual(c["source_date"],"2025")
        self.assertEqual(c["edition"],"4")
        self.assertFalse(c["currentness_verified"])
        self.assertFalse(c["usable_in_financial_model"])
        self.assertEqual(c["flags"],[])
        self.assertNotIn("statement",c)

    def test_reverse_and_decimal(self):
        c = candidate("Рекомендуется назначить arbitrary substance по 2,5 мг каждые 2 недели подкожно в течение 4 недель.")[0]
        self.assertEqual((c["dose"],c["interval_hours"],c["explicit_duration_days"]),("2.5",336,28))

    def test_multidrug_and_negative_excluded(self):
        self.assertFalse(candidate(regimen_mentions=["a","b"]))
        self.assertFalse(candidate(polarity="negative"))
        self.assertFalse(candidate(locator={}))

    def test_complex_and_partial_rejected(self):
        for text in ("Начальная доза 5 мг внутрь 2 раза в сутки.","1 234 мг внутрь 2 раза в сутки.",
                     "5 мг внутрь 2 раза в сутки в течение 2 месяцев."):
            self.assertTrue(candidate(text)[0]["flags"])

    def test_multiple_schedules_not_independent_courses(self):
        rows = candidate("5 мг внутрь 2 раза в сутки. 10 мг внутрь 1 раз в сутки.")
        self.assertEqual(len(rows),2)
        self.assertTrue(all("multiple_schedules_in_directive" in c["flags"] for c in rows))

    def test_review_requires_currentness_and_exact_ingredient(self):
        _,p,d=fixture(); s=candidate(); d.update(schedule_id=s[0]["id"]); d.pop("ru_regimen_evidence")
        with self.assertRaises(ValueError): prepare_import(s,p,d,d["indication"],as_of=TODAY)
        d["ru_currentness_confirmed"]=True
        out=prepare_import(s,p,d,d["indication"],as_of=TODAY)
        self.assertEqual(out["preview"]["pack_equivalents"],"1")
        self.assertEqual(out["records"][0]["source"]["sha256"],"a"*64)
        self.assertFalse(out["usable_in_financial_model"])
        with self.assertRaises(ValueError): prepare_import([dict(s[0],active_ingredients=["other"])],p,d,d["indication"],as_of=TODAY)

    def test_report_filters_unrelated_drugs(self):
        c=candidate()[0]; report=dict(guideline_evidence=[dict(regimen_candidates=[c,dict(c,active_ingredients=["other"])])])
        self.assertEqual(from_report(report,"arbitrary substance"),[c])

if __name__ == "__main__": unittest.main()

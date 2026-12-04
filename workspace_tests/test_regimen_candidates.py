"""Synthetic label and pack evidence, no real dosing or pricing."""
from datetime import date
import unittest
from radar.commercial.regimen_candidates import fixed_schedules, parse_pack, pack_candidates, prepare_import
from radar.commercial.regimen_exposure import build_regimen_exposure

TODAY = date(2026,12,4)
LABEL = dict(identity_scope="exact_active_ingredient_candidate", source_date="2025-01-02",
             set_id="fixture", version="1", active_ingredients=["arbitrary substance"],
             url="https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=fixture",
             source=dict(url="https://dailymed.nlm.nih.gov/fixture.xml",sha256="a"*64,retrieved_at="2026-01-01"))
ANCHOR = dict(kind="registered_ceiling",status="observed_not_net",role="target",inn="arbitrary substance",
              registration="fixture-reg",registry_id="fixture-row",presentation="капсулы твердые, 5 мг, 10 шт. - блистеры (2) - пачки картонные",
              source_date="01.02.2026",value_rub="100",source=dict(url="https://example.invalid/fixture",sha256="b"*64,retrieved_at="2026-02-02"))
CRITERIA = {k:"synthetic "+k for k in ("age","subtype","severity","treatment_line","contraindications")}


def fixture(sentence="5 mg orally twice daily for 10 days."):
    s = fixed_schedules([sentence], LABEL, as_of=TODAY)
    p = pack_candidates([ANCHOR],as_of=TODAY)
    d = dict(schedule_id=s[0]["id"],pack_id=p[0]["id"],inn=ANCHOR["inn"],indication="arbitrary disease",
             reviewer="fixture",reviewed_at="2026-12-01",method="Synthetic review",period="2026",basis="single_course",
             population_id="fixture",criteria=CRITERIA,ru_regimen_evidence=dict(status="estimate",source_date="2025",
               method="Synthetic independent source",source=dict(url="https://example.invalid/ru",locator="fixture")))
    d.update({k:True for k in ("source_checked","identity_confirmed","clinical_scope_confirmed","presentation_verified",
                              "ru_applicability_confirmed","route_confirmed","horizon_confirmed")})
    return s,p,d


class RegimenCandidateTest(unittest.TestCase):
    def test_literal_schedule_and_provenance(self):
        s,_,_ = fixture()
        self.assertEqual((s[0]["dose"],s[0]["interval_hours"],s[0]["explicit_duration_days"]),("5",12,10))
        self.assertFalse(s[0]["indication_confirmed"])
        self.assertEqual(s[0]["source"]["sha256"],"a"*64)
        self.assertNotIn("quote",s[0])
        self.assertEqual(len(s[0]["locator"]["text_sha256"]),64)

    def test_reverse_explicit_route_order(self):
        s,p,d = fixture("5 mg twice daily by mouth for 10 days.")
        self.assertEqual(s[0]["interval_hours"],12)
        self.assertEqual(prepare_import(s,p,d,d["indication"],as_of=TODAY)["preview"]["administrations"],20)

    def test_spl_dosage_section_excludes_tables_and_other_sections(self):
        from pharmaradar.labels import spl
        raw = b'''<document xmlns="urn:hl7-org:v3">
          <setId root="11111111-1111-1111-1111-111111111111"/><id root="fixture"/>
          <effectiveTime value="20250102"/><versionNumber value="1"/>
          <ingredient classCode="ACTIB"><ingredientSubstance><name>arbitrary substance</name></ingredientSubstance></ingredient>
          <component><structuredBody><component><section><code code="34067-9"/><text><paragraph>5 mg orally once daily.</paragraph></text></section></component>
          <component><section><code code="34068-7"/><text><paragraph>5 mg twice daily by mouth for 10 days.</paragraph>
          <table><tbody><tr><td><paragraph>9 mg orally once daily.</paragraph></td></tr></tbody></table>
          </text></section></component></structuredBody></component></document>'''
        row = spl(raw)
        self.assertEqual(row["openfda"]["substance_name"],["arbitrary substance"])
        self.assertEqual(row["dosage_and_administration"],["5 mg twice daily by mouth for 10 days."])
        self.assertEqual(fixed_schedules(row["dosage_and_administration"],LABEL,as_of=TODAY)[0]["interval_hours"],12)

    def test_capsules_and_explicit_concentration(self):
        self.assertEqual(parse_pack(ANCHOR["presentation"])["units_per_pack"],20)
        x=parse_pack("раствор для подкожного введения, 2,5 мг/мл, 2 мл - шприцы (3) - пачки картонные")
        self.assertEqual((x["strength_per_unit"],x["strength_unit"],x["units_per_pack"]),("5","mg",3))
        self.assertIsNone(parse_pack("раствор для подкожного введения, 2/5 мг/мл, 2 мл - шприцы (3)"))
        self.assertIsNone(parse_pack("таблетки, 5 мг + 10 мг, 20 шт. - блистеры (1) - пачки картонные"))

    def test_reviewed_course_reaches_existing_engine(self):
        s,p,d=fixture()
        out=prepare_import(s,p,d,d["indication"],as_of=TODAY)
        self.assertEqual(out["preview"]["administrations"],20)
        self.assertEqual(out["preview"]["pack_equivalents"],"1")
        self.assertTrue(out["target_definition_required"])
        self.assertFalse(out["usable_in_financial_model"])
        c=dict(scope=dict(inn_terms=[ANCHOR["inn"]],indication=d["indication"],period="2026",as_of=TODAY.isoformat(),
                          population_id="fixture",metric="eligible_courses",definition_status="source_defined_preliminary"),criteria=CRITERIA)
        result=build_regimen_exposure(c,out,[ANCHOR])
        self.assertEqual(result["derived_inputs"][0]["value"],1)
        self.assertIsNone(result["observations"][0]["price_references"][0]["manufacturer_net_price"])

    def test_normalized_indication_alias_in_regimen_engine(self):
        s,p,d=fixture()
        d["indication"]="type 2 diabetes mellitus"
        out=prepare_import(s,p,d,"type 2 diabetes",as_of=TODAY)
        c=dict(scope=dict(inn_terms=[ANCHOR["inn"]],indication="type2 diabetes",period="2026",as_of=TODAY.isoformat(),
                          population_id="fixture",metric="eligible_courses",definition_status="source_defined_preliminary"),criteria=CRITERIA)
        self.assertEqual(build_regimen_exposure(c,out)["derived_inputs"][0]["value"],1)

    def test_maintenance_requires_explicit_horizon(self):
        s,p,d=fixture("5 mg orally once daily.")
        with self.assertRaises(ValueError): prepare_import(s,p,d,d["indication"],as_of=TODAY)
        d.update(basis="52_week_equivalents",maintenance_confirmed=True)
        self.assertEqual(prepare_import(s,p,d,d["indication"],as_of=TODAY)["preview"]["administrations"],364)

    def test_complex_or_partial_tokens_do_not_prepare(self):
        for sentence in ("Initial 5 mg orally once daily for 10 days.","1 234 mg orally once daily for 10 days.",
                         "5 mg orally once daily for 2 months.","5 mg orally once daily then increase to 10 mg."):
            with self.subTest(sentence=sentence):
                s,p,d=fixture(sentence)
                self.assertTrue(s[0]["flags"])
                with self.assertRaises(ValueError): prepare_import(s,p,d,d["indication"],as_of=TODAY)

    def test_missing_review_or_replay_and_wrong_route(self):
        s,p,d=fixture()
        for patch in (dict(ru_regimen_evidence={}),dict(identity_confirmed=False),dict(schedule_id="other"),
                      dict(indication="other"),dict(inn="other"),dict(reviewed_at="2027-01-01")):
            with self.subTest(patch=patch):
                with self.assertRaises(ValueError): prepare_import(s,p,dict(d,**patch),d["indication"],as_of=TODAY)
        s,p,d=fixture("5 mg subcutaneously once daily for 10 days.")
        with self.assertRaises(ValueError): prepare_import(s,p,d,d["indication"],as_of=TODAY)

    def test_label_identity_and_unsupported_pack(self):
        self.assertFalse(fixed_schedules(["5 mg orally once daily."],dict(LABEL,identity_scope="combination_context_only"),as_of=TODAY))
        p=pack_candidates([dict(ANCHOR,presentation="unknown package")],as_of=TODAY)
        self.assertEqual(p[0]["status"],"unparsed_presentation")
        self.assertFalse(pack_candidates([dict(ANCHOR,source_date="2027")],as_of=TODAY))


if __name__ == "__main__": unittest.main()

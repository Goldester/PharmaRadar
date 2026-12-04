"""Synthetic SKU economics; no real drug prices or treatment assumptions."""
import unittest
from radar.commercial.sku_finance import annual_rows, attach, SCHEMA
from radar.commercial.multi_pack import calculate
from workspace_tests.test_multi_pack import sample, TODAY


def fixture():
    r,_,anchors=sample(); allocation=calculate(r,TODAY,anchors)["allocation"]
    def ev(v,unit): return dict(value=v,unit=unit,status="scenario",assumption="synthetic",source_date="2026")
    terms={k:dict(price_basis="manufacturer_net",cost_basis="izvarino_external_variable_cogs",
        net_price_per_pack=ev(p,"RUB_per_pack_manufacturer_net"),variable_cost_per_pack=ev(c,"RUB_per_pack_external_variable_cogs"))
        for k,p,c in (("a",6,2),("b",5,3))}
    config=dict(schema=SCHEMA,scope_confirmed=True,allocation_record=r,reference_anchors=anchors,
        approved_phase_allocations=allocation["phase_allocations"],population_id=r["population_id"],
        exposure_basis="full_treatment_courses",course_completion_confirmed=True,currency="RUB",money_basis="nominal",
        cost_basis="izvarino_external_variable_cogs",annual_terms=[dict(calendar_year=2027,money_basis="nominal",presentations=terms)])
    forecast=dict(kind="acute",annual_schedule=[dict(year_index=0,calendar_year=2027,treatment_courses=100)])
    candidate=dict(label=r["inn"],indication=r["indication"])
    model=dict(currency="RUB",money_basis="nominal",base_year=2026,horizon_years=1,routes=dict(izvarino="own_development",manufacturing_partner=None),events=[dict(id="launch",year=1)],cash_flows=[])
    return config,forecast,candidate,model


class SkuFinanceTest(unittest.TestCase):
    def test_distinct_prices_and_costs(self):
        c,f,d,m=fixture(); x=annual_rows(c,f,d,as_of=TODAY); y=x["annual_schedule"][0]
        self.assertEqual([r["forecast_packs"] for r in y["presentations"]],[100,200])
        self.assertEqual((y["revenue"],y["variable_cogs"],y["contribution"]),(1600,800,800))
        flows=attach(m,x,"launch")["cash_flows"]
        self.assertEqual(len(flows),4); self.assertTrue(all(r["conditional_on"]["event_id"]=="launch" for r in flows))
        self.assertFalse(m["cash_flows"])

    def test_missing_cost_blocks_total(self):
        c,f,d,m=fixture(); c["annual_terms"][0]["presentations"]["a"]["variable_cost_per_pack"]=dict(unit="RUB_per_pack_external_variable_cogs",status="missing",value=None,missing_reason="unavailable")
        x=annual_rows(c,f,d,as_of=TODAY); self.assertEqual(x["status"],"partial"); self.assertIsNone(x["annual_schedule"][0]["contribution"])
        self.assertTrue(any(r["amount"]["status"]=="missing" for r in attach(m,x,"launch")["cash_flows"]))

    def test_no_ceiling_or_missing_sku(self):
        c,f,d,_=fixture(); c["annual_terms"][0]["presentations"]["a"]["price_basis"]="registered_ceiling"
        with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)
        c,f,d,_=fixture(); c["annual_terms"][0]["presentations"].pop("a")
        with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)

    def test_scope_and_replay(self):
        for change in (lambda c,f,d:c.update(population_id="wrong"),lambda c,f,d:c.update(approved_phase_allocations=[]),lambda c,f,d:d.update(label="other"),lambda c,f,d:f.update(kind="chronic"),lambda c,f,d:c.update(course_completion_confirmed=False)):
            c,f,d,_=fixture(); change(c,f,d)
            with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)

    def test_no_duplicate_or_partner_cost(self):
        c,f,d,m=fixture(); x=annual_rows(c,f,d,as_of=TODAY)
        m["cash_flows"]=[dict(category="sales_revenue")]
        with self.assertRaises(ValueError): attach(m,x,"launch")
        m["cash_flows"]=[]; m["routes"]["manufacturing_partner"]="contract_manufacturing"
        with self.assertRaises(ValueError): attach(m,x,"launch")

    def test_unknown_course_volume_and_launch(self):
        c,f,d,m=fixture(); f["annual_schedule"][0]["treatment_courses"]=None
        x=annual_rows(c,f,d,as_of=TODAY); self.assertIsNone(x["annual_schedule"][0]["revenue"])
        m["events"][0]["year"]=2
        with self.assertRaises(ValueError): attach(m,x,"launch")

if __name__ == "__main__": unittest.main()

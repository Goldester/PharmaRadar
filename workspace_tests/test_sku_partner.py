"""Synthetic contract manufacturing cash flows; no actual prices or forecasts."""
from copy import deepcopy
import unittest
from radar.commercial.sku_finance import annual_rows, attach, CONTRACT
from workspace_tests.test_sku_finance import fixture as base_fixture, TODAY


def ev(value, unit):
    return dict(status="scenario", value=value, unit=unit, source_date="2026", assumption="synthetic")


def fixture(multiplier=1):
    c, f, d, m = base_fixture()
    c.update(cost_basis=CONTRACT, contract_terms_confirmed=True, costs_nonoverlap_confirmed=True)
    terms = c["annual_terms"][0]["presentations"]
    for sku, (fee, cost, other) in zip(terms.values(), ((3, 2, 1), (4, 2, 0.5))):
        sku.pop("variable_cost_per_pack")
        sku.update(cost_basis=CONTRACT, manufacturing_fee_per_pack=ev(fee, "RUB_per_pack_contract_manufacturing_fee"),
            partner_variable_cost_per_pack=ev(cost, "RUB_per_pack_partner_variable_cogs"),
            izvarino_nonmanufacturing_cost_per_pack=ev(other, "RUB_per_pack_izvarino_nonmanufacturing_variable_cost"))
    c["annual_terms"] = [dict(calendar_year=2027+i, money_basis="nominal", presentations=deepcopy(terms)) for i in range(3)]
    f["annual_schedule"] = [dict(year_index=i, calendar_year=2027+i, treatment_courses=100*(i+1)*multiplier) for i in range(3)]
    m.update(horizon_years=3, discount_rate_basis="nominal", tax_treatment=dict(izvarino="pre_tax", manufacturing_partner="pre_tax"),
        discount_rate={owner:dict(status="scenario",value=0.1,assumption="synthetic") for owner in ("izvarino","manufacturing_partner")})
    m["routes"]["manufacturing_partner"] = "contract_manufacturing"
    m["events"][0].update(parent_event_id=None, conditional_probability=dict(status="scenario", value=0.5, assumption="synthetic"))
    for owner, category, value in (("izvarino","clinical_development",300),("manufacturing_partner","capex",200)):
        m["cash_flows"].append(dict(id="initial_"+owner,owner=owner,category=category,year=0,direction="outflow",
            amount=dict(status="scenario",value=value,assumption="synthetic"),currency="RUB",conditional_on=None,internal_transfer=False,transaction_id=None))
    return c,f,d,m


class SkuPartnerTest(unittest.TestCase):
    def test_owner_contributions_and_pairing(self):
        c,f,d,m=fixture(); sku=annual_rows(c,f,d,as_of=TODAY)
        y=sku["annual_schedule"][0]
        self.assertEqual((y["revenue"],y["variable_cogs"],y["manufacturing_fee"],y["partner_variable_cogs"]),(1600,200,1100,600))
        self.assertEqual((y["contribution"],y["partner_contribution"]),(300,500))
        ledger=attach(m,sku,"launch")["cash_flows"]
        self.assertEqual(len(ledger),32)
        for txn in {r["transaction_id"] for r in ledger if r["internal_transfer"]}:
            pair=[r for r in ledger if r["transaction_id"]==txn]
            self.assertEqual(len(pair),2)
            self.assertEqual(pair[0]["amount"],pair[1]["amount"])
            self.assertEqual({r["direction"] for r in pair},{"inflow","outflow"})
            self.assertEqual({r["owner"] for r in pair},{"izvarino","manufacturing_partner"})
            self.assertEqual(pair[0]["conditional_on"],pair[1]["conditional_on"])
        self.assertEqual(len(m["cash_flows"]),2)

    def test_missing_fee_is_missing_for_both_owners(self):
        c,f,d,m=fixture(); term=c["annual_terms"][0]["presentations"]["a"]
        term["manufacturing_fee_per_pack"]=dict(status="missing",value=None,unit="RUB_per_pack_contract_manufacturing_fee",missing_reason="synthetic gap")
        sku=annual_rows(c,f,d,as_of=TODAY)
        self.assertEqual(sku["status"],"partial")
        self.assertIsNone(sku["annual_schedule"][0]["contribution"])
        self.assertIsNone(sku["annual_schedule"][0]["partner_contribution"])
        pair=[r for r in attach(m,sku,"launch")["cash_flows"] if r["transaction_id"]=="sku_fee_1_0"]
        self.assertEqual(len(pair),2)
        self.assertTrue(all(r["amount"]["status"]=="missing" and r["amount"]["value"] is None for r in pair))

    def test_cost_basis_and_contract_attestation(self):
        for field in ("contract_terms_confirmed","costs_nonoverlap_confirmed"):
            c,f,d,m=fixture(); c[field]=False
            with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)
        c,f,d,m=fixture(); c["annual_terms"][0]["presentations"]["a"]["variable_cost_per_pack"]=ev(2,"RUB_per_pack_external_variable_cogs")
        with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)
        c,f,d,m=fixture(); c["annual_terms"][0]["presentations"]["a"]["manufacturing_fee_per_pack"]["unit"]="RUB_per_pack_manufacturer_net"
        with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)

    def test_duplicate_cost_and_route_guards(self):
        c,f,d,m=fixture(); sku=annual_rows(c,f,d,as_of=TODAY)
        for category in ("manufacturing_revenue","manufacturing_service","production_cogs","materials","labor","utilities","quality_release"):
            bad=deepcopy(m); bad["cash_flows"].append(dict(category=category))
            with self.assertRaises(ValueError): attach(bad,sku,"launch")
        m["routes"]["manufacturing_partner"]=None
        with self.assertRaises(ValueError): attach(m,sku,"launch")

    def test_launch_to_horizon_coverage(self):
        c,f,d,m=fixture(); sku=annual_rows(c,f,d,as_of=TODAY)
        for years in (sku["annual_schedule"][:2],sku["annual_schedule"][1:],sku["annual_schedule"][::-1]):
            with self.assertRaises(ValueError): attach(m,dict(sku,annual_schedule=years),"launch")
        c,f,d,m=base_fixture(); sku=annual_rows(c,f,d,as_of=TODAY); m["horizon_years"]=2
        with self.assertRaises(ValueError): attach(m,sku,"launch")

    def test_three_scenario_npv_real_engine(self):
        from radar.commercial.cashflow_engine import calculate
        for multiplier in (0.5,1,1.5):
            c,f,d,m=fixture(multiplier)
            sku=annual_rows(c,f,d,as_of=TODAY)
            result=calculate(attach(m,sku,"launch"))
            self.assertEqual(len(result["internal_transfers"]),6)
            for owner,initial,margin in (("izvarino",300,300),("manufacturing_partner",200,500)):
                expected=-initial+sum(0.5*margin*multiplier*i/(1.1**i) for i in range(1,4))
                actual=result["perspectives"][owner]
                self.assertEqual(actual["status"],"complete")
                self.assertAlmostEqual(actual["metrics"]["expected_npv"],expected,places=8)

    def test_engine_missing_fee_blocks_both_npvs(self):
        from radar.commercial.cashflow_engine import calculate
        c,f,d,m=fixture(); term=c["annual_terms"][0]["presentations"]["a"]
        term["manufacturing_fee_per_pack"]=dict(status="missing",value=None,unit="RUB_per_pack_contract_manufacturing_fee",missing_reason="synthetic gap")
        result=calculate(attach(m,annual_rows(c,f,d,as_of=TODAY),"launch"))
        for row in result["perspectives"].values():
            self.assertEqual(row["status"],"incomplete")
            self.assertIsNone(row["metrics"]["expected_npv"])

if __name__ == "__main__": unittest.main()

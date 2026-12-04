"""Synthetic pack arithmetic; no real drug or treatment advice."""
import unittest
from radar.commercial.multi_pack import calculate, build
from radar.commercial.regimen_exposure import build_regimen_exposure
from workspace_tests.test_regimen_exposure import fixture, TODAY, E


def sample():
    r,c,p=fixture()
    a=r.pop("pack"); a.update(inn=r["inn"],presentation_id="a",release_type="fixture")
    b=dict(a,presentation_id="b",registration="other-reg",registry_id="other-price",presentation="fixture 10 mg",strength_per_unit=10,units_per_pack=1)
    r.update(kind="regimen_multi_pack",allocation_id="mix",interchangeability_confirmed=True,presentations=[a,b])
    r["regimen"].update(days=2,phases=[dict(E,kind="scheduled",days=2,interval_hours=24,dose=15,dose_unit="mg")])
    p.update(value_rub="10")
    q=dict(p,registration=b["registration"],registry_id=b["registry_id"],presentation=b["presentation"],value_rub="8")
    return r,c,[p,q]


class MultiPackTest(unittest.TestCase):
    def test_exact_mixed_strength_cheaper(self):
        r,c,a=sample(); x=calculate(r,TODAY,a)
        self.assertEqual(x["status"],"minimum_ceiling_reference")
        self.assertEqual(x["allocation"]["whole_pack_cost_rub"],"26")
        self.assertEqual(x["allocation"]["phase_allocations"][0]["units_per_administration"],[1,1])
        self.assertIsNone(x["manufacturer_net_revenue"])
        self.assertFalse(x["usable_in_financial_model"])
        self.assertEqual(build(c,dict(records=[r]),a)["status"],"reference_only")

    def test_separate_reference_not_scalar_revenue(self):
        r,c,a=sample(); x=build_regimen_exposure(c,dict(records=[r]),a)
        self.assertEqual(x["multi_presentation"]["status"],"reference_only")
        self.assertFalse(x["derived_inputs"])
        self.assertFalse(x["usable_in_financial_model"])

    def test_missing_or_conflicting_price_no_cost_rank(self):
        r,c,a=sample()
        for prices in (a[:1],a+[dict(a[0],value_rub="11")], [a[0],dict(a[1],registration="wrong")]):
            x=calculate(r,TODAY,prices)
            self.assertEqual(x["status"],"quantity_reference_only")
            self.assertIsNone(x["allocation"]["whole_pack_cost_rub"])

    def test_no_dose_rounding(self):
        r,_,a=sample(); r["regimen"]["phases"][0]["dose"]=14
        with self.assertRaisesRegex(ValueError,"No exact"): calculate(r,TODAY,a)

    def test_no_unverified_substitution(self):
        for patch in (dict(release_type="other"),dict(inn="other"),dict(route="other"),dict(presentation_verified=False)):
            r,_,a=sample(); r["presentations"][1].update(patch)
            with self.assertRaises(ValueError): calculate(r,TODAY,a)
        r,_,a=sample(); r["interchangeability_confirmed"]=False
        with self.assertRaises(ValueError): calculate(r,TODAY,a)

    def test_search_limit_and_scope(self):
        r,c,a=sample(); r["regimen"]["phases"][0]["dose"]=1000000
        with self.assertRaisesRegex(ValueError,"search limit"): calculate(r,TODAY,a)
        r,c,a=sample(); r["population_id"]="other"
        self.assertEqual(build(c,dict(records=[r]),a)["status"],"no_compatible_allocation")

    def test_whole_pack_rounding_across_phases(self):
        r,c,a=sample(); r["regimen"]["phases"]=[dict(E,kind="scheduled",days=1,interval_hours=24,dose=5,dose_unit="mg")]*2
        x=calculate(r,TODAY,a)
        self.assertEqual(x["allocation"]["whole_pack_cost_rub"],"10")
        self.assertEqual(x["allocation"]["presentations"][0]["whole_packs"],1)

if __name__ == "__main__": unittest.main()

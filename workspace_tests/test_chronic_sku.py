"""Synthetic longitudinal SKU scenarios using the actual patient and cash-flow engines."""
from copy import deepcopy
import unittest
from radar.commercial.chronic_sku import BASIS, UNIT, age_schedule
from radar.commercial.sku_finance import annual_rows, attach
from radar.commercial.patient_forecast import calculate_forecast
from radar.commercial.cashflow_engine import calculate
from workspace_tests.test_sku_partner import fixture as partner_fixture, ev, TODAY
from workspace_tests.test_regimen_exposure import E


def fixture(drop=0, duration=24, initial=120, new=0):
    c,_,d,m=partner_fixture()
    record=c.pop("allocation_record")
    for k in ("reference_anchors","approved_phase_allocations","course_completion_confirmed"):
        c.pop(k)
    c["exposure_basis"]=BASIS
    c["dispensing_plan"]=dict(E, **{k:record[k] for k in ("inn","indication","territory","population_id","criteria","regimen_id","presentations")},
        dispensing_plan_id="synthetic age plan", clinical_scope_confirmed=True, dispensing_policy_confirmed=True,
        pack_rounding_included=True, no_double_counting_confirmed=True, constant_age_profile_confirmed=True,
        first_calendar_year=2027,last_calendar_year=2029,
        age_bands=[dict(E,start_month=1,end_month=1,packs_per_patient_month={"a":ev(2,UNIT),"b":ev(0,UNIT)}),
                   dict(E,start_month=2,end_month=None,packs_per_patient_month={"a":ev(0.5,UNIT),"b":ev(1,UNIT)})])
    inputs={k:dict(value=v,status="scenario",assumption="synthetic") for k,v in dict(base_year=2027,horizon_years=2,
        existing_eligible=initial,new_eligible_annual=new,access_fraction=1,share_fraction=1,duration_months=duration,
        monthly_discontinuation_fraction=drop).items()}
    if drop is None: inputs["monthly_discontinuation_fraction"]=dict(status="missing",value=None,missing_reason="synthetic gap")
    return c,calculate_forecast("chronic",inputs),d,m


class ChronicSkuTest(unittest.TestCase):
    def test_initial_and_maintenance_across_years(self):
        c,f,d,m=fixture(); sku=annual_rows(c,f,d,as_of=TODAY); rows=sku["annual_schedule"]
        self.assertEqual([r["patient_months"] for r in rows],[780,1440,660])
        self.assertEqual([r["treatment_starts"] for r in rows],[120,0,0])
        self.assertEqual([r["active_patients_year_end"] for r in rows],[120,110,0])
        self.assertEqual([[p["forecast_packs"] for p in r["presentations"]] for r in rows],[[570,660],[720,1440],[330,660]])
        self.assertTrue(all(r["treatment_courses"] is None for r in rows))
        self.assertIsNone(sku["allocation"])
        self.assertEqual(sku["status"],"complete")
        self.assertEqual(len(calculate(attach(m,sku,"launch"))["internal_transfers"]),6)

    def test_discontinuation_and_new_entrants(self):
        c,f,d,m=fixture(drop=1,new=12); rows=annual_rows(c,f,d,as_of=TODAY)["annual_schedule"]
        self.assertEqual([r["patient_months"] for r in rows],[132,12,12])
        self.assertEqual([[p["forecast_packs"] for p in r["presentations"]] for r in rows],[[264,0],[24,0],[24,0]])
        self.assertEqual([r["active_patients_year_end"] for r in rows],[0,0,0])
        c,f,d,m=fixture(drop=0.12,new=48); rows=age_schedule(f)
        self.assertTrue(all(abs(sum(r["age_months"].values())-r["patient_months"])<1e-8 for r in rows))
        self.assertGreater(rows[1]["age_months"][13],0)

    def test_periodic_repeat_purchases(self):
        c,f,d,m=fixture(duration=3); bands=c["dispensing_plan"]["age_bands"]
        bands[1]["end_month"]=2
        bands[1]["packs_per_patient_month"]={"a":ev(0,UNIT),"b":ev(0,UNIT)}
        bands.append(dict(E,start_month=3,end_month=None,packs_per_patient_month={"a":ev(1,UNIT),"b":ev(2,UNIT)}))
        rows=annual_rows(c,f,d,as_of=TODAY)["annual_schedule"]
        self.assertEqual([[p["forecast_packs"] for p in r["presentations"]] for r in rows],[[340,200],[20,40],[0,0]])

    def test_missing_exposure_and_coefficients(self):
        c,f,d,m=fixture(drop=None); sku=annual_rows(c,f,d,as_of=TODAY)
        self.assertEqual(sku["status"],"partial")
        self.assertTrue(all(r["revenue"] is None for r in sku["annual_schedule"]))
        c,f,d,m=fixture(); c["dispensing_plan"]["age_bands"][1]["packs_per_patient_month"]["a"]=dict(status="missing",value=None,unit=UNIT,missing_reason="synthetic gap")
        sku=annual_rows(c,f,d,as_of=TODAY); result=calculate(attach(m,sku,"launch"))
        self.assertTrue(all(p["metrics"]["expected_npv"] is None for p in result["perspectives"].values()))

    def test_scope_bands_and_mode_guards(self):
        for mutate in (lambda c,f,d:c["dispensing_plan"].update(population_id="other"),
                       lambda c,f,d:c["dispensing_plan"].update(pack_rounding_included=False),
                       lambda c,f,d:c["dispensing_plan"].update(last_calendar_year=2030),
                       lambda c,f,d:c["dispensing_plan"]["age_bands"][1].update(start_month=3),
                       lambda c,f,d:c["dispensing_plan"]["age_bands"][1].update(end_month=24),
                       lambda c,f,d:c["dispensing_plan"]["age_bands"][1]["packs_per_patient_month"].pop("a"),
                       lambda c,f,d:c.update(allocation_record={}),lambda c,f,d:f.update(kind="staged")):
            c,f,d,m=fixture(); mutate(c,f,d)
            with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)

    def test_reconciliation_detects_mutated_forecast(self):
        for field in ("patient_months","active_patients_year_end","treatment_starts"):
            c,f,d,m=fixture(); f["annual_schedule"][0][field]+=1
            with self.assertRaises(ValueError): annual_rows(c,f,d,as_of=TODAY)

    def test_real_cashflow_three_volume_scenarios(self):
        for multiplier in (0.5,1,1.5):
            c,f,d,m=fixture(initial=120*multiplier); sku=annual_rows(c,f,d,as_of=TODAY)
            result=calculate(attach(m,sku,"launch"))
            # Per-pack Izvarino margin A=2 B=0.5; partner margin A=1 B=2.
            for owner,initial,a,b in (("izvarino",300,2,0.5),("manufacturing_partner",200,1,2)):
                expected=-initial+sum(0.5*multiplier*(a*x+b*y)/1.1**i for i,(x,y) in enumerate(((570,660),(720,1440),(330,660)),1))
                self.assertAlmostEqual(result["perspectives"][owner]["metrics"]["expected_npv"],expected,places=8)

if __name__ == "__main__": unittest.main()

"""Synthetic distributions, no medical or market observations."""
import unittest
from radar.commercial.regimen_exposure import calculate, build_regimen_exposure, augment_bundle
from radar.commercial.indication_funnel import scoped_market_funnel
from workspace_tests.test_extended_regimen import body, TODAY, E


def fixture():
    r,c,p = body()
    r.pop("body_measures")
    r["regimen"].update(consumption_policy="discard_remainder", consumption_policy_verified=True,
                        days=1, phases=[dict(E, kind="scheduled", days=1, interval_hours=24,
                                             dose=1, dose_unit="mg", dose_basis="per_kg")])
    scope = {k:r[k] for k in ("population_id","criteria","territory","period","regimen_id","presentation_id","basis")}
    rows = []
    for ident, weight, share in (("a",1,"0.5"),("b",16,"0.5")):
        profile = dict(E, profile_id=ident, value=weight, unit="kg", scope_confirmed=True,
                       **{k:r[k] for k in ("population_id","criteria","territory","period")})
        rows.append(dict(E, stratum_id=ident, fraction=share, unit="fraction_of_treated_exposures", profile_confirmed=True,
                         treated_population_id="treated", distribution_id="mix", body_measures={"kg":profile}))
    r["exposure_distribution"] = dict(E, **scope, denominator="treated_full_exposure_equivalents", treated_population_id="treated",
        distribution_id="mix", coverage_confirmed=True, disjoint_confirmed=True, prescribing_mix_confirmed=True, strata=rows)
    c["scope"]["unit"] = "courses_per_year"
    c["eligible_estimate"] = dict(value=100, low=100, high=100, status="estimate", steps=[E])
    return r,c,p


class MixTest(unittest.TestCase):
    def test_round_each_stratum_before_weighting(self):
        r,c,p = fixture(); x=calculate(r,TODAY)
        self.assertEqual(x["administered_quantity"],"8.5")
        self.assertEqual(x["presentation_units_consumed"],"2.5")
        self.assertEqual(x["pack_equivalents"],"1.25")
        self.assertEqual(x["mean_whole_packs_per_exposure"],"1.5")
        self.assertIsNone(x["whole_packs_for_one_exposure"])
        self.assertEqual(x["discarded_quantity"],"4")
        out=build_regimen_exposure(c,dict(records=[r]),[p]); self.assertEqual(out["derived_inputs"][0]["treated_population_id"],"treated")
        self.assertEqual(out["observations"][0]["price_references"][0]["cost_per_exposure_whole_packs"],"150.375")

    def test_incomplete_or_overlapping_distribution(self):
        for changes in (dict(disjoint_confirmed=False),dict(coverage_confirmed=False),dict(prescribing_mix_confirmed=False),
                        dict(denominator="eligible_patients"),dict(population_id="other"),dict(treated_population_id="fixture-pop")):
            r,_,_=fixture(); r["exposure_distribution"].update(changes)
            with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_bad_shares_and_duplicate_strata(self):
        for patch in (dict(fraction="0.4"),dict(fraction=True),dict(fraction="1.1"),dict(stratum_id="b"),dict(unit="patients"),dict(source_date="2027")):
            r,_,_=fixture(); r["exposure_distribution"]["strata"][0].update(patch)
            with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_wrong_profile_and_missing_body_adjustment(self):
        r,_,_=fixture(); r["exposure_distribution"]["strata"][0]["body_measures"]["kg"]["profile_id"]="other"
        with self.assertRaises(ValueError): calculate(r,TODAY)
        r,_,_=fixture(); r["regimen"]["phases"][0].pop("dose_basis")
        with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_market_requires_exact_treated_denominator(self):
        r,c,p=fixture()
        common={k:r[k] for k in ("inn","indication","territory","period","population_id","criteria","basis","regimen_id","presentation_id")}
        common.update(E,kind="commercial_input")
        access=dict(common,field="access_fraction",unit="fraction_of_eligible",value=.5,
                    denominator_population_id=r["population_id"],numerator_population_id="accessible")
        share=dict(common,field="share_fraction",unit="fraction_of_accessible",value=.2,denominator_population_id="accessible")
        net=dict(common,field="net_rub_per_pack",unit="RUB_per_pack_manufacturer_net",value=80,price_basis="manufacturer_net")
        b=dict(records=[r,access,share,net]); derived=build_regimen_exposure(c,b,[p])
        for treated in (None,"wrong","treated"):
            if treated is not None: share["numerator_population_id"]=treated
            out=scoped_market_funnel(c,augment_bundle(b,derived)); s={x["id"]:x["value"] for x in out["stages"]}
            self.assertEqual(s["packs"],12.5 if treated=="treated" else None)
            self.assertEqual(s["manufacturer_revenue"],1000 if treated=="treated" else None)
            self.assertFalse(out["usable_in_financial_model"])

    def test_foreign_not_automatically_weighted(self):
        r,c,p=fixture(); out=build_regimen_exposure(c,dict(records=[r]),[p])
        f=dict(r,kind="foreign_price_reference",exposure_source="reviewed_regimen_pack",pack_equivalence_confirmed=True,
               comparator_inn=r["inn"])
        self.assertIsNone(augment_bundle(dict(records=[f]),out)["records"][0]["packs_per_exposure"])

if __name__ == "__main__": unittest.main()

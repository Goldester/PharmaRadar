"""Synthetic dose quantities and profiles; not real treatment recommendations."""
import unittest
from radar.commercial.regimen_exposure import calculate, build_regimen_exposure, augment_bundle
from workspace_tests.test_regimen_exposure import fixture, TODAY, E


def body(basis="per_kg", value=10, dose=1):
    r,c,p = fixture()
    unit = "kg" if basis == "per_kg" else "m2"
    r["body_measures"] = {unit:dict(E, value=value, unit=unit, profile_id="synthetic profile", scope_confirmed=True,
        **{k:r[k] for k in ("population_id","criteria","territory","period")})}
    r["regimen"]["phases"][0].update(dose=dose, dose_basis=basis)
    return r,c,p


def combination():
    r,c,p = fixture()
    r.update(inn="substance A + substance B", component_inns=["substance A","substance B"], component_identity_confirmed=True)
    c["scope"]["inn_terms"] = [r["inn"].lower()]
    p["inn"] = r["inn"]
    r["pack"].pop("strength_per_unit"); r["pack"].pop("strength_unit")
    r["pack"]["components"] = [dict(E, inn="substance A", strength_per_unit=5, strength_unit="mg"),
                                dict(E, inn="substance B", strength_per_unit=100, strength_unit="mcg")]
    for phase in r["regimen"]["phases"]:
        if phase["kind"] == "rest": continue
        phase.pop("dose"); phase.pop("dose_unit")
        phase["component_doses"] = [dict(E, inn="substance A", dose=10, dose_unit="mg"),
                                    dict(E, inn="substance B", dose="0.2", dose_unit="mg")]
    return r,c,p


class ExtendedRegimenTest(unittest.TestCase):
    def test_weight_and_bsa_are_representative_only(self):
        for basis,value,dose in (("per_kg",10,1),("per_m2",2,5)):
            r,c,p=body(basis,value,dose)
            x=calculate(r,TODAY)
            self.assertEqual(x["administered_quantity"],"50")
            self.assertTrue(x["representative_only"])
            out=build_regimen_exposure(c,dict(records=[r]),[p])
            self.assertEqual(out["status"],"representative_exposure_only")
            self.assertFalse(out["derived_inputs"])
            self.assertEqual(augment_bundle(dict(records=[r]),out)["records"],[r])

    def test_explicit_cap(self):
        r,c,p=body(value=20)
        r["regimen"]["phases"][0].update(dose_cap=10000,dose_cap_unit="mcg")
        self.assertEqual(calculate(r,TODAY)["administered_quantity"],"50")

    def test_wrong_or_missing_body_measure(self):
        for patch in (dict(population_id="other"),dict(unit="m2"),dict(source_date="2027"),dict(scope_confirmed=False)):
            r,_,_=body(); r["body_measures"]["kg"].update(patch)
            with self.assertRaises(ValueError): calculate(r,TODAY)
        r,_,_=body(); r.pop("body_measures")
        with self.assertRaises(ValueError): calculate(r,TODAY)
        r,_,_=body(); r["body_measures"] = []
        with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_combination_physical_units_not_mass_sum(self):
        r,c,p=combination(); x=calculate(r,TODAY)
        self.assertEqual(x["pack_equivalents"],"6")
        self.assertEqual(x["dosage_unit"],"combination_presentation_units")
        self.assertEqual(x["administered_quantity"],"12")
        self.assertEqual(x["component_quantities"],[dict(inn="substance A",unit="mg",quantity="60"),dict(inn="substance B",unit="mcg",quantity="1200")])
        out=build_regimen_exposure(c,dict(records=[r]),[p])
        self.assertEqual(out["derived_inputs"][0]["value"],6)
        self.assertEqual(out["derived_inputs"][1]["dosage_unit"],"combination_presentation_units")
        self.assertIsNone(out["observations"][0]["price_references"][0]["manufacturer_net_price"])

    def test_mismatched_ratios_and_components(self):
        for change in (lambda r:r["regimen"]["phases"][0]["component_doses"][1].update(dose="0.1"),
                       lambda r:r["regimen"]["phases"][0]["component_doses"].pop(),
                       lambda r:r.update(inn="substance A"),
                       lambda r:r["pack"]["components"][1].update(inn="substance A"),
                       lambda r:r["pack"].update(strength_per_unit=10),
                       lambda r:r["regimen"].update(consumption_policy="discard_remainder")):
            r,_,_=combination(); change(r)
            with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_composite_name_cannot_use_scalar_pack(self):
        r,_,_=fixture(); r["inn"]="substance A + substance B"
        with self.assertRaises(ValueError): calculate(r,TODAY)

    def test_unknown_basis_and_rest_not_ignored(self):
        r,_,_=fixture(); r["regimen"]["phases"][0]["dose_basis"]="per_day"
        with self.assertRaises(ValueError): calculate(r,TODAY)
        r,_,_=fixture(); r["regimen"]["phases"][1]["component_doses"]=[]
        with self.assertRaises(ValueError): calculate(r,TODAY)

if __name__ == "__main__": unittest.main()

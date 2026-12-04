"""Synthetic tests; no actual drug doses, price or patient estimates."""
import copy
from datetime import date
import unittest
from radar.commercial.regimen_exposure import calculate, build_regimen_exposure, augment_bundle

TODAY = date(2026, 12, 4)
E = dict(status="estimate", source_date="2025-06", method="Synthetic fixture",
         source=dict(url="https://example.invalid/source", locator="fixture"))
CRITERIA = {k: "synthetic " + k for k in ("age", "subtype", "severity", "treatment_line", "contraindications")}


def fixture():
    pack = dict(E, form="synthetic vial", unit_kind="vial", presentation="fixture 5 mg, 2 vials",
                registration="fixture-registration", registry_id="fixture-price", route="synthetic route",
                strength_per_unit=5, strength_unit="mg", units_per_pack=2, presentation_verified=True)
    phases = [dict(E, kind="scheduled", days=2, interval_hours=12, dose=10, dose_unit="mg"),
              dict(E, kind="rest", days=3),
              dict(E, kind="scheduled", days=14, interval_hours=168, dose=5000, dose_unit="mcg")]
    record = dict(E, kind="regimen_pack", inn="arbitrary molecule", indication="arbitrary disease",
                  territory="RU", period="2026", population_id="fixture-pop", criteria=CRITERIA,
                  basis="single_course", clinical_scope_confirmed=True, regimen_id="fixture-regimen",
                  presentation_id="fixture-pack", pack=pack,
                  regimen=dict(E, route="synthetic route", consumption_policy="whole_unit_exact", days=19, phases=phases))
    cohort = dict(scope=dict(inn_terms=["arbitrary molecule"], indication="arbitrary disease",
                  period="2026", as_of=TODAY.isoformat(), population_id="fixture-pop",
                  metric="eligible_courses", definition_status="source_defined_preliminary"), criteria=CRITERIA)
    price = dict(role="target", kind="registered_ceiling", status="observed_not_net", inn=record["inn"],
                 presentation=pack["presentation"], registration=pack["registration"], registry_id=pack["registry_id"],
                 source_date="01.03.2026", value_rub="100.25", source=dict(url="https://example.invalid/prices",
                    sha256="a"*64, retrieved_at="2026-04-01T00:00:00Z"))
    return record, cohort, price


class RegimenExposureTest(unittest.TestCase):
    def test_loading_rest_and_maintenance(self):
        r, _, _ = fixture()
        x = calculate(r, TODAY)
        self.assertEqual(x["administrations"], 6)
        self.assertEqual(x["administered_quantity"], "50")
        self.assertEqual(x["pack_equivalents"], "5")
        self.assertEqual(x["whole_packs_for_one_exposure"], 5)

    def test_waste_and_fractional_packs(self):
        r, _, _ = fixture()
        r["regimen"]["phases"][0]["dose"] = 7
        with self.assertRaises(ValueError):
            calculate(r, TODAY)
        r["regimen"].update(consumption_policy="discard_remainder", consumption_policy_verified=True)
        x = calculate(r, TODAY)
        self.assertEqual(x["discarded_quantity"], "12")
        self.assertEqual(x["pack_equivalents"], "5")
        r["regimen"]["consumption_policy"] = "divisible_reusable"
        x = calculate(r, TODAY)
        self.assertEqual(x["pack_equivalents"], "3.8")
        self.assertEqual(x["whole_packs_for_one_exposure"], 4)

    def test_reject_unit_horizon_and_route_mismatch(self):
        for changes in (lambda r: r["regimen"]["phases"][0].update(dose_unit="IU"),
                        lambda r: r["regimen"].update(days=20),
                        lambda r: r["pack"].update(route="other route"),
                        lambda r: r["regimen"].update(consumption_policy="discard_remainder"),
                        lambda r: r.update(basis="52_week_equivalents")):
            r, _, _ = fixture(); changes(r)
            with self.assertRaises(ValueError):
                calculate(r, TODAY)

    def test_exact_ceiling_reference_not_net(self):
        r, c, p = fixture()
        out = build_regimen_exposure(c, dict(records=[r]), [p, dict(p, registration="wrong")])
        self.assertEqual(out["status"], "conditional_exposure")
        self.assertEqual(len(out["derived_inputs"]), 2)
        self.assertEqual(out["derived_inputs"][0]["value"], 5)
        refs = out["observations"][0]["price_references"]
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["cost_per_exposure_whole_packs"], "501.25")
        self.assertIsNone(refs[0]["manufacturer_net_price"])
        self.assertFalse(out["usable_in_financial_model"])

    def test_unknown_and_conflicting_regimens(self):
        r, c, p = fixture()
        other = copy.deepcopy(r); other["regimen_id"] = "different"
        out = build_regimen_exposure(c, dict(records=[r, other]), [p])
        self.assertEqual(out["status"], "conflicting_regimens")
        self.assertFalse(out["derived_inputs"])
        out = build_regimen_exposure(c, dict(records=[dict(r, population_id="other")]), [p])
        self.assertEqual(out["status"], "no_compatible_regimen")
        self.assertEqual(len(out["audit"]), 1)

    def test_missing_sources_and_invalid_numbers(self):
        for changes in (lambda r: r["regimen"]["phases"][0].pop("source"),
                        lambda r: r["pack"].update(source_date="2027"),
                        lambda r: r["pack"].update(units_per_pack=True),
                        lambda r: r["pack"].update(strength_per_unit="NaN"),
                        lambda r: r["regimen"]["phases"][0].update(administrations=3)):
            r, _, _ = fixture(); changes(r)
            with self.assertRaises(ValueError):
                calculate(r, TODAY)

    def test_foreign_exposure_requires_exact_reviewed_pack(self):
        r, c, _ = fixture()
        result = build_regimen_exposure(c, dict(records=[r]))
        ref = dict(r, kind="foreign_price_reference", comparator_inn=r["inn"],
                   exposure_source="reviewed_regimen_pack", pack_equivalence_confirmed=True)
        bundle = dict(records=[ref])
        out = augment_bundle(bundle, result)
        self.assertEqual(out["records"][0]["packs_per_exposure"], 5)
        self.assertIn("exposure_evidence", out["records"][0])
        self.assertNotIn("packs_per_exposure", ref)
        for change in (dict(comparator_inn="different"), dict(presentation_id="other"),
                       dict(pack_equivalence_confirmed=False), dict(packs_per_exposure=999)):
            out = augment_bundle(dict(records=[dict(ref, **change)]), result)
            self.assertIsNone(out["records"][0]["packs_per_exposure"])
        out = augment_bundle(bundle, dict(observations=[], derived_inputs=[]))
        self.assertIsNone(out["records"][0]["packs_per_exposure"])

    def test_annual_basis_not_annual_flow(self):
        r, c, _ = fixture()
        r["basis"] = "52_week_equivalents"
        r["regimen"].update(days=364, phases=[dict(E, kind="scheduled", days=364, interval_hours=24,
                                                dose=5, dose_unit="mg")])
        self.assertEqual(calculate(r, TODAY)["pack_equivalents"], "182")
        self.assertFalse(build_regimen_exposure(c, dict(records=[r]))["derived_inputs"])
        c["scope"]["metric"] = "eligible_prevalent_patients"
        self.assertEqual(build_regimen_exposure(c, dict(records=[r]))["derived_inputs"][0]["value"], 182)


if __name__ == "__main__":
    unittest.main()

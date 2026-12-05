"""B1 market-data path tests; real-world observations are never synthetic fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pharmaradar import commerce
from pharmaradar.packages import Store
from radar.commercial import cohort_estimate, funnel_applicability, market_reference
from radar.commercial.cohort_estimate import _official_denominator_observations
from radar.commercial.preliminary_potential import (
    build_revenue_contract, price_anchors, price_match_candidates,
)


EMA = market_reference.EMA_FORXIGA
PRESENTATION_30 = "таблетки, 10 мг, 30 шт. — блистер (30) — пачка картонная"
PRESENTATION_10 = "таблетки, 10 мг, 10 шт. — блистер (10) — пачка картонная"
PRESENTATION_5 = "таблетки, 5 мг, 30 шт. — блистер (30) — пачка картонная"


def price_item(presentation=PRESENTATION_30, *, registry_id="RU-REG-1",
               registration="ЛП-000001", presentation_match="exact_text",
               inn="дапаглифлозин", active=True, price="1000"):
    receipt = {"url": "https://example.org/minzdrav-price-register",
               "retrieved_at": "2026-12-05T00:00:00Z", "sha256": "a" * 64}
    price = {"inn": inn, "registration": registration, "registry_id": registry_id,
             "presentation": presentation, "effective_raw": "2026-12-01",
             "active_marker": active, "ceiling_rub_ex_vat": price,
             "registry_url": "https://example.org/minzdrav-price-register",
             "source": receipt}
    grls = {"inn": inn, "registration": registration, "product": "Registered product"}
    return {"query": inn, "role": "target",
            "result": {"price_rows_matched_to_grls": [
                {"price": price, "grls_match": grls, "presentation_match": presentation_match,
                 "match_basis": "exact_registration_number_and_requested_INN"}]}}


def source_market():
    return {"access_context": [], "published_scenarios": [],
            "procurement_observations": [], "archived_procurement": []}


def source(url="https://example.org/synthetic", locator="fixture"):
    return {"url": url, "locator": locator, "source_date": "2026-12-01",
            "sha256": "b" * 64, "retrieved_at": "2026-12-05T00:00:00Z"}


def fact(value, unit, status="estimate", locator="fixture"):
    return {"value": value, "unit": unit, "status": status, "country": "RU",
            "date": "2026", "source": source(locator=locator),
            "method": "Synthetic compatibility fixture; not a real market estimate."}


def cohort(indication, inn, *, eligible=1000, protocol_status="verified", nct="NCT00000001"):
    estimate = None if eligible is None else {
        **fact(eligible, "patients", locator="eligible cohort"), "low": eligible, "high": eligible,
        "formula": "Synthetic fixture only", "steps": [],
    }
    return {
        "scope": {"indication": indication, "anchor_nct": nct, "territory": "RU",
                  "period": "2026", "inn_terms": [inn]},
        "eligible_estimate": estimate,
        "eligible_patients": fact(eligible, "patients") if eligible is not None
            else {"value": None, "unit": "patients_RU", "status": "missing", "reason": "No eligible cohort fixture."},
        "protocol_applicability": {"status": protocol_status, "match_status": protocol_status,
            "source": source(locator="protocol"), "method": "Synthetic protocol matching fixture."},
        "first_missing": None if eligible is not None else "No eligible cohort fixture.",
        "disease_denominators": ([{"value": 5168374, "unit": "persons", "period": "2023",
            "territory": "RU", "source": source(locator="official denominator"),
            "method": "Registered disease total, not eligible cohort."}] if indication == "type2 diabetes" else []),
        "clinical_filter_assessment": {"applied_filters": [], "joint_prevalence": {
            "value": None, "low": None, "high": None, "status": "not_estimable"}},
        "matched_icd_codes": ["E11"] if indication == "type2 diabetes" else [],
    }


def funnel(inn, indication, presentation, registry_id, *, eligible_inputs=True, reference_only=True, pack_units=30):
    ref_scope = {"inn": inn, "indication": indication, "territory": "RU",
        "related_dossier_anchor_nct": "NCT00000001", "presentation": presentation,
        "price_registry_id": registry_id}
    pack = {**fact(364 / pack_units, "pack_equivalents_per_patient_52_weeks"),
            "reference_scope": ref_scope}
    if reference_only:
        pack["applicability"] = "reference_regimen_only"
    access = fact(0.5, "fraction_of_eligible") if eligible_inputs else {"value": None, "unit": "fraction_of_eligible", "status": "missing"}
    share = fact(0.2, "fraction_of_accessible") if eligible_inputs else {"value": None, "unit": "fraction_of_accessible", "status": "missing"}
    net = fact(800, "RUB_per_pack_manufacturer_net") if eligible_inputs else {"value": None, "unit": "RUB_per_pack_manufacturer_net", "status": "missing"}
    return {"actual": {"inputs": {"packs_per_treated_patient_year": pack},
                       "reference_scope": ref_scope},
            "scoped_market_funnel": {"basis": "52_week_equivalents",
                "inputs": {"packs_per_exposure": pack, "access_fraction": access,
                           "share_fraction": share, "net_rub_per_pack": net}}}


class B1MarketDataTests(unittest.TestCase):
    def test_dapagliflozin_e11_denominator_is_separate_from_eligible_cohort(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            bundle = commerce.bundle(store, store.home / "cache")
            row = {"indication": "Type 2 Diabetes Mellitus", "anchor_nct": "NCT00000001",
                   "indication_codes": ["E11.9"],
                   "indication_code_resolution": {"status": "resolved", "codes": ["E11.9"],
                       "source": [{"url": "https://example.org/icd", "locator": "E11"}]}}
            result = cohort_estimate.build_cohort_estimate(
                {"indication": row["indication"], "anchor_nct": row["anchor_nct"], "territory": "RU", "period": "2026"},
                ["dapagliflozin"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                row=row, bundle=bundle,
            )
        self.assertIn("E11", result["matched_icd_codes"])
        minzdrav, = [x for x in result["disease_denominators"] if x["source_provider"] == "minzdrav"]
        self.assertEqual(minzdrav["value"], 5168374)
        self.assertEqual(minzdrav["unit"], "persons")
        self.assertEqual(minzdrav["period"], "2023")
        self.assertEqual(minzdrav["territory"], "RU")
        self.assertGreaterEqual(len(result["official_statistics"]), 4)
        self.assertIsNone(result["eligible_patients"]["value"])
        self.assertEqual(result["clinical_filter_assessment"]["applied_filters"], [])
        label_filters = result["clinical_filter_assessment"]["label_filters"]
        self.assertEqual(len(label_filters), 4)
        self.assertTrue(all(x["status"] == "reference_only_not_quantified" for x in label_filters))
        self.assertTrue(all(x["source"]["url"] == EMA for x in label_filters))
        self.assertIsNone(result["clinical_filter_assessment"]["joint_prevalence"]["value"])
        self.assertFalse(minzdrav["usable_as_eligible_population"])

    def test_different_official_sources_keep_separate_population_denominators(self):
        rows = [
            {"id": "minzdrav-e11-2023", "territory": "RU", "geography_level": "national",
             "codes": ["E11"], "metric": "registered_total", "unit": "persons",
             "year": 2023, "value": 5168374, "population": "Ministry report coverage",
             "source": {"provider": "minzdrav", "url": "https://example.org/minzdrav"}},
            {"id": "diaregistry-e11-2026", "territory": "RU", "geography_level": "national",
             "codes": ["E11"], "metric": "registered_total", "unit": "persons",
             "year": 2026, "value": 5366995, "population": "89 regions",
             "source": {"provider": "diaregistry", "url": "https://sd.diaregistry.ru/content/o-proekte.html"}},
        ]
        observations = _official_denominator_observations(rows, {"period": "2026"}, [])
        self.assertEqual(len(observations), 2)
        self.assertEqual({x["source_provider"] for x in observations}, {"minzdrav", "diaregistry"})
        self.assertEqual(len({x["population_id"] for x in observations}), 2)

    def test_dapagliflozin_pack_price_and_eu_label_are_joined_without_claiming_ru_guideline(self):
        item = price_item()
        anchors = price_anchors(item, "target")
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0]["registration"], "ЛП-000001")
        references = market_reference.reference_costs("Type 2 Diabetes Mellitus", anchors)
        self.assertEqual(len(references), 1)
        self.assertEqual(references[0]["regimen_id"], "adult_10mg_daily")
        self.assertEqual(references[0]["pack_equivalents"], "12.133333")
        selected, _, decisions = funnel_applicability.assess(
            {"indication": "Type 2 Diabetes Mellitus", "anchor_nct": "NCT00000001"},
            anchors, references, source_market(), None, [], [], [], [],
        )
        pack = selected["packs_per_treated_patient_year"]
        self.assertAlmostEqual(pack["value"], 364 / 30)
        self.assertEqual(pack["reference_scope"]["regimen_source_territory"], "EU")
        self.assertIn("not a Russian guideline", pack["reference_scope"]["population"])
        self.assertTrue(any(x["decision"] == "accepted_reference" for x in decisions))

    def test_multiple_pack_variants_and_strength_mismatch_fail_closed(self):
        a = price_anchors(price_item(PRESENTATION_30, registry_id="RU-30"), "target")[0]
        b = price_anchors(price_item(PRESENTATION_10, registry_id="RU-10"), "target")[0]
        refs = [*market_reference.reference_costs("type2 diabetes", [a]),
                *market_reference.reference_costs("type2 diabetes", [b])]
        selected, _, decisions = funnel_applicability.assess(
            {"indication": "type2 diabetes", "anchor_nct": "NCT00000001"},
            [a, b], refs, source_market(), None, [], [], [], [],
        )
        self.assertNotIn("packs_per_treated_patient_year", selected)
        self.assertTrue(all(x["decision"] == "reference_only" for x in decisions if x["kind"] == "pack"))
        wrong = price_anchors(price_item(PRESENTATION_5, registry_id="RU-5"), "target")[0]
        wrong_refs = market_reference.reference_costs("type2 diabetes", [wrong])
        selected, _, decisions = funnel_applicability.assess(
            {"indication": "type2 diabetes", "anchor_nct": "NCT00000001"},
            [wrong], wrong_refs, source_market(), None, [], [], [], [],
        )
        self.assertNotIn("packs_per_treated_patient_year", selected)
        self.assertEqual(next(x for x in decisions if x["kind"] == "pack")["decision"], "rejected")

    def test_registration_or_presentation_mismatch_is_visible_but_not_a_price_anchor(self):
        item = price_item(presentation_match="not_established")
        self.assertEqual(price_anchors(item, "target"), [])
        candidate, = price_match_candidates(item, "target")
        self.assertEqual(candidate["status"], "candidate")
        self.assertIn("not an exact GRLS match", candidate["reason"])
        item = price_item()
        item["result"]["price_rows_matched_to_grls"][0]["price"]["registration"] = "ЛП-OTHER"
        self.assertEqual(price_anchors(item, "target"), [])
        self.assertEqual(price_match_candidates(item, "target"), [])

    def test_revenue_contract_full_and_partial_examples_keep_nulls_and_benchmarks(self):
        dapa_anchor = price_anchors(price_item(), "target")[0]
        dapa = build_revenue_contract(
            cohort("type2 diabetes", "дапаглифлозин"),
            funnel("дапаглифлозин", "type2 diabetes", PRESENTATION_30, "RU-REG-1"),
            [dapa_anchor],
            price_match_candidates(price_item(), "target"),
        )
        self.assertIsNone(dapa["actual_estimate"]["annual_manufacturer_revenue"]["value"])
        self.assertEqual(dapa["first_missing_link"]["field"], "packs_per_treated_patient_year")
        self.assertEqual(dapa["benchmarks"]["registered_ceiling"]["status"], "benchmark")
        self.assertEqual(dapa["benchmarks"]["matched_icd_codes"], ["E11"])
        self.assertEqual(dapa["benchmarks"]["russian_disease_denominators"][0]["value"], 5168374)
        self.assertFalse(dapa["usable_in_financial_model"])

        # A separate PAH example exercises a fully populated common contract shape.
        pah_item = price_item(PRESENTATION_30, registry_id="PAH-REG-1", inn="селексипаг")
        pah_anchor = price_anchors(pah_item, "target")[0]
        pah = build_revenue_contract(
            cohort("pulmonary arterial hypertension", "селексипаг"),
            funnel("селексипаг", "pulmonary arterial hypertension", PRESENTATION_30,
                   "PAH-REG-1", reference_only=False),
            [pah_anchor], price_match_candidates(pah_item, "target"),
        )
        self.assertIsNotNone(pah["actual_estimate"]["annual_manufacturer_revenue"]["value"])
        self.assertEqual(pah["benchmarks"]["registered_ceiling"]["status"], "benchmark")
        self.assertFalse(pah["usable_in_financial_model"])

        # No eligible cohort or exact price for atopic dermatitis: keep the partial path null.
        ad = build_revenue_contract(
            cohort("atopic dermatitis", "дупилумаб", eligible=None, protocol_status="missing"),
            {"actual": {"inputs": {}}, "scoped_market_funnel": {"basis": "52_week_equivalents", "inputs": {}}},
            [], [],
        )
        self.assertIsNone(ad["actual_estimate"]["eligible_patients"]["value"])
        self.assertIsNone(ad["actual_estimate"]["annual_manufacturer_revenue"]["value"])
        self.assertIsNone(ad["benchmarks"]["registered_ceiling"]["value"])
        self.assertEqual(ad["first_missing_link"]["field"], "eligible_patients")
        self.assertEqual(ad["benchmarks"]["russian_disease_denominators"], [])
        self.assertFalse(ad["usable_in_financial_model"])

    def test_unavailable_source_and_ambiguous_molecule_do_not_create_values(self):
        unavailable = {"query": "дапаглифлозин", "result": None, "error": "offline"}
        self.assertEqual(price_anchors(unavailable, "target"), [])
        self.assertEqual(price_match_candidates(unavailable, "target"), [])
        folder = SimpleNamespace(name="active-profile")
        store = SimpleNamespace(active=lambda: folder)
        with patch("pharmaradar.commerce.links.find", return_value=["CHEMBL1", "CHEMBL2"]):
            result = commerce.identity(store, object(), "AmbiguousMolecule",
                lambda *_args, **_kwargs: {"products": []})
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["clinical_search_terms"], [])

    def test_second_therapeutic_area_does_not_inherit_diabetes_denominator(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            bundle = commerce.bundle(store, store.home / "cache")
            row = {"indication": "Atopic dermatitis", "anchor_nct": "NCT00000002",
                   "indication_code_resolution": {"status": "source_unavailable", "codes": []}}
            result = cohort_estimate.build_cohort_estimate(
                {"indication": row["indication"], "anchor_nct": row["anchor_nct"], "territory": "RU", "period": "2026"},
                ["dupilumab"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                row=row, bundle=bundle,
            )
        self.assertEqual(result["official_statistics"], [])
        self.assertEqual(result["disease_denominators"], [])
        self.assertIsNone(result["eligible_patients"]["value"])
        self.assertFalse(result["usable_in_financial_model"])


if __name__ == "__main__":
    unittest.main()

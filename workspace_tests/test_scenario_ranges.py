"""Regression tests for the evidence hierarchy and scenario range contract."""
import json
from pathlib import Path
import unittest

from radar.commercial.scenario_ranges import (
    FIELD_UNITS,
    SCHEMA,
    build_scenario_ranges,
)


SCOPE = {
    "molecule": "ralinepag",
    "indication": "pulmonary arterial hypertension",
    "nct": "NCT03626688",
    "territory": "RU",
    "population_definition": "adult WHO group 1 PAH, functional class II-III",
    "presentation_id": "ralinepag-er-50-250-400-mcg",
    "protocol_applicability": {"status": "verified", "missing_criteria": [], "mismatches": []},
}


def _fact(value, unit, *, status="estimate", scope_match="exact", source=None,
          source_date="2026-12-05", method="Scoped source observation.", **extra):
    result = {
        "value": value,
        "unit": unit,
        "status": status,
        "scope_match": scope_match,
        "source": source or {"url": "https://example.org/source", "locator": "fixture:1"},
        "source_date": source_date,
        "method": method,
    }
    result.update(extra)
    return result


class ScenarioRangeTests(unittest.TestCase):
    def test_contract_always_returns_three_scenarios_and_all_units(self):
        result = build_scenario_ranges(SCOPE, {}, as_of="2026-12-06")
        self.assertEqual(result["schema"], SCHEMA)
        self.assertEqual(result["readiness"]["scenario_count"], 3)
        self.assertEqual(set(result["scenarios"]), {"pessimistic", "base", "optimistic"})
        for scenario in result["scenarios"].values():
            self.assertEqual(set(scenario["inputs"]), set(FIELD_UNITS))
        self.assertIsNone(result["scenarios"]["base"]["inputs"]["eligible_patients"]["value"])

    def test_direct_range_wins_and_factual_record_is_not_mutated(self):
        fact = _fact(
            None, "patients_RU", low=1200, high=1800, status="estimate",
            assumption="Verified protocol-matched Russian estimate interval.",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "population_definition": "adult WHO group 1 PAH, functional class II-III"},
        )
        original = dict(fact)
        result = build_scenario_ranges(
            SCOPE, {"eligible_patients": fact}, as_of="2026-12-06"
        )
        item = result["input_ranges"]["eligible_patients"]
        self.assertEqual((item["low"], item["base"], item["high"]), (1200, 1500, 1800))
        self.assertEqual(item["provenance_tier"], "direct")
        self.assertEqual(item["confidence"], "medium")
        self.assertEqual(fact, original)
        self.assertEqual(result["scenarios"]["pessimistic"]["inputs"]["eligible_patients"]["value"], 1200)
        self.assertEqual(result["scenarios"]["base"]["inputs"]["eligible_patients"]["original_status"], "estimate")
        self.assertEqual(result["scenarios"]["optimistic"]["inputs"]["eligible_patients"]["value"], 1800)

    def test_direct_exact_point_is_held_constant_and_source_date_survives(self):
        fact = _fact(
            0.62, "fraction_of_eligible", status="verified",
            assumption="Observed access transition for the exact target population.",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "population_definition": "adult WHO group 1 PAH, functional class II-III"},
        )
        result = build_scenario_ranges(SCOPE, {"access_fraction": fact})
        item = result["input_ranges"]["access_fraction"]
        self.assertEqual((item["low"], item["base"], item["high"]), (0.62, 0.62, 0.62))
        self.assertEqual(item["confidence"], "high")
        self.assertEqual(item["source_date"], "2026-12-05")

    def test_direct_evidence_has_priority_over_analogue_and_benchmark(self):
        direct = _fact(
            0.41, "fraction_of_eligible", status="verified",
            assumption="Exact target RU access observation.",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "population_definition": "adult WHO group 1 PAH, functional class II-III"},
        )
        analogue = _fact(
            0.69, "fraction_of_eligible", status="reference_only",
            scope_match="same_indication",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension"},
        )
        benchmark = _fact(
            None, "fraction_of_eligible", status="benchmark", scope_match="broad",
            low=0.1, high=0.9,
        )
        result = build_scenario_ranges(
            SCOPE, {"access_fraction": direct},
            analog_inputs={"access_fraction": [analogue]},
            benchmark_inputs={"access_fraction": [benchmark]},
        )
        self.assertEqual(result["input_ranges"]["access_fraction"]["provenance_tier"], "direct")
        self.assertEqual(result["input_ranges"]["access_fraction"]["base"], 0.41)

    def test_comparable_analogue_is_used_only_after_direct_is_missing(self):
        analogue = _fact(
            0.699, "fraction_of_eligible", status="reference_only",
            scope_match="same_indication",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension"},
            method="Russian PAH registry: patients receiving any PAH-specific therapy.",
            source={"url": "https://pubmed.ncbi.nlm.nih.gov/31090367/", "locator": "abstract"},
            source_date="2019-01-01",
        )
        result = build_scenario_ranges(
            SCOPE, {"access_fraction": {"value": None, "unit": "fraction_of_eligible"}},
            analog_inputs={"access_fraction": [analogue]},
        )
        item = result["input_ranges"]["access_fraction"]
        self.assertEqual(item["provenance_tier"], "analog")
        self.assertEqual(item["original_status"], "reference_only")
        self.assertEqual(item["source_statuses"], ["reference_only"])
        self.assertEqual(item["confidence"], "low")
        self.assertLess(item["low"], 0.699)
        self.assertEqual(item["base"], 0.699)
        self.assertGreater(item["high"], 0.699)
        self.assertEqual(result["scenarios"]["pessimistic"]["inputs"]["access_fraction"]["value"], item["low"])

    def test_sourced_broad_benchmark_is_third_tier_and_low_confidence(self):
        benchmark = _fact(
            None, "fraction_of_accessible", status="benchmark",
            scope_match="broad", low=0.02, high=0.35,
            method="Broad published benchmark interval; not indication-specific.",
            source={"url": "https://example.org/industry-benchmark", "locator": "table-2"},
        )
        result = build_scenario_ranges(
            SCOPE, {},
            benchmark_inputs={"share_fraction": [benchmark]},
        )
        item = result["input_ranges"]["share_fraction"]
        self.assertEqual(item["provenance_tier"], "benchmark")
        self.assertEqual((item["low"], item["base"], item["high"]), (0.02, 0.185, 0.35))
        self.assertEqual(item["confidence"], "low")

    def test_stress_fallback_is_not_mislabeled_as_industry_benchmark(self):
        stress = {
            "low": 0.10, "base": 0.35, "high": 0.70,
            "unit": "fraction_of_eligible", "status": "scenario_range",
            "method": "Explicit broad stress coordinates for sensitivity only.",
            "assumption": "Not a measured Russian access rate or industry benchmark.",
        }
        result = build_scenario_ranges(
            SCOPE, {}, stress_inputs={"access_fraction": stress}
        )
        item = result["input_ranges"]["access_fraction"]
        self.assertEqual(item["provenance_tier"], "stress")
        self.assertEqual(item["confidence"], "very_low")
        self.assertEqual(item["status"], "scenario_range")

    def test_adverse_scenario_reverses_costs_but_not_volume_drivers(self):
        stress = {
            "low": 50_000_000, "base": 120_000_000, "high": 300_000_000,
            "unit": "RUB_total", "status": "scenario_range",
            "method": "Explicit development-cost stress coordinates.",
            "assumption": "Stress only; no route budget or industry cost estimate.",
        }
        result = build_scenario_ranges(
            SCOPE, {},
            stress_inputs={"development.clinical_development": stress},
        )
        values = {
            name: result["scenarios"][name]["inputs"]["development.clinical_development"]["value"]
            for name in ("pessimistic", "base", "optimistic")
        }
        self.assertEqual(values, {
            "pessimistic": 300_000_000,
            "base": 120_000_000,
            "optimistic": 50_000_000,
        })

    def test_wrong_unit_and_wrong_scope_are_rejected(self):
        wrong_unit = _fact(0.5, "fraction", scope_match="exact")
        wrong_scope = _fact(
            0.5, "fraction_of_eligible", scope_match="same_indication",
            scope={"territory": "DE", "indication": "pulmonary arterial hypertension"},
        )
        result = build_scenario_ranges(
            SCOPE, {"access_fraction": wrong_unit},
            analog_inputs={"access_fraction": [wrong_scope]},
        )
        self.assertEqual(result["input_ranges"]["access_fraction"]["status"], "missing")


    def test_cohort_direct_requires_matching_population_but_not_trial_nct(self):
        fact = _fact(
            1500, "patients_RU", status="verified",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "population_definition": "adult WHO group 1 PAH, functional class II-III"},
        )
        result = build_scenario_ranges(SCOPE, {"eligible_patients": fact})
        self.assertEqual(result["input_ranges"]["eligible_patients"]["provenance_tier"], "direct")
        self.assertEqual(result["input_ranges"]["eligible_patients"]["base"], 1500)

    def test_trial_specific_duration_requires_exact_nct(self):
        duration = _fact(
            12, "months_per_patient_course", status="verified",
            metric="treatment_duration", evidence_basis="trial",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "ralinepag", "nct": "NCT00000000"},
        )
        result = build_scenario_ranges(SCOPE, {"duration_months": duration})
        self.assertEqual(result["input_ranges"]["duration_months"]["status"], "missing")

    def test_trial_specific_pack_coefficient_requires_exact_nct_and_presentation(self):
        coefficient = _fact(
            12, "pack_equivalents_per_patient_52_weeks", status="verified",
            metric="trial_regimen", evidence_basis="trial",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "ralinepag", "nct": "NCT00000000",
                   "presentation_id": "ralinepag-er-50-250-400-mcg"},
        )
        result = build_scenario_ranges(SCOPE, {"packs_per_treated_patient_year": coefficient})
        self.assertEqual(result["input_ranges"]["packs_per_treated_patient_year"]["status"], "missing")

    def test_direct_net_price_requires_exact_molecule_and_presentation(self):
        price = _fact(
            125000, "RUB_per_pack_manufacturer_net", status="verified",
            price_basis="manufacturer_net",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "ralinepag", "presentation_id": "ralinepag-er-50-250-400-mcg"},
        )
        result = build_scenario_ranges(SCOPE, {"manufacturer_net_rub_per_pack": price})
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["provenance_tier"], "direct")
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["base"], 125000)


    def test_sourced_ralinepag_fixture_keeps_russian_context_and_access_analogue_distinct(self):
        path = Path(__file__).resolve().with_name("scenario_range_examples.json")
        fixture = json.loads(path.read_text(encoding="utf-8"))
        case = fixture["examples"]["ralinepag_pah"]
        result = build_scenario_ranges(
            case["scope"], case["direct_inputs"],
            analog_inputs=case["analog_inputs"],
            benchmark_inputs=case["benchmark_inputs"],
            stress_inputs=case["stress_inputs"],
            route_conditions=case["route_conditions"],
            as_of=fixture["as_of"],
        )
        self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["access_fraction"]["provenance_tier"], "analog")
        self.assertEqual(result["input_ranges"]["access_fraction"]["base"], 0.699)
        self.assertEqual(result["input_ranges"]["share_fraction"]["provenance_tier"], "stress")
        self.assertEqual(result["input_ranges"]["duration_months"]["provenance_tier"], "stress")
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["comparator_annual_cost_rub"]["provenance_tier"], "analog")
        self.assertEqual(result["input_ranges"]["comparator_annual_cost_rub"]["base"], 1323770.57)
        self.assertEqual(result["input_ranges"]["comparator_annual_cost_rub"]["confidence"], "low")
        self.assertEqual(
            result["scenarios"]["pessimistic"]["inputs"]["access_fraction"]["value"],
            result["input_ranges"]["access_fraction"]["low"],
        )
        self.assertEqual(
            result["scenarios"]["pessimistic"]["inputs"]["comparator_annual_cost_rub"]["value"],
            result["input_ranges"]["comparator_annual_cost_rub"]["high"],
        )
        self.assertEqual(
            result["scenarios"]["pessimistic"]["inputs"]["development.clinical_development"]["value"],
            300000000,
        )
        self.assertEqual(result["input_ranges"]["development.clinical_development"]["provenance_tier"], "stress")
        self.assertEqual(case["context_inputs"]["russian_cohort_context"]["value"], 740)
        self.assertEqual(result["route_conditions"]["localization"]["feasibility"]["status"], "unverified")

    def test_sourced_dupilumab_fixture_rejects_all_age_prevalence_trial_period_and_rejected_price(self):
        path = Path(__file__).resolve().with_name("scenario_range_examples.json")
        fixture = json.loads(path.read_text(encoding="utf-8"))
        case = fixture["examples"]["dupilumab_atopic_dermatitis"]
        result = build_scenario_ranges(
            case["scope"], case["direct_inputs"],
            analog_inputs=case["analog_inputs"],
            benchmark_inputs=case["benchmark_inputs"],
            stress_inputs=case["stress_inputs"],
            route_conditions=case["route_conditions"],
            as_of=fixture["as_of"],
        )
        self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["duration_months"]["provenance_tier"], "stress")
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["access_fraction"]["provenance_tier"], "stress")
        self.assertEqual(result["input_ranges"]["share_fraction"]["provenance_tier"], "stress")
        self.assertEqual(result["scenarios"]["pessimistic"]["inputs"]["duration_months"]["value"], 6)
        self.assertEqual(result["scenarios"]["optimistic"]["inputs"]["duration_months"]["value"], 24)
        self.assertEqual(
            result["scenarios"]["pessimistic"]["inputs"]["licensing.license_upfront"]["value"],
            200000000,
        )
        self.assertEqual(case["context_inputs"]["russian_disease_prevalence"]["value"], 384.7)
        self.assertEqual(case["context_inputs"]["trial"]["duration_weeks"], 16)
        self.assertEqual(case["context_inputs"]["price_request"]["status"], "rejected")
        self.assertEqual(result["route_conditions"]["licensing"]["feasibility"]["status"], "unverified")

    def test_unverified_protocol_blocks_cohort_even_if_numeric_direct_fact_exists(self):
        scope = dict(SCOPE, protocol_applicability={"status": "partial", "missing_criteria": ["age"]})
        result = build_scenario_ranges(
            scope,
            {"eligible_patients": _fact(1500, "patients_RU", status="verified")},
        )
        self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertIn("protocol", result["input_ranges"]["eligible_patients"]["missing_reason"].casefold())


    def test_direct_cohort_rejects_missing_or_mismatched_population_definition(self):
        for population_definition in (None, "all PAH registry patients"):
            scope = {
                "territory": "RU",
                "indication": "pulmonary arterial hypertension",
            }
            if population_definition:
                scope["population_definition"] = population_definition
            fact = _fact(
                1500, "patients_RU", status="verified", scope=scope,
            )
            result = build_scenario_ranges(SCOPE, {"eligible_patients": fact})
            self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")

    def test_trial_specific_duration_accepts_exact_nct(self):
        duration = _fact(
            12, "months_per_patient_course", status="verified",
            metric="treatment_duration", evidence_basis="trial",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "ralinepag", "nct": "NCT03626688"},
        )
        result = build_scenario_ranges(SCOPE, {"duration_months": duration})
        self.assertEqual(result["input_ranges"]["duration_months"]["provenance_tier"], "direct")
        self.assertEqual(result["input_ranges"]["duration_months"]["base"], 12)

    def test_trial_specific_pack_coefficient_accepts_exact_nct_and_presentation(self):
        coefficient = _fact(
            12, "pack_equivalents_per_patient_52_weeks", status="verified",
            metric="trial_regimen", evidence_basis="trial",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "ralinepag", "nct": "NCT03626688",
                   "presentation_id": "ralinepag-er-50-250-400-mcg"},
        )
        result = build_scenario_ranges(SCOPE, {"packs_per_treated_patient_year": coefficient})
        self.assertEqual(result["input_ranges"]["packs_per_treated_patient_year"]["provenance_tier"], "direct")
        self.assertEqual(result["input_ranges"]["packs_per_treated_patient_year"]["base"], 12)

    def test_trial_follow_up_is_not_accepted_as_treatment_duration(self):
        duration = _fact(
            36, "months_per_patient_course", status="verified",
            metric="study_follow_up",
        )
        result = build_scenario_ranges(SCOPE, {"duration_months": duration})
        self.assertEqual(result["input_ranges"]["duration_months"]["status"], "missing")

    def test_net_price_requires_exact_manufacturer_net_basis(self):
        ceiling = _fact(
            100000, "RUB_per_pack_manufacturer_net", status="benchmark",
            price_basis="registered_ceiling",
        )
        result = build_scenario_ranges(
            SCOPE, {"manufacturer_net_rub_per_pack": ceiling}
        )
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")


    def test_explicit_analogue_marker_cannot_be_promoted_from_direct_input(self):
        analogue = _fact(
            0.699, "fraction_of_eligible", status="reference_only",
            scope_match="same_indication",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension"},
        )
        result = build_scenario_ranges(SCOPE, {"access_fraction": analogue})
        self.assertEqual(result["input_ranges"]["access_fraction"]["status"], "missing")

    def test_wrong_molecule_or_presentation_cannot_supply_direct_net_price(self):
        price = _fact(
            125000, "RUB_per_pack_manufacturer_net", status="verified",
            price_basis="manufacturer_net",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension",
                   "molecule": "selexipag", "presentation_id": "selexipag-200-mcg-N60"},
        )
        result = build_scenario_ranges(SCOPE, {"manufacturer_net_rub_per_pack": price})
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")

    def test_route_rights_and_manufacturing_are_separate_conditions(self):
        result = build_scenario_ranges(
            SCOPE, {},
            route_conditions={
                "localization": {
                    "rights": {"status": "verified", "source": {"url": "https://example.org/rights"},
                               "method": "Dated title review.", "reviewer": "QA", "reviewed_at": "2026-12-06"},
                }
            },
        )
        localization = result["route_conditions"]["localization"]
        self.assertEqual(localization["feasibility"]["status"], "unverified")
        self.assertEqual(localization["feasibility"]["rights"]["status"], "verified")
        self.assertEqual(localization["feasibility"]["production_capability"]["status"], "unverified")
        self.assertFalse(localization["feasibility"]["automatic_selection"])

    def test_route_costs_have_units_and_missing_reasons(self):
        result = build_scenario_ranges(SCOPE, {})
        cost = result["route_conditions"]["development"]["costs"]["clinical_development"]
        self.assertEqual(cost["unit"], "RUB_total")
        self.assertEqual(cost["status"], "missing")
        self.assertTrue(cost["missing_reason"])

    def test_ralinepag_sparse_ru_case_keeps_registry_context_out_of_eligible_cohort(self):
        scope = dict(SCOPE, protocol_applicability={
            "status": "partial", "missing_criteria": ["national_denominator", "target_functional_class"],
        })
        access_analogue = _fact(
            0.699, "fraction_of_eligible", status="reference_only",
            scope_match="same_indication",
            scope={"territory": "RU", "indication": "pulmonary arterial hypertension"},
            method="2012-2017 PAH registry: any PAH-specific therapy among registry patients.",
            source={"url": "https://pubmed.ncbi.nlm.nih.gov/31090367/"},
            source_date="2019-01-01",
        )
        result = build_scenario_ranges(
            scope, {},
            analog_inputs={"access_fraction": [access_analogue]},
        )
        self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["access_fraction"]["provenance_tier"], "analog")
        self.assertEqual(result["input_ranges"]["share_fraction"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["duration_months"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")
        self.assertEqual(result["route_conditions"]["localization"]["feasibility"]["status"], "unverified")

    def test_dupilumab_all_age_prevalence_and_rejected_price_do_not_become_finance_inputs(self):
        scope = {
            "molecule": "dupilumab",
            "indication": "atopic dermatitis",
            "nct": "NCT02755649",
            "territory": "RU",
            "protocol_applicability": {"status": "partial", "missing_criteria": ["adult severity denominator"]},
        }
        all_age_prevalence = _fact(
            384.7, "cases_per_100000_population", status="estimate",
            method="Recorded all-age AD cases per 100000 population in 2022.",
            source={"url": "https://base.garant.ru/410443713/"},
            source_date="2024-06-27",
            metric="all_age_prevalence_per_100000",
        )
        rejected_price = _fact(
            71597.65, "RUB_per_pack_manufacturer_net", status="benchmark",
            method="Requested ceiling in FAS decision; request rejected.",
            source={"url": "https://base.garant.ru/483676867/"},
            source_date="2026-10-19",
            price_basis="rejected_requested_ceiling",
        )
        result = build_scenario_ranges(
            scope,
            {
                "eligible_patients": all_age_prevalence,
                "manufacturer_net_rub_per_pack": rejected_price,
            },
        )
        self.assertEqual(result["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")
        self.assertEqual(result["input_ranges"]["access_fraction"]["status"], "missing")


if __name__ == "__main__":
    unittest.main()

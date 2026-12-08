"""Auto-finance intake, approval-gate and existing XLSX/route-engine acceptance."""
from copy import deepcopy
from io import BytesIO
import unittest

from openpyxl import load_workbook

from radar.commercial.auto_finance import (
    _scenario_range_stress_inputs,
    attach_auto_finance_intake,
    build_auto_finance_intake,
)
from radar.commercial.demo_finance import build_demo_package
from radar.commercial.dossier import (
    build_route_comparison,
    candidate_approval_digest,
)
from radar.commercial.xlsx_export import render


INDICATION = "atopic dermatitis"
NCT = "NCT01859988"


def _evidence(value, unit, status="estimate", assumption=None):
    item = {
        "value": value,
        "unit": unit,
        "status": status,
        "source": {"url": "https://example.org/source/dupilumab-ad", "locator": "fixture:1"},
        "source_date": "2026-10-01",
        "method": "Explicitly scoped fixture observation; not a live source claim.",
    }
    if assumption:
        item["assumption"] = assumption
    return item


def _missing(unit, reason):
    return {"value": None, "unit": unit, "status": "missing", "reason": reason}


def _draft(*, cohort=True, scope_territory="RU", scenarios=True, price=True):
    scenario_values = {
        "pessimistic": (800, 0.25, 0.10, 12, 500, 120000),
        "base": (1000, 0.50, 0.20, 12, 700, 840000),
        "optimistic": (1200, 0.75, 0.30, 12, 900, 2916000),
    }
    revenue_scenarios = []
    for name, values in scenario_values.items():
        eligible, access, share, packs, net, revenue = values
        if not scenarios:
            inputs = {
                "eligible_patients": _missing("patients_RU", "No current RU eligible cohort."),
                "access_fraction": _missing("fraction_of_eligible", "No scoped access."),
                "share_fraction": _missing("fraction_of_accessible", "No scoped share."),
                "packs_per_treated_patient_year": _missing("pack_equivalents_per_patient_52_weeks", "No regimen."),
                "net_rub_per_pack": _missing("RUB_per_pack_manufacturer_net", "No price."),
            }
            revenue_fact = _missing("RUB_per_52_week_equivalent_year", "Scenario inputs missing.")
            blocked = list(inputs)
        else:
            inputs = {
                "eligible_patients": _evidence(eligible, "patients_RU", "scenario", "Low/base/high eligible-cohort sensitivity."),
                "access_fraction": _evidence(access, "fraction_of_eligible", "scenario", "Explicit access sensitivity."),
                "share_fraction": _evidence(share, "fraction_of_accessible", "scenario", "Explicit prescribing-share sensitivity."),
                "packs_per_treated_patient_year": _evidence(packs, "pack_equivalents_per_patient_52_weeks", "scenario", "Exact-pack coefficient held constant."),
                "net_rub_per_pack": _evidence(net if price else None, "RUB_per_pack_manufacturer_net", "scenario" if price else "missing",
                    "Scenario realization from a registered-ceiling benchmark; not observed net." if price else None),
            }
            revenue_fact = _evidence(revenue if price else None, "RUB_per_52_week_equivalent_year", "scenario" if price else "missing",
                "Illustrative 52-week revenue sensitivity; not NPV." if price else None)
            blocked = [] if price else ["net_rub_per_pack"]
        revenue_scenarios.append({
            "scenario_id": name,
            "inputs": inputs,
            "manufacturer_revenue": revenue_fact,
            "blocked_by": blocked,
            "first_blocked_stage": blocked[0] if blocked else None,
            "assumptions": {"price": "50% / 70% / 90% of a reference ceiling; scenario only."},
            "usable_in_financial_model": False,
        })

    cohort_scope = {
        "indication": INDICATION,
        "territory": scope_territory,
        "period": "2026",
        "population_id": "RU_AD_ADULT_SEVERE_2026",
        "metric": "eligible_prevalent_patients",
        "unit": "patients_RU",
        "age": "adults",
        "stage": "moderate_to_severe",
        "line": "after_topical_therapy",
    }
    cohort_estimate = {
        "status": "verified" if cohort and scope_territory == "RU" else "historical_scenario_only",
        "scope": cohort_scope,
        "protocol_applicability": {
            "status": "verified" if cohort and scope_territory == "RU" else "not_verified",
            "missing_criteria": [] if cohort and scope_territory == "RU" else ["severity", "treatment_line"],
            "mismatches": [],
        },
        "eligible_estimate": (
            _evidence(1000, "patients_RU") if cohort and scope_territory == "RU"
            else _missing("patients_RU", "No current source-defined eligible RU cohort matched to trial criteria.")
        ),
        "population_reference_observations": [{
            "metric": "registered_prevalence",
            "value": 131.4,
            "unit": "cases_per_100000",
            "age": "adults_18_plus",
            "period": "2023",
            "territory": "RU",
            "status": "reference_only",
            "source": {"url": "https://example.org/l20-statistics", "locator": "figure-23"},
            "source_date": "2024",
            "method": "Published national rate per 100,000; not an eligible patient count.",
        }],
    }
    actual = {
        "eligible_patients": _evidence(1000, "patients_RU") if cohort and scope_territory == "RU"
            else _missing("patients_RU", "No current source-defined eligible RU cohort."),
        "access_fraction": _evidence(0.50, "fraction_of_eligible") if cohort and scope_territory == "RU"
            else _missing("fraction_of_eligible", "No scoped access."),
        "share_fraction": _evidence(0.20, "fraction_of_accessible") if cohort and scope_territory == "RU"
            else _missing("fraction_of_accessible", "No scoped share."),
        "packs_per_treated_patient_year": _evidence(12, "pack_equivalents_per_patient_52_weeks")
            if cohort and scope_territory == "RU"
            else _missing("pack_equivalents_per_patient_52_weeks", "No exact regimen."),
        "manufacturer_net_rub_per_pack": _missing("RUB_per_pack_manufacturer_net",
            "No observed manufacturer-net price for the exact presentation."),
    }
    if not price:
        registered_ceiling = _missing("RUB_per_registered_pack_ex_vat", "No exact target registered pack.")
    else:
        registered_ceiling = _evidence(1000, "RUB_per_registered_pack_ex_vat", "benchmark")
    contract = {
        "schema": "pharmaradar.commercial.dossier_contract.v1",
        "scope": {"indication": INDICATION, "territory": "RU", "period": "2026"},
        "actual_estimate": actual,
        "benchmarks": {"registered_ceiling": registered_ceiling},
        "scenario_assumptions": {"price_basis": "Hypothetical 50% / 70% / 90% of exact registered ceiling; not observed net."},
        "revenue_scenarios": revenue_scenarios,
    }
    foreign = {
        "status": "reference_only",
        "observations": [{
            "comparator_inn": "comparator biologic",
            "country": "DE",
            "price_tier": "ex_factory",
            "rub_per_comparable_exposure": {
                "value": 150000, "unit": "RUB_per_comparable_exposure",
                "status": "reference_only",
                "source": [{"url": "https://example.org/foreign-price", "locator": "fixture:2"}],
                "source_date": ["2026-09-01", "2026-09-01"],
                "method": "Foreign pack price × explicit dated FX × comparable exposure.",
            },
        }],
    }
    source_market = {
        "ad_payer_price_ranges": [{
            "scope": "accepted_or_paid",
            "status": "reference_payer_cost_range",
            "low_rub": 110000,
            "high_rub": 210000,
            "method": "Buyer contract price per ml × 52 ml annual reference exposure.",
            "limitations": "Payer price, indication mix unknown; not manufacturer net.",
            "observations": [],
        }]
    }
    potential = {
        "revenue_contract": contract,
        "source_market_evidence": source_market,
        "indication_funnel": {
            "cohort_estimate": cohort_estimate,
            "scoped_market_funnel": {
                "status": "conditional_estimate" if cohort else "partial",
                "basis": "52_week_equivalents",
            },
            "foreign_price_references": foreign,
            "prices": {"comparator": {"observations": [{"comparator_inn": "Russian analog", "status": "reference_only"}]}},
            "regimen_exposure": {"status": "review_required", "usable_in_financial_model": False},
        },
    }
    return {
        "schema": "pharmaradar.commercial.molecule_dossier.v1",
        "status": "preliminary_not_approved",
        "selection_source": "user_query",
        "molecule": "Dupilumab",
        "indication_dossiers": [{
            "indication": INDICATION,
            "anchor_nct": NCT,
            "preliminary_potential": potential,
        }],
    }


def _packet():
    return {
        "schema_version": 1,
        "candidate": {
            "nct": NCT,
            "molecule_id": "dupilumab",
            "label": "Dupilumab",
            "indication": INDICATION,
            "identity_review": {"status": "pending"},
            "review": {"status": "pending"},
            "research_context": {"source": "direct_review"},
        },
        "review_packet": {"status": "pending_human_review"},
    }


class AutoFinanceIntakeTest(unittest.TestCase):
    def test_dupilumab_held_out_case_keeps_eligible_cohort_and_npv_null(self):
        # Non-demo held-out molecule/indication; historical or payer references
        # are not promoted to a current eligible cohort or manufacturer net.
        intake = build_auto_finance_intake(
            _draft(cohort=False, scenarios=False, price=False),
            INDICATION, NCT, as_of="2026-12-05",
        )
        self.assertEqual(intake["scope"]["molecule"], "Dupilumab")
        self.assertEqual(intake["scope"]["indication"], INDICATION)
        self.assertEqual(intake["source_inputs"]["eligible_patients"]["value"], None)
        self.assertEqual(intake["population_context"]["reference_observations"][0]["value"], 131.4)
        self.assertEqual(intake["population_context"]["reference_observations"][0]["status"], "reference_only")
        self.assertEqual(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"], None)
        self.assertEqual(intake["price_context"]["manufacturer_net_price_range"]["low"], None)
        self.assertEqual(intake["price_context"]["russian_payer_reference_bands"][0]["status"], "reference_only")
        self.assertEqual(intake["price_context"]["foreign_comparator_reference_band"]["status"], "reference_only")
        self.assertEqual(intake["financial_readiness"]["status"], "blocked")
        self.assertFalse(intake["financial_readiness"]["can_calculate_npv"])
        self.assertIsNone(intake["npv"]["expected_npv"])
        self.assertIsNone(intake["npv"]["probability_positive_npv"])
        self.assertIsNone(intake["no_project_baseline"]["expected_npv"])
        self.assertIsNone(intake["decision"]["first_route_to_study"])
        self.assertEqual(intake["decision"]["action"], "defer_until_ru_eligible_cohort_and_protocol_match")
        self.assertIsNone(intake["multi_year_forecast"]["suggested_demand_kind"])
        self.assertIsNone(intake["scenarios"]["base"]["patient_forecast_input_suggestions"]["inputs"]["existing_eligible"]["value"])

    def test_three_scenario_inputs_and_price_range_keep_scenario_status(self):
        intake = build_auto_finance_intake(_draft(), INDICATION, NCT, as_of="2026-12-05")
        self.assertEqual(intake["status"], "scenario_ready_for_review")
        self.assertEqual(intake["financial_readiness"]["scenario_revenue_count"], 3)
        self.assertFalse(intake["financial_readiness"]["scenario_revenue_is_npv"])
        self.assertEqual(
            [intake["scenarios"][name]["manufacturer_revenue"]["value"] for name in
             ("pessimistic", "base", "optimistic")],
            [120000, 840000, 2916000],
        )
        price = intake["price_context"]["manufacturer_net_price_range"]
        self.assertEqual(price["status"], "scenario_only")
        self.assertEqual((price["low"], price["base"], price["high"]), (500, 700, 900))
        self.assertIsNone(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"])
        self.assertEqual(intake["npv"]["status"], "not_calculated")
        self.assertEqual(intake["multi_year_forecast"]["suggested_demand_kind"], "chronic")
        base_inputs = intake["scenarios"]["base"]["patient_forecast_input_suggestions"]["inputs"]
        self.assertEqual(base_inputs["units_per_month"]["value"], 1)
        self.assertEqual(base_inputs["existing_eligible"]["value"], 1000)
        self.assertIsNone(base_inputs["new_eligible_annual"]["value"])
        self.assertIsNone(base_inputs["duration_months"]["value"])

    def test_incompatible_geography_does_not_promote_a_cohort(self):
        intake = build_auto_finance_intake(
            _draft(cohort=True, scope_territory="DE"),
            INDICATION, NCT, as_of="2026-12-05",
        )
        self.assertIsNone(intake["source_inputs"]["eligible_patients"]["value"])
        self.assertIn("cohort_scope_RU_indication", intake["financial_readiness"]["missing_inputs"])
        self.assertFalse(intake["financial_readiness"]["can_calculate_npv"])

    def test_revenue_contract_indication_scope_is_case_insensitive_but_not_cross_indication(self):
        draft = _draft()
        contract = draft["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]
        contract["scope"]["indication"] = INDICATION.upper()
        intake = build_auto_finance_intake(draft, INDICATION, NCT, as_of="2026-12-05")
        self.assertEqual(intake["scope"]["indication"], INDICATION)
        self.assertEqual(intake["scope"]["contract_scope"]["indication"], INDICATION.upper())

        contract["scope"]["indication"] = "Unrelated indication"
        with self.assertRaisesRegex(ValueError, "Revenue contract indication does not match"):
            build_auto_finance_intake(draft, INDICATION, NCT, as_of="2026-12-05")

    def test_pah_abbreviation_matches_expanded_revenue_contract_indication(self):
        draft = _draft()
        row = draft["indication_dossiers"][0]
        row["indication"] = "PAH"
        row["preliminary_potential"]["indication_funnel"]["cohort_estimate"]["scope"]["indication"] = "PAH"
        row["preliminary_potential"]["revenue_contract"]["scope"]["indication"] = "pulmonary arterial hypertension"
        intake = build_auto_finance_intake(draft, "PAH", NCT, as_of="2026-12-08")
        self.assertEqual(intake["scope"]["indication"], "PAH")
        self.assertEqual(intake["scope"]["contract_scope"]["indication"], "pulmonary arterial hypertension")

    def test_scenario_range_contract_is_attached_without_promoting_facts(self):
        draft = _draft()
        actual_before = deepcopy(
            draft["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]["actual_estimate"]
        )
        intake = build_auto_finance_intake(draft, INDICATION, NCT, as_of="2026-12-05")
        ranges = intake["scenario_ranges"]
        self.assertEqual(ranges["schema"], "pharmaradar.commercial.scenario_ranges.v1")
        self.assertEqual(ranges["readiness"]["scenario_count"], 3)
        self.assertTrue(ranges["readiness"]["can_calculate_npv"])
        self.assertEqual(ranges["readiness"]["status"], "conditional_scenario_ready")
        self.assertFalse(intake["financial_readiness"]["can_calculate_npv"])
        self.assertEqual(ranges["input_ranges"]["access_fraction"]["provenance_tier"], "stress")
        self.assertEqual(
            (ranges["input_ranges"]["access_fraction"]["low"],
             ranges["input_ranges"]["access_fraction"]["base"],
             ranges["input_ranges"]["access_fraction"]["high"]),
            (0.25, 0.50, 0.75),
        )
        self.assertEqual(ranges["input_ranges"]["eligible_patients"]["provenance_tier"], "direct")
        self.assertEqual(ranges["input_ranges"]["eligible_patients"]["original_status"], "estimate")
        self.assertEqual(ranges["input_ranges"]["eligible_patients"]["confidence"], "medium")
        self.assertNotIn("eligible_patients", ranges["readiness"]["missing_inputs"])
        self.assertEqual(ranges["route_conditions"]["localization"]["feasibility"]["status"], "unverified")
        self.assertEqual(
            draft["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]["actual_estimate"],
            actual_before,
        )
        self.assertEqual(intake["source_inputs"]["eligible_patients"]["value"], 1000)
        self.assertIsNone(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"])

    def test_sparse_protocol_keeps_cohort_missing_in_scenario_range_helper(self):
        intake = build_auto_finance_intake(
            _draft(cohort=False, scenarios=False, price=False),
            INDICATION, NCT, as_of="2026-12-05",
        )
        cohort = intake["scenario_ranges"]["input_ranges"]["eligible_patients"]
        self.assertEqual(cohort["status"], "scenario_range")
        self.assertEqual(cohort["provenance_tier"], "stress")
        self.assertEqual(cohort["confidence"], "very_low")
        self.assertNotIn("eligible_patients", intake["scenario_ranges"]["readiness"]["missing_inputs"])
        self.assertIsNone(intake["source_inputs"]["eligible_patients"]["value"])
        self.assertTrue(intake["scenario_ranges"]["readiness"]["can_calculate_npv"])
        self.assertEqual(intake["scenario_ranges"]["readiness"]["status"], "conditional_scenario_ready")
        self.assertFalse(intake["financial_readiness"]["can_calculate_npv"])

    def test_analogue_range_is_prefilled_as_scenario_with_provenance(self):
        draft = _draft()
        contract = draft["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]
        contract["scenario_range_analog_inputs"] = {
            "access_fraction": [{
                "value": 0.60,
                "unit": "fraction_of_eligible",
                "status": "reference_only",
                "scope_match": "same_indication",
                "scope": {"territory": "RU", "indication": INDICATION},
                "source": {"url": "https://example.org/analog-access", "locator": "table-1"},
                "source_date": "2025-01-01",
                "method": "Same-indication Russian registry therapy-access observation.",
                "assumption": "Analogue only; not product-specific access.",
            }]
        }
        packet = _packet()
        packet["candidate"]["review_decisions"] = {"kind": None, "reviews": {}, "assumptions": {}}
        packet["patient_forecast"] = {"inputs": {}}
        result = attach_auto_finance_intake(packet, draft, INDICATION, NCT, as_of="2026-12-05")
        intake = result["candidate"]["research_context"]["auto_finance_intake"]
        base_range = intake["scenario_ranges"]["scenarios"]["base"]["inputs"]["access_fraction"]
        forecast_input = result["patient_forecast"]["inputs"]["access_fraction"]
        self.assertEqual(base_range["provenance_tier"], "analog")
        self.assertEqual(base_range["original_status"], "reference_only")
        self.assertEqual(base_range["value"], 0.60)
        self.assertEqual(forecast_input["status"], "scenario")
        self.assertEqual(forecast_input["provenance_tier"], "analog")
        self.assertEqual(forecast_input["source"]["url"], "https://example.org/analog-access")
        self.assertEqual(intake["source_inputs"]["access_fraction"]["value"], 0.50)

    def test_attach_preserves_both_pending_approvals_and_existing_xlsx_exports_sources(self):
        packet = attach_auto_finance_intake(
            _packet(), _draft(), INDICATION, NCT, as_of="2026-12-05",
        )
        candidate = packet["candidate"]
        self.assertEqual(candidate["identity_review"]["status"], "pending")
        self.assertEqual(candidate["review"]["status"], "pending")
        intake = candidate["research_context"]["auto_finance_intake"]
        self.assertEqual(intake["approval_gates"]["identity"]["status"], "pending")
        self.assertEqual(intake["approval_gates"]["commercial"]["status"], "pending")
        workbook = load_workbook(BytesIO(render(packet)), data_only=True)
        self.assertIn("Доказательства", workbook.sheetnames)
        evidence_rows = list(workbook["Доказательства"].values)
        access_rows = [
            row for row in evidence_rows[1:]
            if "auto finance intake.scenarios.Базовый.Входные данные.Доля доступа к терапии" in str(row[0])
        ]
        self.assertEqual(len(access_rows), 1)
        self.assertEqual(access_rows[0][1], 0.5)
        self.assertEqual(access_rows[0][3], "Сценарное допущение")
        self.assertTrue(any(
            "auto finance intake.decision.action fact" in str(row[0])
            and row[1] == intake["decision"]["action_fact"]["value"]
            for row in evidence_rows[1:]
        ))
        source_rows = list(workbook["Источники"].values)
        self.assertTrue(any("example.org" in str(row[1]) for row in source_rows[1:]))

    def test_forecast_prefill_keeps_facts_and_approvals_separate(self):
        original = _packet()
        original["candidate"]["review_decisions"] = {"kind": None, "reviews": {}, "assumptions": {}}
        original["patient_forecast"] = {"inputs": {}}
        packet = attach_auto_finance_intake(original, _draft(), INDICATION, NCT, as_of="2026-12-05")
        candidate = packet["candidate"]
        intake = candidate["research_context"]["auto_finance_intake"]
        inputs = packet["patient_forecast"]["inputs"]
        self.assertEqual(candidate["review_decisions"]["kind"], "chronic")
        self.assertEqual(inputs["existing_eligible"]["value"], 1000)
        self.assertEqual(inputs["units_per_month"]["value"], 1)
        self.assertEqual(inputs["net_price_per_unit"]["value"], 700)
        self.assertEqual(inputs["net_price_per_unit"]["status"], "scenario")
        self.assertEqual(inputs["net_price_per_unit"]["confidence"], "very_low")
        self.assertEqual(inputs["net_price_per_unit"]["provenance_tier"], "stress")
        self.assertIn("duration_months", inputs)
        self.assertEqual(inputs["duration_months"]["value"], 12)
        self.assertEqual(inputs["duration_months"]["unit"], "months")
        self.assertEqual(inputs["duration_months"]["provenance_tier"], "stress")
        self.assertEqual(inputs["duration_months"]["confidence"], "very_low")
        self.assertIn("new_eligible_annual", inputs)
        self.assertIsNotNone(inputs["new_eligible_annual"]["value"])
        self.assertEqual(inputs["new_eligible_annual"]["status"], "scenario")
        self.assertEqual(inputs["new_eligible_annual"]["provenance_tier"], "stress")
        self.assertTrue(inputs["new_eligible_annual"]["usable_in_financial_model"])
        self.assertIsNone(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"])
        self.assertEqual(candidate["identity_review"]["status"], "pending")
        self.assertEqual(candidate["review"]["status"], "pending")
        self.assertEqual(original["patient_forecast"]["inputs"], {})
        self.assertEqual([intake["scenarios"][name]["forecast_prefill"]["inputs"]["net_price_per_unit"]["value"]
                          for name in ("pessimistic", "base", "optimistic")], [500, 700, 900])

    def test_prefill_is_accepted_by_existing_multiyear_forecast(self):
        from radar.commercial.patient_forecast import calculate_forecast
        packet = _packet()
        packet["candidate"]["review_decisions"] = {"kind": None, "reviews": {}, "assumptions": {}}
        packet["patient_forecast"] = {"inputs": {}}
        result = attach_auto_finance_intake(packet, _draft(), INDICATION, NCT, as_of="2026-12-05")
        inputs = result["patient_forecast"]["inputs"]
        # Test-only supplemental assumptions; not an automatic industry policy.
        values = dict(base_year=2027, horizon_years=2, new_eligible_annual=0,
                      duration_months=12, monthly_discontinuation_fraction=0,
                      variable_cost_per_unit=100, royalty_fraction=0.1, fixed_annual_cost=5000)
        for key, value in values.items():
            inputs[key] = dict(value=value, status="scenario", assumption="Synthetic test-only assumption")
        forecast = calculate_forecast(result["candidate"]["review_decisions"]["kind"], inputs)
        self.assertEqual(forecast["status"], "complete")
        self.assertEqual([r["calendar_year"] for r in forecast["annual_schedule"]], [2027, 2028, 2029])
        first = forecast["annual_schedule"][0]
        self.assertAlmostEqual(first["treatment_starts"], 100)
        self.assertAlmostEqual(first["treatment_units"], 650)
        self.assertAlmostEqual(first["gross_net_price_revenue"], 455000)
        self.assertAlmostEqual(first["operating_contribution"], 339500)
        self.assertEqual(forecast["input_evidence"]["net_price_per_unit"]["status"], "scenario")

    def test_sparse_ru_case_uses_explicit_stress_but_keeps_source_facts_missing(self):
        draft = _draft(cohort=False, scenarios=False, price=False)
        packet = _packet()
        packet["candidate"]["review_decisions"] = {"kind": None, "reviews": {}, "assumptions": {}}
        packet["patient_forecast"] = {"inputs": {}}
        result = attach_auto_finance_intake(packet, draft, INDICATION, NCT, as_of="2026-12-05")
        intake = result["candidate"]["research_context"]["auto_finance_intake"]
        self.assertIsNone(intake["source_inputs"]["eligible_patients"]["value"])
        self.assertIsNone(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"])
        self.assertEqual(intake["scenario_ranges"]["input_ranges"]["eligible_patients"]["provenance_tier"], "stress")
        self.assertEqual(intake["scenario_ranges"]["input_ranges"]["manufacturer_net_rub_per_pack"]["provenance_tier"], "stress")
        self.assertEqual(intake["scenario_ranges"]["scenarios"]["base"]["inputs"]["eligible_patients"]["value"], 1000)
        self.assertEqual(intake["scenario_ranges"]["scenarios"]["base"]["inputs"]["manufacturer_net_rub_per_pack"]["value"], 10000)

    def test_non_ru_scope_does_not_receive_ru_stress_population_or_price(self):
        draft = _draft(scope_territory="DE")
        intake = build_auto_finance_intake(draft, INDICATION, NCT, as_of="2026-12-05")
        self.assertEqual(intake["scenario_ranges"]["input_ranges"]["eligible_patients"]["status"], "missing")
        self.assertEqual(intake["scenario_ranges"]["input_ranges"]["manufacturer_net_rub_per_pack"]["status"], "missing")

    def test_prefill_does_not_overwrite_existing_expert_values(self):
        packet = _packet()
        packet["candidate"]["review_decisions"] = {"kind": "chronic", "reviews": {}, "assumptions": {}}
        existing = {"value": 0.1, "status": "scenario", "assumption": "Expert input"}
        packet["patient_forecast"] = {"inputs": {"access_fraction": existing}}
        result = attach_auto_finance_intake(packet, _draft(), INDICATION, NCT, as_of="2026-12-05")
        self.assertEqual(result["patient_forecast"]["inputs"]["access_fraction"], existing)

    def test_auto_intake_cannot_be_attached_after_either_approval(self):
        packet = _packet()
        packet["candidate"]["identity_review"]["status"] = "approved"
        with self.assertRaisesRegex(ValueError, "before either expert approval"):
            attach_auto_finance_intake(packet, _draft(), INDICATION, NCT)

    def test_units_per_course_are_not_multiplied_by_twelve(self):
        stress = _scenario_range_stress_inputs({})
        self.assertEqual(stress["units_per_course"]["low"], 1)
        self.assertEqual(stress["units_per_course"]["base"], 1)
        self.assertEqual(stress["units_per_course"]["high"], 1)
        self.assertEqual(stress["units_per_course"]["unit"], "packs_per_course")

    def test_source_availability_preserves_literature_failures_and_missing_reasons(self):
        draft = _draft(cohort=False, scenarios=False, price=False)
        draft["global_literature"] = {
            "status": "error",
            "error": "www.ebi.ac.uk · истекло время ожидания ответа",
            "source_outcome": "timeout",
            "recovery_error": "www.ebi.ac.uk · истекло время ожидания ответа",
            "recovery_source_outcome": "timeout",
        }
        draft["global_literature_detail"] = {
            "source_outcome": "timeout",
            "recovery_error": "www.ebi.ac.uk · истекло время ожидания ответа",
            "recovery_source_outcome": "timeout",
        }
        draft["registration"] = {
            "status": "not_supplied",
            "missing_reason": "No current registration record was supplied.",
        }
        intake = build_auto_finance_intake(draft, INDICATION, NCT, as_of="2026-12-05")
        availability = intake["source_availability"]
        self.assertEqual(availability["global_literature"], draft["global_literature"])
        self.assertEqual(availability["global_literature_detail"], draft["global_literature_detail"])
        self.assertEqual(availability["registration"], draft["registration"])
        self.assertEqual(
            availability["cohort"]["protocol_applicability"],
            intake["scope"]["protocol_applicability"],
        )
        self.assertEqual(availability["access"], intake["source_inputs"]["access_fraction"])
        self.assertEqual(availability["regimen"], intake["source_inputs"]["packs_per_treated_patient_year"])
        self.assertEqual(availability["price"], intake["source_inputs"]["manufacturer_net_rub_per_pack"])
        self.assertTrue(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["missing_reason"])
        self.assertEqual(intake["generated_from"]["global_literature_status"], "error")
        self.assertEqual(intake["generated_from"]["global_literature_error"], "www.ebi.ac.uk · истекло время ожидания ответа")
        self.assertEqual(intake["generated_from"]["global_literature_recovery_error"], "www.ebi.ac.uk · истекло время ожидания ответа")
        self.assertEqual(intake["generated_from"]["global_literature_source_outcome"], "timeout")
        self.assertEqual(intake["generated_from"]["global_literature_recovery_source_outcome"], "timeout")
        self.assertIsNone(intake["source_inputs"]["eligible_patients"]["value"])
        self.assertIsNone(intake["source_inputs"]["manufacturer_net_rub_per_pack"]["value"])

    def test_numeric_cost_change_changes_route_study_priority(self):
        package = build_demo_package()
        before = build_route_comparison(package, allow_demo=True)
        self.assertEqual(before["decision"]["first_route_to_study"], "development")

        # A reviewed increase in the base-case development budget makes the
        # previously first-ranked route less attractive; update only the
        # commercial approval digest, leaving identity approval untouched.
        case = package["routes"]["development"]["cases"]["base"]
        flow = next(
            row for row in case["cashflow_model"]["cash_flows"]
            if row["id"] == "development_clinical_budget"
        )
        flow["amount"]["value"] += 5000000
        case["candidate"]["review"]["approved_input_sha256"] = candidate_approval_digest(case)

        after = build_route_comparison(package, allow_demo=True)
        self.assertEqual(before["decision"]["scenario_priority"]["pessimistic"], "localization")
        self.assertEqual(after["decision"]["first_route_to_study"], "localization")
        self.assertEqual(after["decision"]["scenario_priority"]["pessimistic"], "localization")
        self.assertEqual(after["decision"]["scenario_priority"]["base"], "localization")
        self.assertEqual(after["decision"]["scenario_priority"]["optimistic"], "development")
        self.assertEqual(after["decision"]["priority_status"], "scenario_sensitive")


if __name__ == "__main__":
    unittest.main()

"""Regression tests for the evidence hierarchy and scenario range contract."""
import json
import unittest

# Sourced examples stay in the test module and are never shipped in the runtime package.
FIXTURE = json.loads(r'''{
  "fixture_version": "1.0",
  "as_of": "2026-12-06",
  "examples": {
    "ralinepag_pah": {
      "scope": {
        "molecule": "ralinepag",
        "indication": "pulmonary arterial hypertension",
        "nct": "NCT03626688",
        "territory": "RU",
        "population_definition": "adults with WHO Group 1 PAH on standard-of-care or PAH-specific background therapy; exact Russian eligible denominator not established",
        "protocol_applicability": {
          "status": "partial",
          "missing_criteria": [
            "RU national denominator",
            "functional-class and background-therapy distribution",
            "target subgroup mapping to the trial criteria"
          ]
        }
      },
      "direct_inputs": {},
      "analog_inputs": {
        "access_fraction": [
          {
            "value": 0.699,
            "unit": "fraction_of_eligible",
            "status": "reference_only",
            "scope_match": "same_indication",
            "scope": {
              "territory": "RU",
              "indication": "pulmonary arterial hypertension",
              "population_definition": "adult PAH registry patients in 15 Russian expert centres, 2012-2017"
            },
            "source": {
              "url": "https://pubmed.ncbi.nlm.nih.gov/31090367/",
              "locator": "abstract"
            },
            "source_date": "2019-03-10",
            "method": "Russian National Registry: 69.9% of 470 PAH registry patients received PAH-specific therapy.",
            "assumption": "Same-indication access analogue only; registry selection and historical treatment mix do not measure ralinepag access."
          }
        ],
        "manufacturer_net_rub_per_pack": [
          {
            "value": 109101.97,
            "unit": "RUB_per_pack_manufacturer_net",
            "status": "reference_only",
            "scope_match": "same_class",
            "scope": {
              "territory": "RU",
              "indication": "pulmonary arterial hypertension",
              "molecule": "selexipag",
              "presentation_id": "selexipag-200-or-800-mcg-N60"
            },
            "price_basis": "registered_ceiling",
            "normalized_to_target_unit": false,
            "source": {
              "url": "https://base.garant.ru/483673643/",
              "locator": "FAS decision AT/97197/26"
            },
            "source_date": "2026-09-14",
            "method": "FAS-approved manufacturer ceiling for selexipag 200 mcg N60 and 800 mcg N60.",
            "assumption": "Comparator ceiling only; not ralinepag presentation and not manufacturer net."
          }
        ],
        "comparator_annual_cost_rub": [
          {
            "value": 1323770.57,
            "unit": "RUB_per_patient_52_weeks_comparator_reference",
            "status": "reference_only",
            "scope_match": "same_class",
            "scope": {
              "territory": "RU",
              "indication": "pulmonary arterial hypertension",
              "molecule": "selexipag",
              "presentation_id": "selexipag-200-or-800-mcg-N60"
            },
            "source": [
              {
                "url": "https://base.garant.ru/483673643/",
                "locator": "FAS decision AT/97197/26, 14.09.2026"
              },
              {
                "url": "https://base.garant.ru/410482488/",
                "locator": "2024 Russian pulmonary-hypertension guideline, adult reference regimen"
              }
            ],
            "source_date": [
              "2026-09-14",
              "2024"
            ],
            "method": "109101.97 RUB per 60-tablet pack × 728 tablets per 52 weeks / 60 tablets per pack = 1323770.57 RUB.",
            "assumption": "Selexipag comparator ceiling at fixed 200 mcg BID or 800 mcg BID; not ralinepag price, net price or individualized titration."
          }
        ]
      },
      "benchmark_inputs": {},
      "stress_inputs": {
        "access_fraction": {
          "low": 0.1,
          "base": 0.35,
          "high": 0.7,
          "unit": "fraction_of_eligible",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not a measured access rate.",
          "assumption": "Broad stress grid v1; not a Russian market-access estimate."
        },
        "share_fraction": {
          "low": 0.03,
          "base": 0.15,
          "high": 0.35,
          "unit": "fraction_of_accessible",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not a measured prescribing share.",
          "assumption": "Broad stress grid v1; no product-level Russian share was identified."
        },
        "duration_months": {
          "low": 6,
          "base": 12,
          "high": 24,
          "unit": "months_per_patient_course",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not clinical duration.",
          "assumption": "Accounting stress period, not patient-level treatment duration."
        },
        "development.clinical_development": {
          "low": 50000000,
          "base": 120000000,
          "high": 300000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID clinical_development (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only route cost, not a sourced industry estimate or approved budget."
        },
        "development.regulatory": {
          "low": 8000000,
          "base": 20000000,
          "high": 50000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID regulatory (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only route cost, not a sourced industry estimate or approved budget."
        },
        "development.commercialization": {
          "low": 5000000,
          "base": 15000000,
          "high": 30000000,
          "unit": "RUB_per_year",
          "status": "scenario_range",
          "method": "auto_route_draft GRID fixed_annual_cost (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only annual cost, not a sourced industry estimate or approved budget."
        },
        "licensing.license_upfront": {
          "low": 20000000,
          "base": 80000000,
          "high": 200000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID license_upfront (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical payment, not a quote or contract term."
        },
        "licensing.license_milestone": {
          "low": 10000000,
          "base": 40000000,
          "high": 100000000,
          "unit": "RUB_per_milestone",
          "status": "scenario_range",
          "method": "auto_route_draft GRID license_milestone (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical milestone, not a quote or contract term."
        },
        "licensing.royalty": {
          "low": 0.03,
          "base": 0.08,
          "high": 0.15,
          "unit": "fraction_of_net_sales",
          "status": "scenario_range",
          "method": "auto_route_draft GRID royalty_fraction (favourable/base/adverse) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical royalty, not a market quote or contract term."
        },
        "localization.technology_transfer_fee": {
          "low": 10000000,
          "base": 40000000,
          "high": 100000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID technology_transfer_fee (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical transfer fee, not a quote or contract term."
        },
        "localization.capex": {
          "low": 15000000,
          "base": 60000000,
          "high": 150000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID partner_capex (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical capex, not an engineering estimate or approved budget."
        },
        "rights_acquisition.rights_acquisition": {
          "low": 50000000,
          "base": 200000000,
          "high": 500000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID rights_acquisition (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical acquisition payment, not a valuation or seller quote."
        },
        "rights_acquisition.acquisition_milestone": {
          "low": 15000000,
          "base": 60000000,
          "high": 150000000,
          "unit": "RUB_per_milestone",
          "status": "scenario_range",
          "method": "auto_route_draft GRID acquisition_milestone (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical earn-out, not a quote or contract term."
        },
        "rights_acquisition.commercialization": {
          "low": 5000000,
          "base": 15000000,
          "high": 30000000,
          "unit": "RUB_per_year",
          "status": "scenario_range",
          "method": "auto_route_draft GRID fixed_annual_cost (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only annual cost, not a sourced industry estimate or approved budget."
        }
      },
      "route_conditions": {},
      "context_inputs": {
        "russian_cohort_context": {
          "value": 740,
          "unit": "newly_diagnosed_RU_registry_patients",
          "status": "reference_only",
          "source": {
            "url": "https://base.garant.ru/410482488/",
            "locator": "2024 Russian PAH clinical guideline, section 1.3"
          },
          "source_date": "2024",
          "method": "The Russian guideline cites 740 newly diagnosed PAH patients in the Russian registry.",
          "limitation": "Registry count, not national prevalence, not all prevalent patients and not the ralinepag-eligible cohort."
        },
        "trial": {
          "nct": "NCT03626688",
          "enrolled": 687,
          "unit": "trial_participants",
          "regimen": "once-daily extended-release ralinepag 50/250/400 mcg, titrated to highest tolerated dose",
          "follow_up": "event-driven, up to 3 years",
          "source": {
            "url": "https://clinicaltrials.gov/study/NCT03626688"
          },
          "source_date": "2026-06-16",
          "limitation": "International clinical-trial context only; enrollment and follow-up are not RU denominator or patient-level treatment duration."
        }
      }
    },
    "dupilumab_atopic_dermatitis": {
      "scope": {
        "molecule": "dupilumab",
        "indication": "atopic dermatitis",
        "nct": "NCT02755649",
        "territory": "RU",
        "population_definition": "adults with severe AD inadequately controlled by ciclosporin or for whom ciclosporin is medically inadvisable",
        "protocol_applicability": {
          "status": "partial",
          "missing_criteria": [
            "RU adult severe-AD denominator",
            "Russian systemic-treatment eligibility",
            "target access and line-of-therapy match"
          ]
        }
      },
      "direct_inputs": {
        "eligible_patients": {
          "value": 384.7,
          "unit": "cases_per_100000_population",
          "status": "estimate",
          "scope_match": "exact",
          "metric": "all_age_prevalence_per_100000",
          "source": {
            "url": "https://base.garant.ru/410443713/",
            "locator": "2024 Russian AD clinical guideline, section 1.3"
          },
          "source_date": "2024-06-27",
          "method": "Federal statistical observation: 384.7 recorded AD cases per 100,000 total population in 2022.",
          "assumption": "All-age disease prevalence context only; not adult severe/systemic-treatment-eligible patients."
        },
        "duration_months": {
          "value": 4,
          "unit": "months_per_patient_course",
          "status": "verified",
          "scope_match": "exact",
          "metric": "study_follow_up",
          "evidence_basis": "trial",
          "scope": {
            "territory": "RU",
            "indication": "atopic dermatitis",
            "molecule": "dupilumab",
            "nct": "NCT02755649"
          },
          "source": {
            "url": "https://doi.org/10.1111/bjd.16156",
            "locator": "LIBERTY AD CAFÉ, treatment period"
          },
          "source_date": "2018",
          "method": "Phase 3 LIBERTY AD CAFÉ study treatment period: 16 weeks.",
          "assumption": "Trial period is not observed patient treatment duration."
        },
        "manufacturer_net_rub_per_pack": {
          "value": 71597.65,
          "unit": "RUB_per_pack_manufacturer_net",
          "status": "benchmark",
          "scope_match": "exact",
          "price_basis": "rejected_requested_ceiling",
          "scope": {
            "territory": "RU",
            "indication": "atopic dermatitis",
            "molecule": "dupilumab",
            "presentation_id": "dupilumab-300mg-two-syringe-pack"
          },
          "source": {
            "url": "https://base.garant.ru/483676867/",
            "locator": "FAS decision AT/110656/26"
          },
          "source_date": "2026-10-19",
          "method": "Requested 71,597.65 RUB ceiling for a two-syringe pack was not approved by FAS.",
          "assumption": "Rejected request is neither an approved ceiling nor a manufacturer net price."
        }
      },
      "analog_inputs": {},
      "benchmark_inputs": {},
      "stress_inputs": {
        "access_fraction": {
          "low": 0.1,
          "base": 0.35,
          "high": 0.7,
          "unit": "fraction_of_eligible",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not a measured access rate.",
          "assumption": "Broad stress grid v1; not a Russian market-access estimate."
        },
        "share_fraction": {
          "low": 0.03,
          "base": 0.15,
          "high": 0.35,
          "unit": "fraction_of_accessible",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not a measured prescribing share.",
          "assumption": "Broad stress grid v1; no product-level Russian share was identified."
        },
        "duration_months": {
          "low": 6,
          "base": 12,
          "high": 24,
          "unit": "months_per_patient_course",
          "status": "scenario_range",
          "method": "Explicit GRID coordinates from auto_route_draft.py; sensitivity only, not clinical duration.",
          "assumption": "Accounting stress period, not patient-level treatment duration."
        },
        "development.clinical_development": {
          "low": 50000000,
          "base": 120000000,
          "high": 300000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID clinical_development (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only route cost, not a sourced industry estimate or approved budget."
        },
        "development.regulatory": {
          "low": 8000000,
          "base": 20000000,
          "high": 50000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID regulatory (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only route cost, not a sourced industry estimate or approved budget."
        },
        "development.commercialization": {
          "low": 5000000,
          "base": 15000000,
          "high": 30000000,
          "unit": "RUB_per_year",
          "status": "scenario_range",
          "method": "auto_route_draft GRID fixed_annual_cost (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only annual cost, not a sourced industry estimate or approved budget."
        },
        "licensing.license_upfront": {
          "low": 20000000,
          "base": 80000000,
          "high": 200000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID license_upfront (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical payment, not a quote or contract term."
        },
        "licensing.license_milestone": {
          "low": 10000000,
          "base": 40000000,
          "high": 100000000,
          "unit": "RUB_per_milestone",
          "status": "scenario_range",
          "method": "auto_route_draft GRID license_milestone (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical milestone, not a quote or contract term."
        },
        "licensing.royalty": {
          "low": 0.03,
          "base": 0.08,
          "high": 0.15,
          "unit": "fraction_of_net_sales",
          "status": "scenario_range",
          "method": "auto_route_draft GRID royalty_fraction (favourable/base/adverse) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical royalty, not a market quote or contract term."
        },
        "localization.technology_transfer_fee": {
          "low": 10000000,
          "base": 40000000,
          "high": 100000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID technology_transfer_fee (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical transfer fee, not a quote or contract term."
        },
        "localization.capex": {
          "low": 15000000,
          "base": 60000000,
          "high": 150000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID partner_capex (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical capex, not an engineering estimate or approved budget."
        },
        "rights_acquisition.rights_acquisition": {
          "low": 50000000,
          "base": 200000000,
          "high": 500000000,
          "unit": "RUB_total",
          "status": "scenario_range",
          "method": "auto_route_draft GRID rights_acquisition (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical acquisition payment, not a valuation or seller quote."
        },
        "rights_acquisition.acquisition_milestone": {
          "low": 15000000,
          "base": 60000000,
          "high": 150000000,
          "unit": "RUB_per_milestone",
          "status": "scenario_range",
          "method": "auto_route_draft GRID acquisition_milestone (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only hypothetical earn-out, not a quote or contract term."
        },
        "rights_acquisition.commercialization": {
          "low": 5000000,
          "base": 15000000,
          "high": 30000000,
          "unit": "RUB_per_year",
          "status": "scenario_range",
          "method": "auto_route_draft GRID fixed_annual_cost (adverse/base/favourable) reordered as low/base/high.",
          "assumption": "Stress-only annual cost, not a sourced industry estimate or approved budget."
        }
      },
      "route_conditions": {},
      "context_inputs": {
        "russian_disease_prevalence": {
          "value": 384.7,
          "unit": "cases_per_100000_population",
          "period": "2022",
          "population": "all ages",
          "source": {
            "url": "https://base.garant.ru/410443713/",
            "locator": "2024 Russian AD clinical guideline, section 1.3"
          },
          "source_date": "2024-06-27",
          "limitation": "Not an eligible treatment cohort."
        },
        "trial": {
          "nct": "NCT02755649",
          "enrolled": 325,
          "unit": "trial_participants",
          "duration_weeks": 16,
          "population": "adults with severe AD inadequately controlled by or unsuitable for ciclosporin",
          "regimen": "dupilumab 300 mg weekly or every two weeks with topical corticosteroids",
          "source": {
            "url": "https://doi.org/10.1111/bjd.16156",
            "locator": "LIBERTY AD CAFÉ, treatment period"
          },
          "source_date": "2018",
          "limitation": "Clinical-trial population and duration are not a Russian denominator or patient-level treatment duration.",
          "loading_dose": "600 mg on Day 1"
        },
        "price_request": {
          "value": 71597.65,
          "unit": "RUB_per_two_syringe_pack",
          "status": "rejected",
          "source": {
            "url": "https://base.garant.ru/483676867/",
            "locator": "FAS decision AT/110656/26"
          },
          "source_date": "2026-10-19",
          "limitation": "Not an approved registered ceiling and not manufacturer net."
        }
      }
    }
  }
}''')

from radar.commercial.scenario_ranges import (
    FIELD_UNITS,
    MARKET_MODEL_FIELDS,
    ROUTE_FINANCE_FIELDS,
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
        self.assertEqual(result["input_ranges"]["eligible_patients"]["confidence"], "very_low")
        self.assertIn("Do not infer", result["input_ranges"]["eligible_patients"]["assumption"])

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
        fixture = FIXTURE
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
        fixture = FIXTURE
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



    def test_explicit_stress_can_fill_unverified_cohort_and_price_without_promoting_facts(self):
        scope = dict(SCOPE, protocol_applicability={
            "status": "partial", "missing_criteria": ["national_denominator", "target_subgroup"],
        })
        stress = {
            "eligible_patients": {
                "low": 100, "base": 1000, "high": 10000,
                "unit": "patients_RU", "status": "scenario_range",
                "method": "Explicit population stress coordinates; not a prevalence estimate.",
                "assumption": "Stress only; not Russian eligible patients or trial enrollment.",
            },
            "manufacturer_net_rub_per_pack": {
                "low": 1000, "base": 10000, "high": 100000,
                "unit": "RUB_per_pack_manufacturer_net", "status": "scenario_range",
                "method": "Explicit price stress coordinates; not a registered or net price observation.",
                "assumption": "Stress only; not a manufacturer quote or contract price.",
            },
        }
        prevalence = _fact(
            384.7, "cases_per_100000_population", status="estimate",
            metric="all_age_prevalence_per_100000",
        )
        ceiling = _fact(
            71597.65, "RUB_per_pack_manufacturer_net", status="benchmark",
            price_basis="registered_ceiling",
        )
        result = build_scenario_ranges(
            scope,
            {"eligible_patients": prevalence, "manufacturer_net_rub_per_pack": ceiling},
            stress_inputs=stress,
        )
        cohort = result["input_ranges"]["eligible_patients"]
        price = result["input_ranges"]["manufacturer_net_rub_per_pack"]
        self.assertEqual(cohort["provenance_tier"], "stress")
        self.assertEqual(price["provenance_tier"], "stress")
        self.assertEqual((cohort["low"], cohort["base"], cohort["high"]), (100, 1000, 10000))
        self.assertEqual((price["low"], price["base"], price["high"]), (1000, 10000, 100000))
        self.assertEqual(cohort["confidence"], "very_low")
        self.assertEqual(price["confidence"], "very_low")
        self.assertIn("not Russian eligible patients", cohort["assumption"])
        self.assertIn("not a manufacturer quote", price["assumption"])
        self.assertEqual(
            [result["scenarios"][name]["inputs"]["eligible_patients"]["value"]
             for name in ("pessimistic", "base", "optimistic")],
            [100, 1000, 10000],
        )


class ScenarioReadinessTests(unittest.TestCase):
    def _complete_stress(self):
        values = {
            "eligible_patients": (100, 1000, 10000),
            "new_eligible_annual": (10, 100, 1000),
            "access_fraction": (0.10, 0.35, 0.70),
            "share_fraction": (0.03, 0.15, 0.35),
            "duration_months": (6, 12, 24),
            "packs_per_treated_patient_year": (6, 12, 24),
            "manufacturer_net_rub_per_pack": (1000, 10000, 100000),
            "monthly_discontinuation_fraction": (0.01, 0.04, 0.08),
            "regulatory": (8000000, 20000000, 50000000),
            "development.clinical_development": (50000000, 120000000, 300000000),
            "development.product_cogs": (600, 3500, 20000),
            "development.commercialization": (5000000, 15000000, 30000000),
            "licensing.license_upfront": (20000000, 80000000, 200000000),
            "licensing.license_milestone": (10000000, 40000000, 100000000),
            "licensing.royalty": (0.03, 0.08, 0.15),
            "variable_cost_per_unit": (600, 3500, 20000),
            "fixed_annual_cost": (5000000, 15000000, 30000000),
            "localization.technology_transfer_fee": (10000000, 40000000, 100000000),
            "localization.capex": (15000000, 60000000, 150000000),
            "localization.manufacturing_service": (650, 4500, 30000),
            "localization.production_cogs": (552.5, 3150, 16500),
            "rights_acquisition.rights_acquisition": (50000000, 200000000, 500000000),
            "rights_acquisition.acquisition_milestone": (15000000, 60000000, 150000000),
            "rights_acquisition.royalty": (0.03, 0.08, 0.15),
            "rights_acquisition.product_cogs": (600, 3500, 20000),
            "rights_acquisition.commercialization": (5000000, 15000000, 30000000),
        }
        required = set(MARKET_MODEL_FIELDS["chronic"])
        for route_fields in ROUTE_FINANCE_FIELDS.values():
            required.update(route_fields)
        stress = {}
        for field in required:
            low, base, high = values[field]
            stress[field] = {
                "low": low, "base": base, "high": high,
                "unit": FIELD_UNITS[field], "status": "scenario_range",
                "method": "Synthetic test-only stress coordinate; not a source observation.",
                "assumption": "Synthetic conditional sensitivity only; not an empirical market estimate.",
            }
        return stress, required

    def test_complete_explicit_scenarios_are_calculable_but_remain_scenario_only(self):
        stress, required = self._complete_stress()
        scope = dict(SCOPE, demand_kind="chronic", protocol_applicability={
            "status": "partial", "missing_criteria": ["RU eligible denominator"],
        })
        result = build_scenario_ranges(scope, {}, stress_inputs=stress)
        self.assertTrue(result["readiness"]["can_calculate_npv"])
        self.assertEqual(result["readiness"]["status"], "conditional_scenario_ready")
        self.assertEqual(result["readiness"]["calculation_mode"], "conditional_scenario_only")
        self.assertEqual(result["readiness"]["calculation_blockers"], [])
        for scenario in ("pessimistic", "base", "optimistic"):
            record = result["scenarios"][scenario]
            self.assertTrue(record["usable_in_financial_model"])
            for field in required:
                item = record["inputs"][field]
                self.assertIsNotNone(item["value"], field)
                self.assertEqual(item["status"], "scenario")
                self.assertTrue(item["usable_in_financial_model"])
                self.assertEqual(item["scenario_id"], scenario)
                self.assertTrue(item["unit"])
                self.assertTrue(item["method"])
                self.assertTrue(item["assumption"])
                self.assertTrue(item["confidence"])
                self.assertEqual(item["provenance_tier"], "stress")
        self.assertEqual(
            [result["scenarios"][name]["inputs"]["manufacturer_net_rub_per_pack"]["value"]
             for name in ("pessimistic", "base", "optimistic")],
            [1000, 10000, 100000],
        )

    def test_missing_net_price_blocks_conditional_npv_even_if_other_stress_ranges_exist(self):
        stress, _ = self._complete_stress()
        stress.pop("manufacturer_net_rub_per_pack")
        scope = dict(SCOPE, demand_kind="chronic", protocol_applicability={
            "status": "partial", "missing_criteria": ["manufacturer net price"],
        })
        result = build_scenario_ranges(scope, {}, stress_inputs=stress)
        self.assertFalse(result["readiness"]["can_calculate_npv"])
        self.assertEqual(result["readiness"]["status"], "partial")
        self.assertTrue(any(
            row["field"] == "manufacturer_net_rub_per_pack"
            for row in result["readiness"]["calculation_blockers"]
        ))
        for scenario in ("pessimistic", "base", "optimistic"):
            price = result["scenarios"][scenario]["inputs"]["manufacturer_net_rub_per_pack"]
            self.assertIsNone(price["value"])
            self.assertFalse(price["usable_in_financial_model"])
            self.assertFalse(result["scenarios"][scenario]["usable_in_financial_model"])


if __name__ == "__main__":
    unittest.main()

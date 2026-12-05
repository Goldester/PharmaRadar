import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from pharmaradar import commerce
from pharmaradar.packages import Store
from pharmaradar.therapy import (
    _guideline_mention_fact,
    _market_availability_fact,
    _registration_fact,
)
from radar.commercial.cohort_evidence import (
    _load_cache_bundle,
    assess_protocol_applicability,
    import_demo_profile,
)
from radar.commercial.cohort_estimate import build_cohort_estimate
from radar.commercial.identity_resolution import resolve_molecule, resolve_trial_identifier
from radar.commercial.preliminary_potential import build_revenue_contract
from radar.commercial.molecule_dossier import _indication_role, _partition_indication_groups, _trial_count_evidence
from radar.commercial.sources import Snapshot
from radar.therapy_map import resolve as resolve_disease, timing as therapy_timing


def _source(locator):
    return {"url": "https://example.org/evidence", "locator": locator,
            "source_date": "2026-01-01", "sha256": "synthetic-test-receipt"}


def _cohort(value=800):
    scope = {
        "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
        "territory": "RU", "period": "2026", "as_of": "2026-12-05",
        "population_id": "dupilumab_ad_eligible", "inn_terms": ["dupilumab"],
    }
    estimate = {
        "value": value, "low": value, "high": value, "unit": "patients",
        "status": "estimate", "method": "denominator_times_conditional_fractions",
        "formula": "10,000 × 0.8 × 0.4 × 0.25",
        "steps": [{"source": _source("denominator"), "source_date": "2026-01-01"}],
    }
    return {"scope": scope, "eligible_estimate": estimate,
            "eligible_patients": {"value": value, "status": "estimate"},
            "protocol_applicability": {"status": "verified", "match_status": "verified",
                                       "unit": "protocol_criteria_match", "country": "RU",
                                       "date": "2026-06-03", "date_precision": "day",
                                       "source": _source("protocol"),
                                       "method": "All source-required protocol criteria matched."},
            "first_missing": None}


def _funnel():
    reference_scope = {
        "inn": "dupilumab", "indication": "atopic dermatitis", "territory": "RU",
        "related_dossier_anchor_nct": "NCT01859988",
        "presentation": "300 mg/2 syringes", "price_registry_id": "RU-123",
    }
    pack = {"value": 13, "status": "estimate", "source": _source("regimen"),
            "method": "52-week dosage units divided by pack size.",
            "assumption": "Reference maintenance only; no loading, interruptions, wastage or population assignment.",
            "applicability": "reference_regimen_only", "reference_scope": reference_scope}
    return {"actual": {"inputs": {"packs_per_treated_patient_year": pack},
                       "reference_scope": reference_scope},
            "scoped_market_funnel": {"basis": "52_week_equivalents", "inputs": {}}}


def _anchor():
    return {"inn": "dupilumab", "role": "target", "presentation": "300 mg/2 syringes",
            "registry_id": "RU-123", "value_rub": "10000", "source": _source("registered ceiling"),
            "source_date": "2026-01-01", "method": "Exact target presentation ceiling, ex VAT."}


def _trial_client(nct, intervention, conditions, eligibility):
    protocol = {
        "identificationModule": {"nctId": nct, "briefTitle": nct + " control"},
        "statusModule": {"overallStatus": "RECRUITING"},
        "designModule": {"studyType": "INTERVENTIONAL"},
        "armsInterventionsModule": {"interventions": [
            {"type": "DRUG", "name": intervention},
            {"type": "DRUG", "name": "Placebo"},
        ]},
        "conditionsModule": {"conditions": conditions},
        "eligibilityModule": {"eligibilityCriteria": eligibility, "minimumAge": "18 Years",
                              "maximumAge": None, "sex": "ALL"},
    }

    class Client:
        def trial(self, requested_nct):
            if requested_nct != nct:
                raise ValueError("unexpected NCT")
            return SimpleNamespace(
                payload={"protocolSection": protocol},
                reference=lambda: {"url": "https://clinicaltrials.gov/study/" + nct,
                                   "source_date": "2026-06-03"},
            )
    return Client()


class AgentBUniversalDossierTests(unittest.TestCase):
    def test_direct_nct_controls_retain_drug_and_indication(self):
        cases = [
            ("NCT05929066", "Retatrutide", ["Obesity"], "TRIUMPH-1"),
            ("NCT01859988", "Dupilumab", ["Atopic dermatitis"], "atopic dermatitis"),
            ("NCT04349072", "Mavacamten", ["Obstructive hypertrophic cardiomyopathy"], "HCM"),
        ]
        for nct, drug, conditions, label in cases:
            with self.subTest(nct=nct):
                result = resolve_trial_identifier(
                    _trial_client(nct, drug, conditions, "Adults meeting protocol eligibility. Exclusion Criteria: protocol exclusions."),
                    nct,
                )
                self.assertEqual(result["status"], "unique_source_candidate")
                self.assertEqual(result["clinical_search_terms"], [drug])
                self.assertEqual(result["registry"]["nct"], nct)
                self.assertEqual(result["registry"]["conditions"], conditions)

    def test_trial_intervention_ambiguity_is_not_collapsed(self):
        protocol = {
            "identificationModule": {"nctId": "NCT00000001", "briefTitle": "Ambiguous"},
            "statusModule": {"overallStatus": "RECRUITING"},
            "designModule": {"studyType": "INTERVENTIONAL"},
            "armsInterventionsModule": {"interventions": [
                {"type": "DRUG", "name": "Drug A"}, {"type": "DRUG", "name": "Drug B"}]},
            "conditionsModule": {"conditions": ["Disease X"]},
            "eligibilityModule": {"eligibilityCriteria": "Adults", "minimumAge": "18 Years",
                                  "maximumAge": None, "sex": "ALL"},
        }
        client = SimpleNamespace(trial=lambda nct: SimpleNamespace(
            payload={"protocolSection": protocol}, reference=lambda: {"url": "https://clinicaltrials.gov/study/NCT00000001"}))
        result = resolve_trial_identifier(client, "NCT00000001")
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(len(result["identity_choices"]), 2)
        self.assertEqual(result["clinical_search_terms"], [])

    def test_unmapped_research_code_is_preserved_for_registry_search(self):
        class EmptyRegistrySearch:
            def get(self, url):
                return SimpleNamespace(payload={"molecules": [], "page_meta": {"total_count": 0}},
                                       reference=lambda: {"url": url})
        result = resolve_molecule(
            EmptyRegistrySearch(), "LY3437943",
            grls_loader=lambda query, identity_lookup=False: {"products": []},
            crosswalk_path=None,
        )
        self.assertEqual(result["status"], "literal_registry_search_only")
        self.assertEqual(result["clinical_search_terms"], ["LY3437943"])

    def test_protocol_applicability_verified_and_partial(self):
        criteria = {
            "age": "Adults aged 18 years and older",
            "subtype": "Atopic dermatitis",
            "severity": "Moderate-to-severe disease",
            "treatment_line": "Inadequate response to topical therapy",
            "contraindications": "No relevant contraindication to the illustrative regimen",
        }
        verified = assess_protocol_applicability(
            {"cohort_criteria": criteria, "source": {"url": "https://clinicaltrials.gov/study/NCT01859988"}},
            {"criteria": criteria}, "atopic dermatitis",
        )
        self.assertEqual(verified["status"], "verified")
        partial = assess_protocol_applicability(
            {"age_min": "18 Years", "conditions": ["Atopic dermatitis"],
             "eligibility": "Adults with atopic dermatitis. Exclusion Criteria: protocol exclusions."},
            {"criteria": criteria}, "atopic dermatitis",
        )
        self.assertEqual(partial["status"], "missing")
        self.assertEqual(partial["match_status"], "partial")
        self.assertIn("severity", partial["missing_criteria"])

    def test_demo_records_are_isolated_and_protocol_partial_blocks_cohort(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo_home, live_home = root / "pharmaradar-demo", root / "pharmaradar-live"
            import_demo_profile(demo_home, live_home=live_home)
            visible = _load_cache_bundle(demo_home / "cache", allow_demo_records=True)
            production = _load_cache_bundle(demo_home / "cache")
            self.assertGreater(len(visible["records"]), 0)
            self.assertEqual(production["records"], [])
            row = {
                "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
                "discovery": {"cohort": {
                    "age_min": "18 Years", "conditions": ["Atopic dermatitis"],
                    "eligibility": "Adults with atopic dermatitis. Exclusion Criteria: protocol exclusions.",
                    "source": {"url": "https://clinicaltrials.gov/study/NCT01859988"},
                }},
            }
            result = build_cohort_estimate(
                {"indication": "atopic dermatitis", "territory": "RU", "period": "2026"},
                ["dupilumab"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                row=row, bundle={"records": visible["records"]}, as_of=date(2026, 12, 5),
            )
            self.assertEqual(result["status"], "protocol_applicability_unverified")
            self.assertIsNone(result["eligible_estimate"])
            self.assertEqual(result["protocol_unverified_candidate"]["value"], 800)
            with self.assertRaises(ValueError):
                import_demo_profile(live_home, live_home=live_home)

    def test_protocol_applicability_is_first_missing_link_and_blocks_revenue(self):
        co = _cohort()
        co["protocol_applicability"] = {
            "status": "missing", "match_status": "partial", "matched_criteria": ["age", "subtype"],
            "missing_criteria": ["severity", "treatment_line", "contraindications"],
            "mismatches": [{"field": "severity", "target": "severe", "protocol": "mild"}],
            "source": {"url": "https://clinicaltrials.gov/study/NCT01859988"},
            "method": "Conservative protocol criteria comparison.",
            "reason": "Protocol criteria are only partially mapped.",
        }
        co["protocol_unverified_candidate"] = {
            "value": 800, "unit": "patients", "status": "benchmark",
            "source": [_source("cohort")], "method": "Candidate count only.",
        }
        result = build_revenue_contract(co, _funnel(), [_anchor()])
        self.assertIsNone(result["actual_estimate"]["eligible_patients"]["value"])
        self.assertEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertEqual(result["first_missing_link"]["mismatches"][0]["field"], "severity")
        self.assertEqual(result["benchmarks"]["protocol_unverified_cohort"]["value"], 800)
        self.assertTrue(all(x["manufacturer_revenue"]["value"] is None for x in result["revenue_scenarios"]))

    def test_therapy_timing_and_icd_codes_are_separate(self):
        row = {"doc_id": "ru-ad-2024", "polarity": "positive", "inns": ["dupilumab"],
               "explicit_inclusion": {"date": "2021-08", "precision": "month",
                                      "source_url": "https://example.org/history", "section": "2.3"}}
        doc = {"id": "ru-ad-2024", "edition": "2024", "country": "RU",
               "url": "https://example.org/guideline",
               "disease": "atopic dermatitis", "series": "ad-guideline"}
        result = therapy_timing(row, {doc["id"]: doc}, [row])
        self.assertEqual(result["edition_date"], "2024")
        self.assertEqual(result["first_documented_inclusion_date"], "2021-08")
        self.assertEqual(result["first_documented_inclusion_precision"], "month")
        self.assertEqual(result["first_documented_inclusion_status"], "verified")
        self.assertEqual(result["first_documented_inclusion_unit"], "calendar_date")
        self.assertEqual(result["first_documented_inclusion_country"], "RU")
        self.assertTrue(result["first_documented_inclusion_method"])
        year_only = therapy_timing(
            {"doc_id": doc["id"], "polarity": "positive"}, {doc["id"]: doc},
            [{"doc_id": doc["id"], "polarity": "positive"}],
        )
        self.assertEqual(year_only["edition_date"], "2024")
        self.assertEqual(year_only["edition_status"], "verified")
        self.assertEqual(year_only["edition_precision"], "year")
        self.assertIsNone(year_only["first_documented_inclusion_date"])
        self.assertEqual(year_only["first_documented_inclusion_status"], "missing")
        index = {"diseases": [
            {"id": "ad", "name_en": "Atopic dermatitis", "name_ru": "Атопический дерматит", "codes": ["L20"], "aliases": []},
            {"id": "epilepsy", "name_en": "Epilepsy", "name_ru": "Эпилепсия", "codes": ["G40"], "aliases": []},
        ], "ambiguities": {}}
        self.assertEqual(resolve_disease("L20", index)["selected"]["id"], "ad")
        self.assertEqual(resolve_disease("G40", index)["selected"]["id"], "epilepsy")

    def test_guideline_registration_and_market_availability_are_distinct(self):
        page = {"country": "RU", "documents": [{"id": "guideline", "url": "https://example.org/guideline",
                                                 "edition": "2024"}]}
        mention = _guideline_mention_fact("recommendations", {
            "doc_id": "guideline", "polarity": "positive", "review_status": "reviewed",
            "source_url": "https://example.org/guideline",
        }, page)
        label_only = _guideline_mention_fact("therapy_evidence", {
            "doc_id": "label", "polarity": "positive", "kind": "regulatory_label_indication",
        }, page)
        self.assertEqual(mention["status"], "verified")
        self.assertEqual(label_only["status"], "missing")
        snapshot = {
            "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
            "receipt": "receipt-1", "sha256": "abc", "as_of": "2026-01-01",
            "products": [{"registration": "LP-001", "product": "Example", "inn": "dupilumab", "status": "Active"}],
            "status_products": [],
        }
        registration = _registration_fact(None, "RU", "dupilumab", page,
                                          grls_lookup=lambda name: snapshot)
        self.assertEqual(registration["status"], "verified")
        self.assertEqual(registration["value"], "registered_active")
        availability, signals = _market_availability_fact("RU", "dupilumab", [{
            "url": "https://example.org/price", "receipt": "price-1",
            "details": {"inn": "dupilumab", "ceiling_rub_ex_vat": 12000,
                        "effective_raw": "2026-01-01"},
        }])
        self.assertEqual(availability["status"], "missing")
        self.assertEqual(signals[0]["status"], "benchmark")
        self.assertEqual(signals[0]["value"], 12000)


    def test_explicit_not_applicable_criteria_do_not_block_universal_cohort(self):
        criteria = {
            "age": "Adults aged 18 years and older",
            "subtype": "Atopic dermatitis",
            "severity": None,
            "treatment_line": None,
            "contraindications": "No relevant contraindication to the illustrative regimen",
        }
        definition = {
            "criteria": criteria,
            "criteria_applicability": {
                "age": "required", "subtype": "required",
                "severity": "not_applicable", "treatment_line": "not_applicable",
                "contraindications": "required",
            },
        }
        result = assess_protocol_applicability(
            {"cohort_criteria": {
                "age": criteria["age"], "subtype": criteria["subtype"],
                "contraindications": criteria["contraindications"],
            }},
            definition, "atopic dermatitis",
        )
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["not_applicable_criteria"], ["severity", "treatment_line"])
        self.assertEqual(result["required_criteria"], ["age", "subtype", "contraindications"])

    def test_protocol_match_does_not_use_indication_as_evidence_or_accept_narrower_age(self):
        criteria = {
            "age": "Adults aged 18 years and older",
            "subtype": "Atopic dermatitis",
            "severity": "Moderate-to-severe disease",
            "treatment_line": "Inadequate response to topical therapy",
            "contraindications": "No relevant contraindication to the illustrative regimen",
        }
        no_disease_evidence = assess_protocol_applicability(
            {"age_min": "18 Years", "age_max": None, "conditions": ["Healthy volunteers"],
             "eligibility": "Adults meeting generic protocol criteria. Exclusion Criteria: no relevant contraindication to the illustrative regimen."},
            {"criteria": criteria}, "atopic dermatitis",
        )
        self.assertIn("subtype", no_disease_evidence["missing_criteria"])
        narrower = assess_protocol_applicability(
            {"age_min": "21 Years", "age_max": None, "conditions": ["Atopic dermatitis"],
             "eligibility": "Adults with moderate-to-severe atopic dermatitis and inadequate response to topical therapy. Exclusion Criteria: no relevant contraindication to the illustrative regimen."},
            {"criteria": criteria}, "atopic dermatitis",
        )
        self.assertEqual(narrower["status"], "missing")
        self.assertEqual(narrower["match_status"], "mismatch")
        self.assertTrue(any(x["field"] == "age" for x in narrower["mismatches"]))


    def test_trial_conditions_not_supported_by_title_remain_research_context(self):
        title = "A study of retatrutide in participants with obesity or overweight"
        groups = [
            {"condition": "Obesity", "trials": [{"title": title}]},
            {"condition": "Overweight", "trials": [{"title": title}]},
            {"condition": "Osteoarthritis, Knee", "trials": [{"title": title}]},
            {"condition": "Obstructive Sleep Apnea", "trials": [{"title": title}]},
        ]
        candidates, contexts = _partition_indication_groups(groups)
        self.assertEqual([x["condition"] for x in candidates], ["Obesity", "Overweight"])
        self.assertEqual([x["condition"] for x in contexts], ["Osteoarthritis, Knee", "Obstructive Sleep Apnea"])
        self.assertEqual(_indication_role(candidates[0], candidates),
                         ("therapeutic_indication_candidate", True))
        self.assertEqual(_indication_role(contexts[0], candidates), ("research_context", False))
        provisional = [{"condition": "Epilepsy", "trials": [{"title": "A study of a new treatment"}]}]
        provisional_candidates, _ = _partition_indication_groups(provisional)
        self.assertEqual(_indication_role(provisional_candidates[0], provisional_candidates),
                         ("provisional_registry_condition", False))

    def test_nct_input_reaches_exact_registry_fallback_when_name_search_misses(self):
        nct = "NCT04349072"
        protocol = {
            "identificationModule": {"nctId": nct, "briefTitle": "Mavacamten in obstructive HCM"},
            "statusModule": {"overallStatus": "COMPLETED", "lastUpdatePostDateStruct": {"date": "2024-01-01"}},
            "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE3"]},
            "armsInterventionsModule": {"interventions": [
                {"type": "DRUG", "name": "Mavacamten"}, {"type": "DRUG", "name": "Placebo"}]},
            "conditionsModule": {"conditions": ["Obstructive hypertrophic cardiomyopathy"]},
            "eligibilityModule": {"eligibilityCriteria": "Adults with symptomatic obstructive HCM.",
                                  "minimumAge": "18 Years", "maximumAge": None, "sex": "ALL"},
        }
        snapshot = Snapshot(
            "https://clinicaltrials.gov/api/v2/studies/" + nct,
            "2026-06-03T00:00:00Z", "a" * 64, {"protocolSection": protocol},
        )

        class Client:
            def trial(self, requested):
                if requested != nct:
                    raise ValueError("unexpected NCT")
                return snapshot

            def intervention_search(self, term, page_size):
                raise OSError("name search unavailable")

        client = Client()
        with tempfile.TemporaryDirectory() as tmp:
            identity = commerce.identity(Store(Path(tmp)), client, nct, lambda *args, **kwargs: {"products": []})
        self.assertEqual(identity["status"], "unique_source_candidate")
        self.assertEqual(identity["clinical_search_terms"], ["Mavacamten"])
        report = commerce.registry(
            client, {"label": "Mavacamten", "search_terms": ["Mavacamten"]},
            20, identity, nct,
        )
        self.assertEqual(report["direct_nct_checks"][0]["status"], "exact_drug_match")
        self.assertEqual(report["exact_matches"][0]["nct"], nct)
        self.assertEqual(report["exact_matches"][0]["matched_interventions"], ["Mavacamten"])




    def test_protocol_age_ranges_support_months_and_years(self):
        criteria = {
            "age": "Children aged 6 months to 12 years",
            "subtype": "Epilepsy",
            "severity": None,
            "treatment_line": None,
            "contraindications": None,
        }
        definition = {
            "criteria": criteria,
            "criteria_applicability": {
                "age": "required", "subtype": "required", "severity": "not_applicable",
                "treatment_line": "not_applicable", "contraindications": "not_applicable",
            },
        }
        result = assess_protocol_applicability(
            {"age_min": "6 Months", "age_max": "12 Years",
             "conditions": ["Epilepsy"], "eligibility": "Children with epilepsy."},
            definition, "epilepsy",
        )
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["matched_criteria"], ["age", "subtype"])

    def test_invalid_criterion_applicability_state_remains_unknown(self):
        criteria = {
            "age": "Adults aged 18 years and older", "subtype": "Atopic dermatitis",
            "severity": "Moderate-to-severe disease",
            "treatment_line": "Inadequate response to topical therapy",
            "contraindications": "No relevant contraindication to the illustrative regimen",
        }
        definition = {"criteria": criteria, "criteria_applicability": {
            "age": "maybe", "subtype": "required", "severity": "required",
            "treatment_line": "required", "contraindications": "required",
        }}
        result = assess_protocol_applicability(
            {"cohort_criteria": criteria}, definition, "atopic dermatitis"
        )
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["match_status"], "partial")
        self.assertIn("age", result["missing_criteria"])




    def test_inn_specific_registration_evidence_does_not_bleed_between_options(self):
        page = {"country": "RU", "documents": []}
        snapshot = {
            "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
            "receipt": "receipt-dupilumab", "sha256": "abc", "as_of": "2026-01-01",
            "products": [{"registration": "LP-001", "product": "Dupilumab", "inn": "dupilumab", "status": "Active"}],
            "status_products": [],
        }
        def lookup(name):
            return snapshot if name == "dupilumab" else {
                "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
                "receipt": "receipt-other", "sha256": "def", "as_of": "2026-01-01",
                "products": [], "status_products": [],
            }
        dup = _registration_fact(None, "RU", "dupilumab", page, grls_lookup=lookup)
        mav = _registration_fact(None, "RU", "mavacamten", page, grls_lookup=lookup)
        self.assertEqual(dup["status"], "verified")
        self.assertEqual(dup["value"], "registered_active")
        self.assertEqual(mav["status"], "missing")
        self.assertIsNone(mav["value"])

    def test_indication_cohorts_remain_separate(self):
        from radar.commercial.market_reference import select_distinct
        groups = [
            {"condition": "Atopic dermatitis", "trials": [{"nct": "NCT01859988"}]},
            {"condition": "Obstructive hypertrophic cardiomyopathy", "trials": [{"nct": "NCT04349072"}]},
        ]
        chosen, deferred = select_distinct(groups, 10)
        self.assertEqual(len(chosen), 2)
        self.assertEqual([x["trials"][0]["nct"] for x in chosen], ["NCT01859988", "NCT04349072"])
        self.assertEqual(deferred, [])




    def test_grls_fuzzy_or_wrong_inn_row_is_not_verified(self):
        page = {"country": "RU", "documents": []}
        wrong_snapshot = {
            "status": "snapshot_parsed", "source_url": "https://grls.rosminzdrav.ru/",
            "receipt": "receipt-wrong", "sha256": "abc", "as_of": "2026-01-01",
            "products": [{"registration": "LP-002", "product": "Mavacamten",
                          "inn": "mavacamten", "status": "Active"}],
            "status_products": [],
        }
        result = _registration_fact(None, "RU", "dupilumab", page,
                                    grls_lookup=lambda name: wrong_snapshot)
        self.assertEqual(result["status"], "missing")
        self.assertIsNone(result["value"])




    def test_retatrutide_triumph1_protocol_filters_match_and_subsets_stay_contextual(self):
        criteria = {
            "age": "Adults aged 18 years and older",
            "subtype": "Obesity or overweight without type 2 diabetes",
            "severity": "BMI at least 30 kg/m2 or 27 kg/m2 with comorbidity",
            "treatment_line": "At least one unsuccessful dietary effort",
            "contraindications": "No type 2 diabetes",
        }
        trial = {
            "age_min": "18 Years", "age_max": None,
            "conditions": ["Obesity", "Overweight", "Osteoarthritis, Knee", "Obstructive Sleep Apnea"],
            "eligibility": (
                "Participants without type 2 diabetes who have obesity or overweight with "
                "BMI at least 30 kg/m2 or at least 27 kg/m2 with one comorbidity. "
                "Participants must have made at least one unsuccessful dietary effort. "
                "Exclusion Criteria: history of type 2 diabetes."
            ),
            "enrollment": 2335,
            "source": {"url": "https://clinicaltrials.gov/study/NCT05929066", "source_date": "2026-06-03"},
        }
        result = assess_protocol_applicability(trial, {"criteria": criteria}, "obesity")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["match_status"], "verified")
        self.assertEqual(result["matched_criteria"], [
            "age", "subtype", "severity", "treatment_line", "contraindications"
        ])
        self.assertNotIn("enrollment", result)

    def test_trial_enrollment_is_not_the_russian_eligible_denominator(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            demo_home, live_home = root / "pharmaradar-demo", root / "pharmaradar-live"
            import_demo_profile(demo_home, live_home=live_home)
            visible = _load_cache_bundle(demo_home / "cache", allow_demo_records=True)
            criteria = {
                "age": "Adults aged 18 years and older",
                "subtype": "Atopic dermatitis",
                "severity": "Moderate-to-severe disease",
                "treatment_line": "Inadequate response to topical therapy",
                "contraindications": "No relevant contraindication to the illustrative regimen",
            }
            row = {
                "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
                "discovery": {"cohort": {
                    "age_min": "18 Years", "age_max": None, "conditions": ["Atopic dermatitis"],
                    "eligibility": "Adults with moderate-to-severe atopic dermatitis and inadequate response to topical treatment. Exclusion Criteria: no relevant contraindication to the illustrative regimen.",
                    "cohort_criteria": criteria, "enrollment": 2335,
                    "source": {"url": "https://clinicaltrials.gov/study/NCT01859988", "source_date": "2026-06-03"},
                }},
            }
            result = build_cohort_estimate(
                {"indication": "atopic dermatitis", "territory": "RU", "period": "2026"},
                ["dupilumab"], [], [], {"published_scenarios": []},
                {"actual": {"inputs": {"packs_per_treated_patient_year": {}}}},
                row=row, bundle={"records": visible["records"]}, as_of=date(2026, 12, 5),
            )
            self.assertEqual(result["protocol_applicability"]["status"], "verified")
            self.assertEqual(result["eligible_estimate"]["value"], 800)
            self.assertNotEqual(result["eligible_estimate"]["value"], row["discovery"]["cohort"]["enrollment"])




    def test_mavacamten_without_prepared_card_resolves_through_chembl(self):
        class ChEMBL:
            def get(self, url):
                return SimpleNamespace(
                    payload={
                        "molecules": [{
                            "molecule_chembl_id": "CHEMBL4297517",
                            "pref_name": "MAVACAMTEN",
                            "molecule_synonyms": [{"molecule_synonym": "MYK-461", "syn_type": "RESEARCH_CODE"}],
                        }],
                        "page_meta": {"total_count": 1, "next": None},
                    },
                    reference=lambda: {"url": "https://www.ebi.ac.uk/chembl/explore/compound/CHEMBL4297517",
                                       "source_date": "2026-12-05"},
                )
        result = resolve_molecule(
            ChEMBL(), "mavacamten",
            grls_loader=lambda query, identity_lookup=False: {"products": []},
            crosswalk_path=None,
        )
        self.assertEqual(result["status"], "unique_source_candidate")
        self.assertEqual(result["international_inn_candidate"], "MAVACAMTEN")
        self.assertIn("MAVACAMTEN", result["clinical_search_terms"])
        self.assertEqual(result["chembl"]["exact"][0]["chembl_id"], "CHEMBL4297517")
        code_result = resolve_molecule(
            ChEMBL(), "MYK-461",
            grls_loader=lambda query, identity_lookup=False: {"products": []},
            crosswalk_path=None,
        )
        self.assertEqual(code_result["status"], "unique_source_candidate")
        self.assertEqual(code_result["international_inn_candidate"], "MAVACAMTEN")
        self.assertIn("MYK-461", code_result["clinical_search_terms"])




    def test_trial_count_has_benchmark_provenance_and_is_not_population(self):
        group = {"trials": [
            {"nct": "NCT00000001", "last_update": "2026-06-03",
             "source": {"url": "https://clinicaltrials.gov/study/NCT00000001", "source_date": "2026-06-03"}},
            {"nct": "NCT00000001", "last_update": "2026-06-03",
             "source": {"url": "https://clinicaltrials.gov/study/NCT00000001", "source_date": "2026-06-03"}},
            {"nct": "NCT00000002", "last_update": "2025-01-01",
             "source": {"url": "https://clinicaltrials.gov/study/NCT00000002", "source_date": "2025-01-01"}},
        ]}
        evidence = _trial_count_evidence(group)
        self.assertEqual(evidence["value"], 2)
        self.assertEqual(evidence["status"], "benchmark")
        self.assertEqual(evidence["unit"], "studies")
        self.assertEqual(evidence["country"], "global")
        self.assertEqual(evidence["date"], "2026-06-03")
        self.assertEqual(len(evidence["source"]), 2)
        self.assertIn("never a patient", evidence["method"])




    def test_supported_cohort_range_runs_three_scenarios_without_an_actual_point(self):
        cohort = _cohort()
        cohort["eligible_estimate"].update(value=None, low=80, high=120)
        result = build_revenue_contract(cohort, _funnel(), [_anchor()])
        self.assertIsNone(result["actual_estimate"]["eligible_patients"]["value"])
        scenarios = result["revenue_scenarios"]
        self.assertEqual([row["inputs"]["eligible_patients"]["value"] for row in scenarios], [80, 100, 120])
        self.assertTrue(all(row["inputs"]["eligible_patients"]["status"] == "scenario" for row in scenarios))
        self.assertTrue(all(row["manufacturer_revenue"]["value"] > 0 for row in scenarios))

    def test_cohort_range_without_protocol_match_does_not_fuel_scenarios(self):
        cohort = _cohort()
        cohort["eligible_estimate"].update(value=None, low=80, high=120)
        cohort.pop("protocol_applicability")
        result = build_revenue_contract(cohort, _funnel(), [_anchor()])
        self.assertEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertTrue(all(row["manufacturer_revenue"]["value"] is None for row in result["revenue_scenarios"]))

    def test_protocol_is_not_reported_as_first_missing_without_a_cohort_candidate(self):
        co = _cohort()
        co["eligible_estimate"] = None
        co["eligible_patients"] = {
            "value": None, "unit": "patients_RU", "status": "missing",
            "source": [], "method": "No source-backed Russian cohort count.",
        }
        co["protocol_applicability"] = {
            "status": "missing", "match_status": "partial",
            "missing_criteria": ["age", "severity"],
            "reason": "Protocol applicability cannot be assessed without a target cohort definition.",
        }
        result = build_revenue_contract(co, _funnel(), [_anchor()])
        self.assertNotEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertIsNone(result["benchmarks"]["protocol_unverified_cohort"])




    def test_anchored_cohort_without_protocol_assessment_is_not_promoted(self):
        co = _cohort()
        co.pop("protocol_applicability")
        result = build_revenue_contract(co, _funnel(), [_anchor()])
        self.assertIsNone(result["actual_estimate"]["eligible_patients"]["value"])
        self.assertEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertEqual(result["benchmarks"]["protocol_unverified_cohort"]["status"], "benchmark")




    def test_unanchored_valued_cohort_without_protocol_assessment_is_not_promoted(self):
        co = _cohort()
        co["scope"].pop("anchor_nct")
        co.pop("protocol_applicability")
        result = build_revenue_contract(co, _funnel(), [_anchor()])
        self.assertIsNone(result["actual_estimate"]["eligible_patients"]["value"])
        self.assertEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertEqual(result["benchmarks"]["protocol_unverified_cohort"]["status"], "benchmark")




    def test_conflicting_protocol_evidence_status_cannot_promote_cohort(self):
        co = _cohort()
        co["protocol_applicability"] = {
            "status": "verified", "match_status": "partial",
            "missing_criteria": ["severity"],
            "reason": "Detailed matcher is partial despite an inconsistent top-level status.",
        }
        result = build_revenue_contract(co, _funnel(), [_anchor()])
        self.assertIsNone(result["actual_estimate"]["eligible_patients"]["value"])
        self.assertEqual(result["first_missing_link"]["field"], "protocol_applicability")
        self.assertEqual(result["benchmarks"]["protocol_unverified_cohort"]["status"], "benchmark")




    def test_mavacamten_valor_hcm_protocol_filters_match_independent_cohort(self):
        criteria = {
            "age": "Adults aged 18 years and older",
            "subtype": "Symptomatic obstructive hypertrophic cardiomyopathy",
            "severity": "NYHA class II or III symptomatic disease",
            "treatment_line": "Referred or under active consideration for septal reduction therapy",
            "contraindications": "No prior invasive septal reduction",
        }
        trial = {
            "age_min": "18 Years", "age_max": None,
            "conditions": ["Obstructive hypertrophic cardiomyopathy"],
            "eligibility": (
                "Adults with symptomatic obstructive hypertrophic cardiomyopathy, "
                "NYHA class II or III, LVEF at least 60%, referred or under active "
                "consideration for septal reduction therapy. Exclusion Criteria: "
                "prior invasive septal reduction."
            ),
            "enrollment": 112,
            "source": {"url": "https://clinicaltrials.gov/study/NCT04349072", "source_date": "2025-05-23"},
        }
        result = assess_protocol_applicability(trial, {"criteria": criteria}, "obstructive HCM")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["match_status"], "verified")
        self.assertNotIn("enrollment", result)


if __name__ == "__main__":
    unittest.main()

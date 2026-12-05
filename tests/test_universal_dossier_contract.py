from radar.commercial.preliminary_potential import DOSSIER_STATUSES as STATUSES, build_revenue_contract, evidence_fact


def source(locator):
    return {"url": "https://example.org/evidence", "locator": locator,
            "source_date": "2026-01-01", "sha256": "synthetic-test-receipt"}


def cohort(value=800, low=None, high=None):
    scope = {
        "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
        "territory": "RU", "period": "2026", "as_of": "2026-12-05",
        "population_id": "dupilumab_ad_eligible", "inn_terms": ["dupilumab"],
    }
    estimate = {
        "value": value, "low": value if low is None else low,
        "high": value if high is None else high, "unit": "patients",
        "status": "estimate", "method": "denominator_times_conditional_fractions",
        "formula": "10,000 × 0.8 × 0.4 × 0.25",
        "steps": [{"source": source("denominator"), "source_date": "2026-01-01"},
                  {"source": source("clinical filters"), "source_date": "2026-01-01"}],
    }
    if value is None:
        estimate["low"], estimate["high"] = low, high
    return {"scope": scope, "eligible_estimate": estimate,
            "eligible_patients": {"value": value, "status": "estimate"},
            "protocol_applicability": {"status": "verified", "match_status": "verified",
                                       "unit": "protocol_criteria_match", "country": "RU",
                                       "date": "2026-06-03", "date_precision": "day",
                                       "source": source("protocol"),
                                       "method": "All source-required protocol criteria matched."},
            "first_missing": None}


def funnel(*, actual_pack=True, market_inputs=None, reference_scope=None):
    scope = reference_scope or {
        "inn": "dupilumab", "indication": "atopic dermatitis", "territory": "RU",
        "related_dossier_anchor_nct": "NCT01859988",
        "presentation": "300 mg/2 syringes", "price_registry_id": "RU-123",
    }
    pack = {"value": 13, "status": "estimate", "source": source("regimen"),
            "method": "52-week dosage units divided by pack size.",
            "assumption": "Reference maintenance only; no loading, interruptions, wastage or population assignment.",
            "applicability": "reference_regimen_only", "reference_scope": scope}
    return {
        "actual": {"inputs": {"packs_per_treated_patient_year": pack if actual_pack else None},
                   "reference_scope": scope},
        "scoped_market_funnel": {"basis": "52_week_equivalents", "inputs": market_inputs or {}},
    }


def anchor():
    return {"inn": "dupilumab", "role": "target", "presentation": "300 mg/2 syringes",
            "registry_id": "RU-123", "value_rub": "10000", "source": source("registered ceiling"),
            "source_date": "2026-01-01", "method": "Exact target presentation ceiling, ex VAT."}


def test_evidence_contract_has_only_required_statuses_and_preserves_null():
    assert set(STATUSES) == {"verified", "benchmark", "estimate", "scenario", "missing"}
    missing = evidence_fact(unit="patients_RU", status="missing", country="RU",
                            date="2026", reason="No national denominator.")
    assert missing["value"] is None
    assert missing["status"] == "missing"
    assert missing["country"] == "RU"
    assert missing["date_precision"] == "year"


def test_indirect_estimate_and_registered_ceiling_create_scenarios_not_actual_revenue():
    result = build_revenue_contract(cohort(), funnel(), [anchor()])
    assert result["actual_estimate"]["eligible_patients"]["value"] == 800
    assert result["actual_estimate"]["eligible_patients"]["status"] == "estimate"
    assert result["actual_estimate"]["packs_per_treated_patient_year"]["status"] == "benchmark"
    assert result["actual_estimate"]["packs_per_treated_patient_year"]["assumption"].startswith("Reference maintenance only")
    assert result["actual_estimate"]["annual_manufacturer_revenue"]["value"] is None
    assert result["actual_estimate"]["annual_manufacturer_revenue"]["status"] == "missing"
    assert result["benchmarks"]["registered_ceiling"]["status"] == "benchmark"
    assert [x["scenario_id"] for x in result["revenue_scenarios"]] == ["pessimistic", "base", "optimistic"]
    assert [x["manufacturer_revenue"]["value"] for x in result["revenue_scenarios"]] == [
        1300000.0, 7280000.0, 21060000.0
    ]
    assert all(x["manufacturer_revenue"]["status"] == "scenario" for x in result["revenue_scenarios"])
    assert result["first_missing_link"]["field"] == "access_fraction"


def test_actual_revenue_requires_scoped_net_price_and_pack_evidence():
    scope = {
        "inn": "dupilumab", "indication": "atopic dermatitis", "territory": "RU",
        "related_dossier_anchor_nct": "NCT01859988",
        "presentation": "300 mg/2 syringes", "price_registry_id": "RU-123",
    }
    market_inputs = {
        "access_fraction": {"value": 0.5, "status": "estimate", "source": source("access"),
                            "method": "eligible to accessible"},
        "share_fraction": {"value": 0.2, "status": "estimate", "source": source("share"),
                           "method": "accessible to treated"},
        "packs_per_exposure": {"value": 13, "status": "estimate", "source": source("pack"),
                               "method": "52-week pack coefficient"},
        "net_rub_per_pack": {"value": 10000, "status": "estimate", "source": source("net price"),
                             "method": "manufacturer net price"},
    }
    result = build_revenue_contract(cohort(), funnel(market_inputs=market_inputs), [])
    revenue = result["actual_estimate"]["annual_manufacturer_revenue"]
    assert revenue["status"] == "estimate"
    assert revenue["value"] == 10400000.0
    assert result["first_missing_link"] is None


def test_null_population_never_defaults_to_trial_enrollment_or_standard_1000():
    item = cohort(value=None)
    item["eligible_estimate"] = None
    item["eligible_patients"] = {"value": None, "status": "unknown", "reason": "No eligible cohort."}
    result = build_revenue_contract(item, funnel(), [anchor()])
    assert result["actual_estimate"]["eligible_patients"]["value"] is None
    assert result["first_missing_link"]["field"] == "eligible_patients"
    assert all(x["manufacturer_revenue"]["value"] is None for x in result["revenue_scenarios"])


def test_conflicting_molecule_or_indication_reference_is_not_reused():
    wrong_scope = {
        "inn": "mavacamten", "indication": "hypertrophic cardiomyopathy", "territory": "RU",
        "related_dossier_anchor_nct": "NCT04349072",
        "presentation": "5 mg capsules", "price_registry_id": "RU-999",
    }
    wrong_anchor = {**anchor(), "inn": "mavacamten", "presentation": "5 mg capsules",
                    "registry_id": "RU-999"}
    result = build_revenue_contract(cohort(), funnel(reference_scope=wrong_scope), [wrong_anchor])
    assert result["actual_estimate"]["packs_per_treated_patient_year"]["status"] == "missing"
    assert result["benchmarks"]["registered_ceiling"]["value"] is None
    assert all(x["manufacturer_revenue"]["value"] is None for x in result["revenue_scenarios"])


def test_range_keeps_base_null_instead_of_inventing_a_midpoint():
    item = cohort(value=None, low=700, high=900)
    result = build_revenue_contract(item, funnel(), [anchor()])
    values = [x["manufacturer_revenue"]["value"] for x in result["revenue_scenarios"]]
    assert values[0] is not None
    assert values[1] is None
    assert values[2] is not None
    assert result["first_missing_link"]["field"] == "eligible_patients"

def test_missing_anchor_nct_in_reference_scope_is_not_reused():
    incomplete_scope = {
        "inn": "dupilumab", "indication": "atopic dermatitis", "territory": "RU",
        "related_dossier_anchor_nct": None,
        "presentation": "300 mg/2 syringes", "price_registry_id": "RU-123",
    }
    result = build_revenue_contract(cohort(), funnel(reference_scope=incomplete_scope), [anchor()])
    assert result["actual_estimate"]["packs_per_treated_patient_year"]["status"] == "missing"
    assert result["benchmarks"]["registered_ceiling"]["value"] is None
    assert all(x["manufacturer_revenue"]["value"] is None for x in result["revenue_scenarios"])


def test_protocol_applicability_is_first_missing_link_and_blocks_candidate_count():
    candidate = {
        "value": 800, "low": 800, "high": 800, "unit": "patients",
        "status": "estimate", "source": [{"url": "https://example.org/cohort"}],
        "method": "Synthetic candidate count.",
    }
    co = cohort()
    co["eligible_estimate"] = candidate
    co["protocol_applicability"] = {
        "status": "missing", "match_status": "partial", "matched_criteria": ["age", "subtype"],
        "missing_criteria": ["severity", "treatment_line", "contraindications"],
        "source": {"url": "https://clinicaltrials.gov/study/NCT01859988"},
        "method": "Conservative protocol criteria comparison.",
        "reason": "Protocol criteria are only partially mapped.",
    }
    co["protocol_unverified_candidate"] = {
        "value": 800, "unit": "patients", "status": "benchmark",
        "source": candidate["source"], "method": candidate["method"],
    }
    result = build_revenue_contract(co, funnel(), [anchor()])
    assert result["actual_estimate"]["eligible_patients"]["value"] is None
    assert result["first_missing_link"]["field"] == "protocol_applicability"
    assert result["benchmarks"]["protocol_unverified_cohort"]["value"] == 800
    assert all(x["manufacturer_revenue"]["value"] is None for x in result["revenue_scenarios"])

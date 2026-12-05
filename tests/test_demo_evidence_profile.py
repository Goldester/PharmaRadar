import json
from datetime import date
from pathlib import Path

from radar.commercial.cohort_evidence import _load_cache_bundle, normalize, import_demo_profile
from radar.commercial.cohort_estimate import build_cohort_estimate, select_estimate
from radar.commercial.indication_funnel import scoped_market_funnel
from radar.commercial.preliminary_potential import build_revenue_contract


def fixture_path():
    return Path(__file__).resolve().parents[1] / "examples" / "demo_cohort_evidence.json"


def test_demo_import_creates_a_separate_profile_and_filters_live_profiles(tmp_path):
    home = tmp_path / "pharmaradar-demo"
    result = import_demo_profile(home, live_home=tmp_path / "pharmaradar-live")
    assert result["status"] == "imported"
    assert (home / ".pharmaradar-demo-profile").is_file()
    cache = home / "cache"
    hidden = _load_cache_bundle(cache, allow_demo_records=False)
    visible = _load_cache_bundle(cache, allow_demo_records=True)
    assert hidden["records"] == []
    assert hidden["demo_records_filtered"] > 0
    assert len(visible["records"]) == result["records"]


def test_demo_import_refuses_to_overwrite_live_profile(tmp_path):
    home = tmp_path / "pharmaradar-live"
    home.mkdir()
    try:
        import_demo_profile(home, live_home=home)
    except ValueError:
        pass
    else:
        raise AssertionError("Live profile path must be rejected")


def test_synthetic_chain_and_market_inputs_run_only_in_demo_profile(tmp_path):
    home = tmp_path / "pharmaradar-demo"
    import_demo_profile(home, live_home=tmp_path / "pharmaradar-live")
    visible = _load_cache_bundle(home / "cache", allow_demo_records=True)
    row = {
        "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
        "discovery": {"cohort": {
            "age_min": "18 Years", "age_max": None, "sex": "ALL",
            "conditions": ["Atopic dermatitis"],
            "eligibility": "Inclusion Criteria: adults with moderate-to-severe atopic dermatitis and inadequate response to topical treatment. Exclusion Criteria: protocol-defined contraindications.",
            "cohort_criteria": {
                "age": "Adults aged 18 years and older",
                "subtype": "Atopic dermatitis",
                "severity": "Moderate-to-severe disease",
                "treatment_line": "Inadequate response to topical therapy",
                "contraindications": "No relevant contraindication to the illustrative regimen",
            },
            "source": {"url": "https://clinicaltrials.gov/study/NCT01859988", "id": "NCT01859988"},
        }},
    }
    scope, protocol, definition, direct, chains, audit = normalize(
        row, ["dupilumab"], {"records": visible["records"]}, as_of=date(2026, 12, 5)
    )
    estimate, decisions = select_estimate(scope, direct, chains)
    assert estimate["value"] == 800
    assert scope["protocol_applicability"]["status"] == "verified"
    assert protocol["status"] == "protocol_criteria_verified"
    cohort = {"scope": scope, "criteria": definition["criteria"], "eligible_estimate": estimate}
    market = scoped_market_funnel(cohort, {"records": visible["records"]})
    assert market["status"] == "conditional_estimate"
    result = build_revenue_contract(cohort, {"scoped_market_funnel": market}, [])
    assert result["actual_estimate"]["annual_manufacturer_revenue"]["value"] == 10400000.0
    assert result["actual_estimate"]["annual_manufacturer_revenue"]["status"] == "estimate"
    assert result["usable_in_financial_model"] is False


def test_cohort_evidence_is_not_reused_for_another_indication_or_molecule(tmp_path):
    home = tmp_path / "pharmaradar-demo"
    import_demo_profile(home, live_home=tmp_path / "pharmaradar-live")
    visible = _load_cache_bundle(home / "cache", allow_demo_records=True)
    bundle = {"records": visible["records"]}
    for indication, names in (
        ("asthma", ["dupilumab"]),
        ("atopic dermatitis", ["mavacamten"]),
    ):
        row = {"indication": indication, "anchor_nct": "NCT00000000", "discovery": {}}
        scope, protocol, definition, direct, chains, audit = normalize(
            row, names, bundle, as_of=date(2026, 12, 5)
        )
        assert definition is None
        assert direct == []
        assert chains == []


def test_protocol_criteria_gaps_remain_partial(tmp_path):
    home = tmp_path / "pharmaradar-demo"
    import_demo_profile(home, live_home=tmp_path / "pharmaradar-live")
    visible = _load_cache_bundle(home / "cache", allow_demo_records=True)
    row = {
        "indication": "atopic dermatitis", "anchor_nct": "NCT01859988",
        "discovery": {"cohort": {
            "age_min": "18 Years", "conditions": ["Atopic dermatitis"],
            "eligibility": "Adults with atopic dermatitis. Exclusion Criteria: protocol exclusions.",
            "source": {"url": "https://clinicaltrials.gov/study/NCT01859988"},
        }},
    }
    scope, protocol, definition, direct, chains, audit = normalize(
        row, ["dupilumab"], {"records": visible["records"]}, as_of=date(2026, 12, 5)
    )
    assert definition is not None
    assert scope["protocol_applicability"]["status"] == "missing"
    assert scope["protocol_applicability"]["match_status"] == "partial"
    assert "severity" in scope["protocol_applicability"]["missing_criteria"]


def test_cohort_estimate_withholds_chain_until_protocol_criteria_verified(tmp_path):
    home = tmp_path / "pharmaradar-demo"
    import_demo_profile(home, live_home=tmp_path / "pharmaradar-live")
    visible = _load_cache_bundle(home / "cache", allow_demo_records=True)
    bundle = {"records": visible["records"]}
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
        row=row, bundle=bundle, as_of=date(2026, 12, 5),
    )
    assert result["status"] == "protocol_applicability_unverified"
    assert result["eligible_estimate"] is None
    assert result["protocol_unverified_candidate"]["value"] == 800
    assert result["protocol_applicability"]["status"] == "missing"

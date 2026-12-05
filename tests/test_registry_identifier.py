from types import SimpleNamespace

from radar.commercial.identity_resolution import NCT_ID, resolve_molecule, resolve_trial_identifier


def client_for(interventions, nct="NCT05929066", conditions=None, eligibility=None):
    protocol = {
        "identificationModule": {"nctId": nct, "briefTitle": "Study title"},
        "conditionsModule": {"conditions": conditions or ["Obesity"]},
        "designModule": {"phases": ["PHASE3"]},
        "statusModule": {"overallStatus": "COMPLETED"},
        "eligibilityModule": {"eligibilityCriteria": eligibility or "Adults meeting protocol criteria.",
                              "minimumAge": "18 Years", "maximumAge": None, "sex": "ALL"},
        "armsInterventionsModule": {"interventions": interventions},
    }
    class Client:
        def trial(self, requested):
            assert requested == nct
            return SimpleNamespace(payload={"protocolSection": protocol},
                                   reference=lambda: {"url": "https://clinicaltrials.gov/study/" + nct,
                                                      "source_date": "2026-06-03"})
    return Client()


def test_nct_identifier_resolves_one_non_placebo_intervention():
    result = resolve_trial_identifier(client_for([
        {"type": "DRUG", "name": "Retatrutide"},
        {"type": "DRUG", "name": "Placebo"},
    ]), "NCT05929066")
    assert NCT_ID.fullmatch("NCT05929066")
    assert result["status"] == "unique_source_candidate"
    assert result["clinical_search_terms"] == ["Retatrutide"]
    assert result["identifier_nct"] == "NCT05929066"
    assert result["registry"]["conditions"] == ["Obesity"]


def test_nct_identifier_returns_ambiguity_for_multiple_active_drugs():
    result = resolve_trial_identifier(client_for([
        {"type": "DRUG", "name": "Drug A"},
        {"type": "BIOLOGICAL", "name": "Drug B"},
        {"type": "DRUG", "name": "Placebo"},
    ]), "NCT05929066")
    assert result["status"] == "ambiguous"
    assert result["clinical_search_terms"] == []
    assert len(result["identity_choices"]) == 2


def test_nct_identifier_does_not_infer_drug_from_study_without_intervention():
    result = resolve_trial_identifier(client_for([
        {"type": "OTHER", "name": "Diet and exercise"},
    ]), "NCT05929066")
    assert result["status"] == "unresolved"
    assert result["clinical_search_terms"] == []


def test_nct_source_failure_is_partial_not_a_false_identity():
    class Broken:
        def trial(self, nct):
            raise OSError("ClinicalTrials.gov unavailable")
    result = resolve_trial_identifier(Broken(), "NCT05929066")
    assert result["status"] == "source_unavailable"
    assert result["clinical_search_terms"] == []


def test_retatrutide_trial_identifiers_do_not_collapse_triumph1_and_triumph4():
    interventions = [
        {"type": "DRUG", "name": "Retatrutide"},
        {"type": "DRUG", "name": "Placebo"},
    ]
    triumph1 = resolve_trial_identifier(
        client_for(interventions, nct="NCT05929066"), "NCT05929066"
    )
    triumph4 = resolve_trial_identifier(
        client_for(interventions, nct="NCT05931367"), "NCT05931367"
    )
    assert triumph1["registry"]["nct"] == "NCT05929066"
    assert triumph4["registry"]["nct"] == "NCT05931367"
    assert triumph1["identity_mapping"]["nct"] != triumph4["identity_mapping"]["nct"]


def test_unprepared_molecule_mavacamten_uses_the_same_generic_identifier_path():
    result = resolve_trial_identifier(client_for([
        {"type": "DRUG", "name": "Mavacamten"},
        {"type": "DRUG", "name": "Placebo"},
    ], nct="NCT04349072", conditions=["Obstructive hypertrophic cardiomyopathy"],
       eligibility="Adults with symptomatic obstructive hypertrophic cardiomyopathy eligible for septal reduction therapy. Exclusion Criteria: protocol exclusions."),
       "NCT04349072")
    assert result["status"] == "unique_source_candidate"
    assert result["clinical_search_terms"] == ["Mavacamten"]
    assert result["registry"]["nct"] == "NCT04349072"


def test_unmapped_research_code_is_forwarded_as_literal_registry_search():
    class EmptyRegistrySearch:
        def get(self, url):
            return SimpleNamespace(
                payload={"molecules": [], "page_meta": {"total_count": 0}},
                reference=lambda: {"url": url, "source_date": "2026-06-03"},
            )
    result = resolve_molecule(
        EmptyRegistrySearch(), "LY3437943",
        grls_loader=lambda query, identity_lookup=False: {"products": []},
        crosswalk_path=None,
    )
    assert result["status"] == "literal_registry_search_only"
    assert result["clinical_search_terms"] == ["LY3437943"]
    assert result["search_query"] == "LY3437943"


def test_dupilumab_atopic_dermatitis_uses_exact_applicable_nct():
    result = resolve_trial_identifier(client_for([
        {"type": "BIOLOGICAL", "name": "Dupilumab"},
        {"type": "BIOLOGICAL", "name": "Placebo"},
    ], nct="NCT01859988", conditions=["Atopic dermatitis"],
       eligibility="Adults with moderate-to-severe atopic dermatitis and inadequate response to topical treatment. Exclusion Criteria: protocol exclusions."),
       "NCT01859988")
    assert result["status"] == "unique_source_candidate"
    assert result["clinical_search_terms"] == ["Dupilumab"]
    assert result["registry"]["nct"] == "NCT01859988"
    assert result["registry"]["conditions"] == ["Atopic dermatitis"]

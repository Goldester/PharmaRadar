"""Synthetic tests for the review recording boundary (not actual financial approval)."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from radar.commercial import direct_review
from pharmaradar.review_approval import CHECKS, record_approval, identity_current
from radar.commercial.dossier import candidate_approval_digest, identity_approval_digest


def packet():
    return {"schema_version":1,"candidate":{"label":"synthetic","indication":"Synthetic condition","nct":"NCT00000001",
            "registry_match":{"source":{"sha256":"synthetic"}},"discovery":{"cohort":{"age":"adult"}},
            "review_decisions":{"nct":"NCT00000001","assumptions":{}},"identity_review":{"status":"pending"},
            "review":{"status":"pending"}},"patient_forecast":{"inputs":{"eligible":None}}}


def identity_record():
    return {"reviewer":"Test reviewer A","reviewed_at":"2026-01-01","rationale":"Synthetic check",
            "evidence_locator":"synthetic locator",**{key:True for key in CHECKS}}


def commercial_record():
    return {"reviewer":"Test reviewer B","reviewed_at":"2026-01-02","rationale":"Synthetic assumptions check","assumptions_confirmed":True}


class ReviewApprovalTests(unittest.TestCase):
    def test_two_gates_and_preserved_inputs(self):
        p=packet(); saved=deepcopy(p)
        a=record_approval(p,"identity",identity_record())
        self.assertEqual(p,saved)
        self.assertEqual(a["candidate"]["review"]["status"],"pending")
        self.assertTrue(identity_current(a))
        self.assertEqual(a["candidate"]["identity_review"]["approved_evidence_sha256"],identity_approval_digest(a))
        b=record_approval(a,"commercial",commercial_record())
        self.assertEqual(b["candidate"]["review"]["approved_input_sha256"],candidate_approval_digest(b))
        self.assertEqual(b["patient_forecast"],p["patient_forecast"])
        b["patient_forecast"]["inputs"]["eligible"]=10
        self.assertNotEqual(b["candidate"]["review"]["approved_input_sha256"],candidate_approval_digest(b))
        self.assertTrue(identity_current(b))
        a2=record_approval(b,"identity",identity_record())
        self.assertEqual(a2["candidate"]["review"],{"status":"pending"})

    def test_stale_identity_and_unconfirmed_gates(self):
        p=packet()
        with self.assertRaises(ValueError): record_approval(p,"commercial",commercial_record())
        with self.assertRaises(ValueError): record_approval(p,"identity",{**identity_record(),CHECKS[0]:False})
        a=record_approval(p,"identity",identity_record())
        a["candidate"]["discovery"]["cohort"]["age"]="changed"
        self.assertFalse(identity_current(a))
        with self.assertRaises(ValueError): record_approval(a,"commercial",commercial_record())

    def test_invalid_date_and_test_fixture(self):
        p=packet()
        with self.assertRaises(ValueError): record_approval(p,"identity",{**identity_record(),"reviewed_at":"20260101"})
        p["test_fixture"]=True
        with self.assertRaises(ValueError): record_approval(p,"identity",identity_record())


    def test_clinical_replay_uses_the_original_focus_aliases_and_query_budget(self):
        previous = {"replay_config": {
            "page_size": 20, "max_queries": 6, "molecule_terms": ["ralinepag", "ralinepag hydrochloride"],
            "focus_condition": "pulmonary arterial hypertension", "focus_aliases": [],
        }}
        client = object()
        with patch.object(direct_review, "discover", return_value={"status": "ok"}) as replay:
            result = direct_review._replay_discovery(
                client, "NCT03626688", previous, ["ralinepag", "ralinepag hydrochloride"],
                "pulmonary arterial hypertension", 20,
            )
        self.assertEqual(result["status"], "ok")
        replay.assert_called_once_with(
            client, "NCT03626688", 20, 6, molecule_terms=["ralinepag", "ralinepag hydrochloride"],
            focus_condition="pulmonary arterial hypertension", focus_aliases=[],
        )

    def test_clinical_replay_rejects_missing_or_changed_query_configuration(self):
        with self.assertRaisesRegex(ValueError, "no immutable replay configuration"):
            direct_review._replay_discovery(
                object(), "NCT03626688", {}, ["ralinepag"],
                "pulmonary arterial hypertension", 20,
            )
        previous = {"replay_config": {
            "page_size": 20, "max_queries": 6, "molecule_terms": ["ralinepag"],
            "focus_condition": "pulmonary arterial hypertension", "focus_aliases": [],
        }}
        with self.assertRaisesRegex(ValueError, "differs from the original discovery focus"):
            direct_review._replay_discovery(
                object(), "NCT03626688", previous, ["ralinepag"],
                "another indication", 20,
            )


    def test_direct_selection_rejects_molecule_nct_indication_and_evidence_changes(self):
        source = {"url": "https://example.org/receipt", "sha256": "a" * 64}
        candidate = {
            "label": "osimertinib", "nct": "NCT07363252", "indication": "EGFR-mutated NSCLC",
            "molecule_id": None, "ranking_provenance": None,
            "selection_provenance": {
                "schema": direct_review.SCHEMA, "source": "user_query",
                "query": "osimertinib", "search_terms": ["osimertinib"],
                "nct": "NCT07363252", "indication": "EGFR-mutated NSCLC",
                "draft_sha256": "b" * 64, "registry_source": deepcopy(source),
                "cohort_source": deepcopy(source),
            },
            "identity_resolution": {
                "review_status": "pending", "clinical_search_terms": ["osimertinib"],
            },
            "registry_match": {
                "exact_match": True, "nct": "NCT07363252", "source": deepcopy(source),
                "conditions": ["EGFR-mutated NSCLC"],
                "matched_search_terms": ["osimertinib"], "matched_interventions": ["osimertinib"],
                "matched_intervention_types": ["DRUG"],
            },
            "discovery": {
                "review_triage": {"focus_condition": "EGFR-mutated NSCLC"},
                "cohort": {
                    "nct": "NCT07363252", "source": deepcopy(source),
                    "conditions": ["EGFR-mutated NSCLC"],
                    "interventions": [{"type": "DRUG", "name": "osimertinib"}],
                },
            },
        }
        direct_review.validate_direct_selection(candidate)
        for mutate in (
            lambda item: item.update(label="gefitinib"),
            lambda item: item.update(nct="NCT00000001"),
            lambda item: item.update(indication="Small-cell lung cancer"),
            lambda item: item["registry_match"]["source"].update(sha256="c" * 64),
            lambda item: item["identity_resolution"].update(clinical_search_terms=["gefitinib"]),
        ):
            changed = deepcopy(candidate)
            mutate(changed)
            with self.assertRaises(ValueError):
                direct_review.validate_direct_selection(changed)

    def test_identity_replay_allows_only_same_failed_chembl_query_to_be_offline_miss(self):
        original = {
            "schema": "pharmaradar.commercial.identity_resolution.v1",
            "query": "осимертиниб",
            "status": "unresolved",
            "clinical_search_terms": ["osimertinib"],
            "errors": [
                {"source": "ChEMBL", "query": "osimertinib",
                 "error": "www.ebi.ac.uk · истекло время ожидания ответа"},
                {"source": "ChEMBL", "query": "osimerthinib",
                 "error": "www.ebi.ac.uk · Повторные сбои поставщика. Повтори этап позднее."},
            ],
        }
        replayed = deepcopy(original)
        for row in replayed["errors"]:
            row["error"] = "No cached response; offline mode"
        self.assertTrue(direct_review._replayed_identity(original, replayed))

        # SourceClient may decorate the same offline miss with the ChEMBL host.
        prefixed_offline = deepcopy(original)
        for row in prefixed_offline["errors"]:
            row["error"] = "www.ebi.ac.uk · No cached response; offline mode"
        self.assertTrue(direct_review._replayed_identity(original, prefixed_offline))

        semantic_conflict = deepcopy(original)
        semantic_conflict["errors"][0]["error"] = "ChEMBL ID did not confirm the crosswalk's international INN"
        semantic_replay = deepcopy(semantic_conflict)
        semantic_replay["errors"][0]["error"] = "No cached response; offline mode"
        self.assertFalse(direct_review._replayed_identity(semantic_conflict, semantic_replay))

        changed_query = deepcopy(replayed)
        changed_query["errors"][0]["query"] = "other molecule"
        self.assertFalse(direct_review._replayed_identity(original, changed_query))

        changed_source = deepcopy(replayed)
        changed_source["errors"][0]["source"] = "ClinicalTrials.gov"
        self.assertFalse(direct_review._replayed_identity(original, changed_source))

        changed_error_kind = deepcopy(replayed)
        changed_error_kind["errors"][0]["error"] = "ChEMBL ID did not confirm the crosswalk"
        self.assertFalse(direct_review._replayed_identity(original, changed_error_kind))

        changed_identity = deepcopy(replayed)
        changed_identity["clinical_search_terms"] = ["another molecule"]
        self.assertFalse(direct_review._replayed_identity(original, changed_identity))

        changed_status = deepcopy(replayed)
        changed_status["status"] = "unique_source_candidate"
        self.assertFalse(direct_review._replayed_identity(original, changed_status))

        successful_replay = deepcopy(replayed)
        successful_replay["errors"] = []
        successful_replay["chembl"] = {"exact": [{"chembl_id": "CHEMBL123"}]}
        self.assertFalse(direct_review._replayed_identity(original, successful_replay))


if __name__=="__main__": unittest.main()

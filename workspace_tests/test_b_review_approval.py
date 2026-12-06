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


if __name__=="__main__": unittest.main()

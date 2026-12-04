import unittest
from radar.commercial.label_dossiers import build_label_dossiers


def label(text, **extra):
    row = dict(identity_scope="exact_active_ingredient_candidate", active_ingredients=["unindexed substance"],
               set_id="fixture", version="1", url="https://example.invalid/label", source_date="2025-01-01",
               source=dict(sha256="a"*64), indication_text_candidates=[text])
    row.update(extra)
    return row


def result(*records, trials=(), status="source_unavailable"):
    return dict(indication_dossiers=list(trials), registry_coverage=dict(status=status),
                label_evidence=dict(records=list(records), status="found" if records else "source_unavailable"))


class LabelDossierTest(unittest.TestCase):
    def test_unindexed_drug_without_nct(self):
        out = build_label_dossiers(result(label("X is indicated for the treatment of arbitrary disease.")))
        r = out["dossiers"][0]
        self.assertEqual(r["indication"], "arbitrary disease")
        self.assertIsNone(r["anchor_nct"])
        self.assertIsNone(r["financial_inputs"])
        self.assertEqual(r["registry_coverage"]["status"], "source_unavailable")
        self.assertFalse(r["usable_in_financial_model"])

    def test_label_only_extra_indication_and_existing_registry(self):
        out = build_label_dossiers(result(label("X is indicated to treat disease A."), label("X is indicated to treat disease B."),
                                           trials=[dict(indication="disease A", anchor_nct="NCT00000001")]))
        self.assertEqual([r["indication"] for r in out["dossiers"]], ["disease B"])
        self.assertEqual(len(out["topics"]),2)

    def test_complex_and_combination_not_promoted(self):
        out = build_label_dossiers(result(label("X is indicated to treat disease A and disease B."),
             label("X is indicated to treat disease C.",identity_scope="combination_context_only"),
             label("X is indicated to treat disease D.",source_date=None)))
        self.assertFalse(out["dossiers"])
        self.assertEqual(len(out["topics"]),2)
        self.assertTrue(all(c["flags"] for c in out["topics"]))

    def test_explicit_scope_without_sources(self):
        out = build_label_dossiers(result(),requested_indication="new condition")
        self.assertEqual(out["dossiers"][0]["evidence_basis"],"user_requested_unverified_scope")
        self.assertIsNone(out["dossiers"][0]["anchor_nct"])
        self.assertFalse(build_label_dossiers(result(),requested_indication="new condition",requested_nct="NCT00000001")["dossiers"])

    def test_dedup_and_budget(self):
        a=label("X is indicated to treat disease A.")
        out=build_label_dossiers(result(a,a,label("X is indicated to treat disease B.")),max_topics=1)
        self.assertEqual(len(out["topics"]),2)
        self.assertEqual(len(out["dossiers"]),1)
        self.assertEqual(out["deferred_topics"],1)

    def test_generic_name_only_and_empty(self):
        self.assertFalse(build_label_dossiers(result(label("X is indicated to treat disease A.",identity_scope="generic_name_only")))["dossiers"])
        self.assertFalse(build_label_dossiers(result())["dossiers"])


if __name__ == "__main__": unittest.main()

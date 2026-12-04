"""Synthetic regression cases for the generic numeric evidence boundary."""
from datetime import date
import unittest

from radar.commercial.numeric_evidence import extract_numbers, prepare_import
from radar.commercial.cohort_evidence import CRITERIA, SCHEMA, normalize

TODAY = date(2026, 12, 1)
RECEIPT = dict(url="https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=fixture",
               retrieved_at="2026-12-01T00:00:00Z", sha256="a"*64)
PUBLICATION = dict(url="https://europepmc.org/article/MED/123456", publication_year="2025")


class NumericEvidenceTest(unittest.TestCase):
    def extract(self, abstract, metric="clinical_eligibility", scope="RU_SEARCH"):
        return extract_numbers(abstract, PUBLICATION, dict(metric=metric, scope=scope, query="synthetic"),
                               RECEIPT)

    def fixture(self, abstract="Russia had 123 patients.", metric="clinical_eligibility",
                scope="RU_SEARCH", **overrides):
        rows = self.extract(abstract, metric, scope)
        hit = rows[-1]
        research = dict(indication="Arbitrary condition", molecule_terms=["Arbitrary molecule"],
                        publications=[dict(PUBLICATION, numeric_candidates=rows)])
        review = dict(candidate_id=hit["id"], source_sha256=RECEIPT["sha256"],
                      inn="Arbitrary molecule", indication="Arbitrary condition", period="2024",
                      metric="eligible_prevalent_patients", field="eligible_count",
                      population_id="synthetic cohort", criteria={k: "synthetic "+k for k in CRITERIA},
                      reviewer="Synthetic reviewer", reviewed_at="2026-01-01",
                      method="Synthetic direct count", source_locator="Abstract",
                      population_evidence="Synthetic cohort", geography_evidence="Synthetic RU",
                      denominator_evidence="Synthetic denominator", period_evidence="Synthetic 2024",
                      metric_definition="Synthetic count", source_checked=True, identity_confirmed=True,
                      cohort_match=True, national_ru_scope=True, unit_confirmed=True, period_confirmed=True,
                      denominator_confirmed=True, direct_eligible_count=True)
        review.update(overrides)
        return research, review, hit

    def test_count_and_no_sentence_in_sidecar(self):
        research, review, hit = self.fixture("Russia had 1 234 patients.")
        self.assertEqual(hit["numeric_hint"], "1234")
        self.assertEqual(hit["unit_family"], "patients")
        self.assertNotIn("quote", hit)
        self.assertNotIn("context", hit)
        self.assertFalse(hit["usable_in_financial_model"])
        out = prepare_import(research, review, today=TODAY)
        self.assertEqual(out["schema"], SCHEMA)
        self.assertEqual(out["records"][0]["value"], 1234)
        self.assertEqual(out["records"][0]["source_date"], "2025")
        self.assertEqual(out["records"][0]["period"], "2024")
        self.assertTrue(out["target_definition_required"])
        self.assertFalse(out["usable_in_financial_model"])

    def test_range_ambiguous_grouped_and_rate_never_import(self):
        for abstract in ("Russia had 1,234 patients.", "Russia had 10–20 patients.",
                         "Russia had approximately 20 patients.", "Russia had 20 patients/1000."):
            with self.subTest(abstract=abstract):
                research, review, hit = self.fixture(abstract)
                self.assertTrue(hit["flags"])
                with self.assertRaises(ValueError):
                    prepare_import(research, review, today=TODAY)

    def test_percentage_denominator_and_foreign_context(self):
        research, review, hit = self.fixture("Russia reported access of 12.5%.", "access_and_share",
                    field="access_fraction", basis="52_week_equivalents",
                    denominator_population_id="synthetic cohort", numerator_population_id="accessible")
        row = prepare_import(research, review, today=TODAY)["records"][0]
        self.assertEqual(row["value"], .125)
        self.assertEqual(row["unit"], "fraction_of_eligible")
        review["denominator_population_id"] = "other"
        with self.assertRaises(ValueError):
            prepare_import(research, review, today=TODAY)
        research, review, _ = self.fixture("Russia reported 20 patients.", scope="GLOBAL_REGIMEN_CONTEXT")
        with self.assertRaises(ValueError):
            prepare_import(research, review, today=TODAY)

    def test_observation_year_and_receipt_mismatch(self):
        research, review, hit = self.fixture()
        for patch in (dict(period="2026"), dict(source_sha256="b"*64), dict(cohort_match=False),
                      dict(inn="Other substance"), dict(field="net_rub_per_pack")):
            with self.subTest(patch=patch):
                with self.assertRaises(ValueError):
                    prepare_import(research, dict(review, **patch), today=TODAY)

    def test_episode_is_not_patient(self):
        research, review, hit = self.fixture("Russia had 90 episodes.")
        with self.assertRaises(ValueError):
            prepare_import(research, review, today=TODAY)
        review.update(metric="eligible_episodes", annual_flow_confirmed=True)
        row = prepare_import(research, review, today=TODAY)["records"][0]
        self.assertEqual(row["unit"], "episodes_per_year")
        self.assertEqual(row["value"], 90)

    def test_explicit_annual_flow_is_not_stock(self):
        research, review, hit = self.fixture("Russia had 90 courses per year.")
        self.assertEqual(hit["unit_family"], "courses_per_year")
        self.assertFalse(hit["flags"])
        with self.assertRaises(ValueError):
            prepare_import(research, review, today=TODAY)
        review.update(metric="eligible_courses", annual_flow_confirmed=True)
        row = prepare_import(research, review, today=TODAY)["records"][0]
        self.assertEqual(row["unit"], "courses_per_year")

    def test_grouped_decimal_not_partial_integer(self):
        research, review, hit = self.fixture("Russia had 1 234.00 patients.")
        self.assertEqual(hit["numeric_hint"], "1234.00")
        self.assertEqual(prepare_import(research, review, today=TODAY)["records"][0]["value"], 1234)
        research, review, hit = self.fixture("Russia had 1 23 patients.")
        self.assertTrue(hit["flags"])
        with self.assertRaises(ValueError):
            prepare_import(research, review, today=TODAY)

    def test_market_research_attaches_numeric_candidates_with_receipt(self):
        from radar.commercial.discovery import market_research
        from radar.commercial.sources import Snapshot, SourceError
        class Client:
            def literature(self, query, page_size):
                if "procurement" in query:
                    raise SourceError("Synthetic outage")
                return Snapshot(RECEIPT["url"], RECEIPT["retrieved_at"], RECEIPT["sha256"], {
                    "hitCount": 1, "resultList": {"result": [
                        dict(source="MED", id="123456", title="Synthetic drug study",
                             pubYear="2025", abstractText="Russia had 123 patients. Access was 12.5%.")]}
                })
        result = market_research(Client(), "Arbitrary condition", ["Arbitrary molecule"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["publications"]), 1)
        self.assertEqual(result["numeric_candidate_count"], 6)
        self.assertTrue(all(c["source"]["sha256"] == RECEIPT["sha256"] and
                            c["usable_in_financial_model"] is False
                            for c in result["publications"][0]["numeric_candidates"]))
        self.assertNotIn("abstractText", result["publications"][0])

    def test_replay_does_not_create_definition(self):
        research, review, hit = self.fixture()
        bundle = prepare_import(research, review, today=TODAY)
        row = dict(indication="Arbitrary condition", anchor_nct="NCT00000001")
        _, _, definition, direct, _, _ = normalize(row, ["Arbitrary molecule"], bundle,
                                                  as_of=TODAY, observation_year=2024)
        self.assertIsNone(definition)
        self.assertFalse(direct)
        observed = bundle["records"][0]
        bundle["records"].append(dict(observed, kind="target_definition",
                                      clinical_scope="drug_specific_market_eligibility"))
        scope, _, definition, direct, _, _ = normalize(row, ["Arbitrary molecule"], bundle,
                                                      as_of=TODAY, observation_year=2024)
        self.assertIsNotNone(definition)
        self.assertEqual(direct[0]["value"], 123)
        self.assertEqual(scope["period"], "2024")


if __name__ == "__main__":
    unittest.main()

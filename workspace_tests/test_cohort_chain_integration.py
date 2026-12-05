"""Reviewed population-chain assembly; synthetic fixtures only."""
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pharmaradar import commerce
from radar.commercial.cohort_evidence import (
    CRITERIA, DEFINITION_CHECKS, DEFINITION_REVIEW_SCHEMA, SCHEMA,
    normalize, prepare_definition_import,
)
from radar.commercial.cohort_estimate import select_estimate


TODAY = date.today()
YEAR = str(TODAY.year)
INN = "Synthetic arbitrary INN"
INDICATION = "Arbitrary beta condition"
CRITERIA_VALUE = {name: "Synthetic " + name for name in CRITERIA}


def fixture():
    common = dict(
        inn=INN, indication=INDICATION, territory="RU", period=YEAR,
        status="estimate", source_date=YEAR, method="Synthetic only",
        source={"url": "https://example.invalid/synthetic", "locator": "Synthetic table"},
    )
    definition = dict(
        common, kind="target_definition", population_id="eligible",
        metric="eligible_prevalent_patients", unit="patients",
        clinical_scope="drug_specific_market_eligibility",
        criteria=dict(CRITERIA_VALUE),
    )
    base = dict(
        common, kind="population_count", population_id="disease-stock",
        metric="population_count", unit="patients",
        population_basis="prevalent_patient_stock", value=1000,
    )
    def transition(parent, child, fraction, *, criteria=None):
        row = dict(
            common, kind="clinical_filter", population_id=child,
            denominator_population_id=parent, numerator_population_id=child,
            metric="clinical_eligibility_filter", unit="fraction",
            low=fraction, high=fraction,
            filter_basis="conditional_clinical_eligibility",
        )
        if criteria is not None:
            row["criteria"] = dict(criteria)
        return row
    filters = [
        transition("disease-stock", "severity-subgroup", "0.4"),
        transition("severity-subgroup", "eligible", "0.25", criteria=CRITERIA_VALUE),
    ]
    row = dict(
        indication=INDICATION, anchor_nct="NCT00000001",
        discovery={"cohort": {"nct": "NCT00000001"}, "evidence_candidates": []},
    )
    return row, [definition, base, *filters]


def estimate(row, records):
    target, _, _, direct, chains, audit = normalize(
        row, [records[0]["inn"] if records else INN], {"schema": SCHEMA, "records": records}, as_of=TODAY
    )
    value, selection_audit = select_estimate(target, direct, chains)
    return value, audit + selection_audit


class CohortChainIntegrationTests(unittest.TestCase):
    def test_arbitrary_indications_use_exact_reviewed_denominator_chain(self):
        for inn, indication in (
            ("синтетический А", "Arbitrary oncology condition"),
            ("синтетический Б", "Arbitrary metabolic condition"),
            ("Synthetic C", "Arbitrary rare condition"),
        ):
            with self.subTest(indication=indication):
                row, records = fixture()
                records[0]["inn"] = inn
                for record in records[1:]:
                    record["inn"] = inn
                row["indication"] = indication
                for record in records:
                    record["indication"] = indication
                value, audit = estimate(row, records)
                self.assertEqual(value["value"], 100)
                self.assertEqual(len(value["steps"]), 3)
                self.assertEqual(value["method"], "denominator_times_conditional_fractions")
                self.assertTrue(any(x.get("kind") == "assembled_chain" and x.get("path_count") == 1 for x in audit))

    def test_scope_and_transition_mismatches_fail_closed(self):
        mutations = (
            (1, {"population_basis": "annual_diagnoses"}),
            (1, {"territory": "US"}),
            (2, {"period": str(TODAY.year - 1)}),
            (2, {"denominator_population_id": "other"}),
            (2, {"filter_basis": "access_fraction"}),
            (3, {"criteria": {"age": "different"}}),
            (3, {"status": "candidate"}),
            (3, {"high": "1.1"}),
            (3, {"inn": "Different molecule"}),
        )
        for index, change in mutations:
            with self.subTest(change=change):
                row, records = fixture()
                records[index].update(change)
                self.assertIsNone(estimate(row, records)[0])

    def test_missing_definition_and_conflicting_paths_do_not_produce_midpoint(self):
        row, records = fixture()
        value, _ = estimate(row, records[1:])
        self.assertIsNone(value)
        row, records = fixture()
        records.append(dict(records[-1], low="0.5", high="0.5"))
        self.assertIsNone(estimate(row, records)[0])

    def test_direct_exact_count_precedes_assembled_chain(self):
        row, records = fixture()
        records.append(dict(
            records[0], kind="direct", value=17,
            status="verified", source=dict(records[0]["source"]),
        ))
        value, audit = estimate(row, records)
        self.assertEqual(value["value"], 17)
        self.assertTrue(any(x.get("kind") == "denominator_chain" and x.get("decision") == "reference_only" for x in audit))

    def test_definition_review_import_is_scoped_dated_and_not_financial_approval(self):
        packet = dict(
            schema=DEFINITION_REVIEW_SCHEMA, inn=INN, indication=INDICATION,
            territory="RU", period=YEAR, population_id="eligible",
            metric="eligible_prevalent_patients", unit="patients",
            clinical_scope="drug_specific_market_eligibility",
            criteria=dict(CRITERIA_VALUE),
            source={"url": "https://example.invalid/synthetic", "locator": "Section 2, Table 1", "sha256": "a" * 64},
            source_date=YEAR, method="Synthetic expert transcription",
            reviewer="Synthetic reviewer", reviewed_at=TODAY.isoformat(),
            rationale="Synthetic only; exact criteria checked against the cited source.",
            checks={name: True for name in DEFINITION_CHECKS},
        )
        prepared = prepare_definition_import(packet, resolved_names=[INN], indication=INDICATION, today=TODAY)
        record = prepared["records"][0]
        self.assertEqual(record["kind"], "target_definition")
        self.assertEqual(record["status"], "verified")
        self.assertFalse(prepared["usable_in_financial_model"])
        self.assertFalse(prepared["target_definition_required"])
        bad = deepcopy(packet)
        bad["source"]["url"] = "http://example.invalid/source"
        with self.assertRaises(ValueError):
            prepare_definition_import(bad, resolved_names=[INN], indication=INDICATION, today=TODAY)
        bad = deepcopy(packet)
        bad["period"] = str(TODAY.year - 1)
        with self.assertRaises(ValueError):
            prepare_definition_import(bad, resolved_names=[INN], indication=INDICATION, today=TODAY)

    def test_commerce_review_operation_uses_resolved_identity(self):
        packet = {
            "schema": DEFINITION_REVIEW_SCHEMA, "inn": INN, "indication": INDICATION,
            "territory": "RU", "period": YEAR, "population_id": "eligible",
            "metric": "eligible_prevalent_patients", "unit": "patients",
            "clinical_scope": "drug_specific_market_eligibility", "criteria": dict(CRITERIA_VALUE),
            "source": {"url": "https://example.invalid/synthetic", "locator": "Section 2"},
            "source_date": YEAR, "method": "Synthetic expert transcription",
            "reviewer": "Synthetic reviewer", "reviewed_at": TODAY.isoformat(),
            "rationale": "Synthetic only", "checks": {name: True for name in DEFINITION_CHECKS},
        }
        op = SimpleNamespace(
            kind="review", live=False, operation="cohort-definition-review",
            payload=packet, query=INN, indication=INDICATION,
        )
        job = SimpleNamespace(progress=lambda *_: None)
        with TemporaryDirectory() as tmp:
            store = SimpleNamespace(home=Path(tmp))
            with (
                patch("pharmaradar.commerce.Network"),
                patch("pharmaradar.commerce.Client"),
                patch("pharmaradar.commerce.links.grls_adapter", return_value=object()),
                patch("pharmaradar.commerce.identity", return_value={
                    "clinical_search_terms": [INN], "russian_inn_candidate": INN,
                }),
            ):
                result = commerce.run(store, op, job)
        self.assertEqual(result["records"][0]["kind"], "target_definition")
        self.assertFalse(result["usable_in_financial_model"])


if __name__ == "__main__":
    unittest.main()

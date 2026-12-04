"""Offline synthetic tests; no external datasets, source calls, or approvals created."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from radar.commercial import identity_resolution as ids, dossier
from radar.commercial.sources import Snapshot, SourceError
from radar.commercial.patient_forecast import calculate_forecast
from pharmaradar.commerce import interface_contract


class FakeChEMBL:
    def __init__(self, name, ident="CHEMBL99999999", *, fail=False, conflict=False):
        self.name, self.ident, self.fail, self.conflict = name, ident, fail, conflict
        self.queries = []

    def get(self, url):
        if self.fail:
            raise SourceError("Synthetic offline source")
        parsed = urlsplit(url)
        query = parse_qs(parsed.query).get("q", [""])[0]
        self.queries.append(query)
        row = dict(molecule_chembl_id=self.ident, pref_name=self.name,
                   molecule_synonyms=[])
        rows = [row] if query == self.name else []
        if self.conflict and rows:
            rows += [dict(row, molecule_chembl_id="CHEMBL99999998")]
        data = dict(molecules=rows, page_meta=dict(total_count=len(rows), next=None))
        if not query:
            data = row
        return Snapshot(url, "2026-01-01T00:00:00Z", "a"*64, data)


def no_grls(*args, **kwargs):
    return dict(status="not_installed", products=[])


class IdentityTest(unittest.TestCase):
    def test_three_russian_spellings(self):
        for russian, latin in (("мацитентан", "macitentan"),
                              ("канакинумаб", "canakinumab"),
                              ("рисдиплам", "risdiplam")):
            with self.subTest(russian=russian):
                client = FakeChEMBL(latin)
                out = ids.resolve_molecule(client, russian, grls_loader=no_grls, crosswalk_path=None)
                self.assertEqual(out["status"], "unique_source_candidate")
                self.assertEqual(out["clinical_search_terms"][0], latin)
                self.assertEqual(out["russian_inn_candidate"], russian)
                self.assertEqual(out["review_status"], "pending")

    def test_ambiguity_stops(self):
        out = ids.resolve_molecule(FakeChEMBL("macitentan", conflict=True), "мацитентан",
                                   grls_loader=no_grls, crosswalk_path=None)
        self.assertEqual(out["status"], "ambiguous")
        self.assertEqual(out["clinical_search_terms"], [])

    def test_local_crosswalk_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "crosswalk.json"
            path.write_text(json.dumps({"schema": ids.CROSSWALK_SCHEMA, "records": [
                {"russian_inn": "пример", "international_inn": "example",
                 "chembl_id": "CHEMBL99999999",
                 "sources": [{"url": "https://example.invalid", "locator": "synthetic"}]}
            ]}), encoding="utf8")
            out = ids.resolve_molecule(FakeChEMBL("different"), "пример",
                                       grls_loader=no_grls, crosswalk_path=path)
            self.assertEqual(out["status"], "crosswalk_conflict")
            self.assertFalse(out["clinical_search_terms"])
            path.write_text("{}", encoding="utf8")
            out = ids.resolve_molecule(FakeChEMBL("example"), "пример",
                                       grls_loader=no_grls, crosswalk_path=path)
            self.assertEqual(out["status"], "crosswalk_invalid")


class FinanceTest(unittest.TestCase):
    def test_real_patient_forecast(self):
        def assumption(value):
            return dict(value=value, status="scenario", assumption="Synthetic arithmetic test only")
        inputs = {k: assumption(v) for k, v in dict(
            base_year=2030, horizon_years=3, existing_eligible=100,
            new_eligible_annual=10, access_fraction=.5, share_fraction=.2,
            units_per_month=1, duration_months=12, net_price_per_unit=1000,
            monthly_discontinuation_fraction=0, variable_cost_per_unit=100,
            royalty_fraction=0, fixed_annual_cost=0).items()}
        out = calculate_forecast("chronic", inputs)
        self.assertEqual(out["status"], "complete")
        self.assertEqual(len(out["annual_schedule"]), 4)
        self.assertGreater(out["annual_schedule"][0]["gross_net_price_revenue"], 0)

    def test_envelope_does_not_bypass_gates(self):
        payload = dict(schema=dossier.SCENARIO_SCHEMA,
                       cases={name: {"schema_version": 1, "candidate": {}}
                              for name in dossier.SCENARIO_NAMES})
        with patch.object(dossier, "build_dossier") as engine:
            with self.assertRaises(ValueError):
                dossier.build_scenarios(payload)
            engine.assert_not_called()

    def test_interface_unknown_stays_unknown(self):
        row = dict(indication="synthetic", anchor_nct="NCT00000001",
                   preliminary_potential={"indication_funnel": {
                       "actual": {"first_blocked_stage": "eligible"}}})
        contract = interface_contract(row, {})
        self.assertEqual(contract["first_blocked_stage"], "eligible")
        self.assertEqual(contract["next_action"], "resolve_eligible")
        self.assertFalse(contract["usable_in_financial_model"])
        self.assertEqual(contract["review_gates"], {"identity": "pending", "commercial": "pending"})
        self.assertTrue(all(s["cashflow"] is None for s in contract["scenarios"].values()))


if __name__ == "__main__":
    unittest.main()

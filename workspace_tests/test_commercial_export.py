"""XLSX preserves commercial provenance, approvals, and safe text handling."""
from io import BytesIO
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from pharmaradar.api import create_app
from pharmaradar.jobs import Job
from radar.commercial.xlsx_export import render


def preliminary():
    contract = {
        "schema": "pharmaradar.commercial.interface.v1",
        "funnel": {"actual": {"eligible": {"value": 120, "unit": "patients_RU",
            "status": "estimate", "source_date": "2026-01-02", "source": "synthetic cohort",
            "locator": "table 1", "method": "synthetic"},
            "rights": {"value": "reviewed", "unit": "rights_status", "status": "verified",
            "date": "2026-02-03", "source": "synthetic contract", "locator": "clause 2", "method": "review"}}},
        "scenarios": {k: {"status": "not_reviewed", "patient_forecast": None, "cashflow": None}
                      for k in ("pessimistic", "base", "optimistic")},
        "commercial_conclusion": {"action": "defer_investment_decision", "status": "preliminary_not_approved"},
        "next_action": "resolve_eligible", "first_blocked_stage": "eligible",
        "reconsider_if": ["verified eligible population"], "review_gates": {"identity": "pending", "commercial": "pending"},
    }
    return {"status": "preliminary_not_approved", "molecule": "synthetic substance",
        "evidence_path": "registry_indication_dossier",
        "indication_dossiers": [{"indication": "synthetic condition", "anchor_nct": "NCT00000001",
            "commercial_contract": contract}],
        "sources": [{"url": "https://example.org/source", "sha256": "a" * 64, "observed_on": "2026-01-02"}]}


def approved_case():
    return {
        "status": "complete",
        "candidate": {
            "label": "synthetic substance", "indication": "synthetic condition", "nct": "NCT00000001",
            "identity_review": {"status": "approved", "reviewer": "reviewer A", "reviewed_at": "2026-01-02",
                "approved_evidence_sha256": "b" * 64},
            "review": {"status": "approved", "reviewer": "reviewer B", "reviewed_at": "2026-01-03",
                "approved_input_sha256": "c" * 64},
        },
        "integration": {"currency": "RUB"},
        "patient_forecast": {"kind": "chronic", "input_evidence": {
            "duration_months": {"value": 24, "unit": "months", "status": "scenario", "assumption": "synthetic"}},
            "annual_schedule": [{"calendar_year": 2027, "treatment_starts": 10, "patient_months": 120,
                "active_patients_year_end": 10, "treatment_courses": None, "treatment_units": None}]},
        "sku_finance": {"annual_schedule": [{"calendar_year": 2027, "presentations": [{
            "presentation_id": "sku-A", "forecast_packs": 120, "revenue": 1200, "variable_cogs": 300,
            "manufacturing_fee": 100, "partner_variable_cogs": 60, "contribution": 800,
            "partner_contribution": 40,
            "economic_evidence": {"net_price_per_pack": {"value": 10, "unit": "RUB_per_pack_manufacturer_net",
                "status": "scenario", "source_date": "2026-01-02", "assumption": "synthetic price"}},
        }]}]},
        "cashflow_model": {"cash_flows": [{"id": "sale", "owner": "izvarino", "category": "sales_revenue",
            "year": 1, "direction": "inflow", "amount": {"value": 1200, "status": "scenario",
            "unit": "RUB", "assumption": "synthetic"}, "currency": "RUB"}]},
        "cashflow": {"perspectives": {"izvarino": {"status": "complete", "metrics": {"expected_npv": 500}},
            "manufacturing_partner": {"status": "complete", "metrics": {"expected_npv": 100}}}},
    }


class CommercialExportTest(unittest.TestCase):
    def test_preliminary_funnel_scenarios_and_sources(self):
        book = load_workbook(BytesIO(render(preliminary())), data_only=True)
        self.assertIn("Воронка", book.sheetnames)
        funnel = list(book["Воронка"].values)
        self.assertIn(("synthetic condition · NCT00000001 · actual.eligible", 120, "patients_RU",
            "estimate", "2026-01-02", "synthetic cohort", "table 1", "synthetic", None, None), funnel)
        self.assertIn(("synthetic condition · NCT00000001 · actual.rights", "reviewed", "rights_status",
            "verified", "2026-02-03", "synthetic contract", "clause 2", "review", None, None), funnel)
        self.assertTrue(any("reconsider_if" in str(row) or "verified eligible population" in str(row)
            for row in book["Итог"].values))
        approvals = list(book["Подтверждения"].values)
        self.assertTrue(any(row[2] == "identity" and row[3] == "pending" for row in approvals))
        self.assertTrue(any(row[2] == "commercial" and row[3] == "pending" for row in approvals))
        self.assertTrue(any(row[1] == "https://example.org/source" for row in book["Источники"].values))

    def test_finance_sku_and_both_approval_gates(self):
        result = {"schema": "pharmaradar.commercial.scenarios.v1", "status": "reviewed_scenarios",
            "cases": {name: approved_case() for name in ("pessimistic", "base", "optimistic")}}
        book = load_workbook(BytesIO(render(result)), data_only=True)
        approvals = list(book["Подтверждения"].values)
        self.assertTrue(any(row[2] == "identity" and row[3] == "approved" and row[6] == "b" * 64 for row in approvals))
        self.assertTrue(any(row[2] == "commercial" and row[3] == "approved" and row[6] == "c" * 64 for row in approvals))
        annual = list(book["Годовой прогноз"].values)
        self.assertTrue(any(row[6] == "sku-A" and row[7] == 120 and row[8] == 1200 for row in annual))
        flows = list(book["Денежные потоки"].values)
        self.assertTrue(any(row[2] == "sale" and row[7] == 1200 and row[8] == "scenario" for row in flows))
        self.assertTrue(any(row[2] == "expected_npv" or row[5] == 500 for row in book["Сценарии"].values))

    def test_formula_text_is_exported_as_text(self):
        molecule = "=HYPERLINK(" + chr(34) + "https://evil" + chr(34) + ")"
        book = load_workbook(BytesIO(render({"status": "draft", "molecule": molecule})), data_only=True)
        self.assertEqual(book["Итог"]["B4"].value, "'" + molecule)

    def test_api_download_requires_completed_job(self):
        fixture = preliminary()
        class Queue:
            def __init__(self):
                self.job = Job()
                self.job.state.update(status="done", result=fixture)
            def get(self, ident):
                return self.job
            def close(self):
                return None
        with patch("pharmaradar.api.jobs.Queue", Queue), tempfile.TemporaryDirectory() as home:
            app = create_app(home)
            with TestClient(app, base_url="http://127.0.0.1") as client:
                response = client.get("/api/v1/jobs/example/result.xlsx")
                self.assertEqual(response.status_code, 200)
                self.assertIn("spreadsheetml.sheet", response.headers["content-type"])
                self.assertTrue(response.content.startswith(b"PK"))
                self.assertIn("pharmaradar-commercial.xlsx", response.headers["content-disposition"])

if __name__ == "__main__":
    unittest.main()

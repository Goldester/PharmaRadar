"""XLSX preserves commercial provenance, approvals, and safe text handling."""
from io import BytesIO
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from pharmaradar.api import create_app
from pharmaradar.jobs import Job
from radar.commercial.xlsx_export import COUNT_FORMAT, MONEY_FORMAT, _label_token, render


def preliminary_with_revenue_contract():
    result = preliminary()
    result["indication_dossiers"][0]["preliminary_potential"] = {
        "revenue_contract": {
            "schema": "pharmaradar.commercial.revenue_contract.v1",
            "usable_in_financial_model": False,
            "scope": {"indication": "synthetic condition", "population_id": "synthetic-cohort",
                      "territory": "RU", "period": "52-week equivalent"},
            "actual_estimate": {
                "eligible_patients": {"value": 120, "unit": "patients_RU", "status": "estimate",
                    "country": "RU", "date": "2026", "date_precision": "year",
                    "source": [{"url": "https://example.org/cohort", "locator": "table 1"}],
                    "method": "Source-backed RU denominator chain.", "assumption": None, "reason": None},
                "annual_manufacturer_revenue": {"value": None, "unit": "RUB_per_52_week_equivalent_year", "status": "missing",
                    "country": "RU", "date": "2026", "date_precision": "year",
                    "source": None, "method": None, "assumption": None,
                    "reason": "Missing access, share, pack coefficient and manufacturer net price."},
            },
            "benchmarks": {
                "registered_ceiling": {"value": 1500, "unit": "RUB/pack", "status": "benchmark",
                    "source": [{"url": "https://example.org/benchmark", "locator": "row 2"}]},
            },
            "revenue_scenarios": [
                {"scenario_id": "pessimistic", "manufacturer_revenue": {"value": 100000, "unit": "RUB/year", "status": "scenario"}, "blocked_by": []},
                {"scenario_id": "base", "manufacturer_revenue": {"value": 200000, "unit": "RUB/year", "status": "scenario"}, "blocked_by": []},
                {"scenario_id": "optimistic", "manufacturer_revenue": {"value": 300000, "unit": "RUB/year", "status": "scenario"}, "blocked_by": []},
            ],
            "scenario_assumptions": {
                "scenario_order": ["pessimistic", "base", "optimistic"],
                "access_basis": "Synthetic access sensitivity",
                "share_basis": "Synthetic prescribing-share sensitivity",
                "price_basis": "Synthetic net-price coefficient",
                "eligible_population_basis": "Synthetic eligible cohort",
            },
            "protocol_applicability": {
                "status": "verified", "date": "2026-01-02",
                "source": {"url": "https://example.org/protocol", "locator": "synthetic criteria fixture"},
                "method": "Explicit synthetic criteria fixture",
            },
            "limitation": "Synthetic 52-week sensitivity only.",
            "first_missing_link": {
                "field": "manufacturer_net_rub_per_pack", "stage": "manufacturer_price",
                "required_evidence": "Confirmed net manufacturer price", "next_action": "Request signed price source",
            },
        },
    }
    return result


def preliminary():
    contract = {
        "schema": "pharmaradar.commercial.interface.v1",
        "scope": {"indication": "synthetic condition", "anchor_nct": "NCT00000001"},
        "reference_scenario_groups": [{
            "inn": "synthetic substance", "basis": "target_ceiling_stress_test",
            "scenarios": [
                {"scenario_id": "pessimistic", "stages": [{"id": "manufacturer_revenue", "value": 100.0, "unit": "RUB", "status": "scenario_only"}]},
                {"scenario_id": "base", "stages": [{"id": "manufacturer_revenue", "value": 200.0, "unit": "RUB", "status": "scenario_only"}]},
                {"scenario_id": "optimistic", "stages": [{"id": "manufacturer_revenue", "value": 300.0, "unit": "RUB", "status": "scenario_only"}]},
            ],
        }],
        "funnel": {"actual": {"eligible": {"value": 120, "unit": "patients_RU",
            "status": "estimate", "source_date": "2026-01-02", "source": "synthetic cohort",
            "locator": "table 1", "method": "synthetic"},
            "rights": {"value": "reviewed", "unit": "rights_status", "status": "verified",
            "date": "2026-02-03", "source": "synthetic contract", "locator": "clause 2", "method": "review"}},
            "scoped_market": {
                "scope": {"population_id": "synthetic-cohort", "population_definition": "Synthetic exact indication cohort"},
                "inputs": {"eligible": {"value": 120, "unit": "patients_RU", "status": "estimate",
                    "source": "synthetic cohort", "source_date": "2026-01-02", "method": "synthetic"}},
            }},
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
        self.assertIn(("synthetic condition · NCT00000001 · Фактические данные.Целевая когорта", 120, "пациентов (Россия)",
            "Оценка", "2026-01-02", "synthetic cohort", "table 1", "synthetic", None, None, None, None), funnel)
        self.assertIn(("synthetic condition · NCT00000001 · Фактические данные.Права", "Проверено", "статус прав",
            "Подтверждено источником", "2026-02-03", "synthetic contract", "clause 2", "review", None, None, None, None), funnel)
        self.assertTrue(any("reconsider_if" in str(row) or "verified eligible population" in str(row)
            for row in book["Итог"].values))
        approvals = list(book["Подтверждения"].values)
        self.assertTrue(any(row[2] == "Идентичность" and row[3] == "Ожидает подтверждения" for row in approvals))
        self.assertTrue(any(row[2] == "Коммерческие предпосылки" and row[3] == "Ожидает подтверждения" for row in approvals))
        self.assertTrue(any(row[1] == "https://example.org/source" for row in book["Источники"].values))

    def test_finance_sku_and_both_approval_gates(self):
        result = {"schema": "pharmaradar.commercial.scenarios.v1", "status": "reviewed_scenarios",
            "cases": {name: approved_case() for name in ("pessimistic", "base", "optimistic")}}
        book = load_workbook(BytesIO(render(result)), data_only=True)
        approvals = list(book["Подтверждения"].values)
        self.assertTrue(any(row[2] == "Идентичность" and row[3] == "Подтверждено" and row[6] == "b" * 64 for row in approvals))
        self.assertTrue(any(row[2] == "Коммерческие предпосылки" and row[3] == "Подтверждено" and row[6] == "c" * 64 for row in approvals))
        annual = list(book["Годовой прогноз"].values)
        self.assertTrue(any(row[6] == "sku-A" and row[7] == 120 and row[8] == 1200 for row in annual))
        flows = list(book["Денежные потоки"].values)
        self.assertTrue(any(row[2] == "sale" and row[7] == 1200 and row[8] == "Сценарное допущение" for row in flows))
        self.assertTrue(any(row[2] == "expected_npv" or row[5] == 500 for row in book["Сценарии"].values))


    def test_summary_has_numeric_cohort_and_three_revenue_scenarios_with_chart(self):
        book = load_workbook(BytesIO(render(preliminary())), data_only=True)
        summary = list(book["Итог"].values)
        self.assertTrue(any(row[0].startswith("Когорта · численность целевой группы · synthetic condition") and row[1] == 120
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Пессимистичный · не NPV") and row[1] == 100.0
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Базовый · не NPV") and row[1] == 200.0
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оптимистичный · не NPV") and row[1] == 300.0
                            for row in summary))
        self.assertEqual(len(book["Итог"]._charts), 1)
        chart_anchor = book["Итог"]._charts[0].anchor._from
        self.assertEqual((chart_anchor.col, chart_anchor.row), (2, 1))  # C2
        revenue_header = next(i for i, row in enumerate(summary, 1)
                              if len(row) > 4 and row[4] == "Выручка")
        self.assertEqual(book["Итог"].cell(revenue_header + 1, 5).data_type, "n")


    def test_summary_revenue_table_columns_are_fitted_and_filter_targets_header(self):
        fixture = preliminary_with_revenue_contract()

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
                workbook = load_workbook(BytesIO(response.content), data_only=False)

        summary = workbook["Итог"]
        header_row = next(
            row for row in range(1, summary.max_row + 1)
            if summary.cell(row, 1).value == "Показание"
            and summary.cell(row, 5).value == "Выручка"
        )
        self.assertEqual(summary.auto_filter.ref, f"A{header_row}:K{summary.max_row}")
        for column, header in (("C", "Группа / режим"), ("H", "Метод / допущение"),
                               ("J", "Причина пропуска")):
            self.assertGreaterEqual(
                summary.column_dimensions[column].width,
                len(header) + 2,
                msg=f"Итог!{column}:{column} must be sized for the appended revenue table",
            )
        revenue_rows = list(summary.iter_rows(
            min_row=header_row + 1, max_row=summary.max_row, min_col=1, max_col=11, values_only=True
        ))
        self.assertEqual([row[4] for row in revenue_rows], [100000, 200000, 300000])
        self.assertEqual([row[6] for row in revenue_rows], ["Сценарное допущение"] * 3)

    def test_xlsx_reads_universal_revenue_contract_not_only_legacy_reference_groups(self):
        result = preliminary_with_revenue_contract()
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        self.assertTrue(any(row[0].startswith("Когорта · численность целевой группы · synthetic condition") and row[1] == 120
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Оценка выручки досье") and row[1] is None
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Пессимистичный · не NPV") and row[1] == 100000
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Базовый · не NPV") and row[1] == 200000
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оптимистичный · не NPV") and row[1] == 300000
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Сценарная выручка включена в NPV?")
                            and row[1] == "Нет" for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Применимость критериев протокола")
                            and "Подтверждено источником" in str(row[1]) for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Допущения сценариев выручки")
                            and "Synthetic access sensitivity" in str(row[1]) for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Ограничение оценки выручки")
                            and "Synthetic 52-week" in row[1] for row in summary))
        self.assertEqual(len(workbook["Итог"]._charts), 1)
        funnel = list(workbook["Воронка"].values)
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оценка выручки.Фактическая оценка.Целевая когорта") and row[1] == 120
                            for row in funnel))
        self.assertTrue(any(isinstance(row[0], str) and "Чистая цена производителя за упаковку" in str(row[1]) for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оценка выручки.Допущения сценариев.Основа доли доступа")
                            and row[1] == "Synthetic access sensitivity" for row in funnel))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оценка выручки.Применимость критериев протокола")
                            and row[1] == "Подтверждено источником" for row in funnel))
        sources = list(workbook["Источники"].values)
        self.assertTrue(any(isinstance(row[1], str) and row[1] == "https://example.org/cohort" for row in sources))
        evidence = list(workbook["Доказательства"].values)
        cohort_evidence = next(row for row in evidence
                               if isinstance(row[0], str) and row[0].endswith("Фактическая оценка.Целевая когорта"))
        self.assertEqual(cohort_evidence[3], "Оценка")
        self.assertEqual(cohort_evidence[5], "RU")
        self.assertEqual(cohort_evidence[6], "год")




    def test_xlsx_handles_empty_and_partial_dossier_contracts_without_fabricated_values(self):
        result = preliminary()
        result["indication_dossiers"][0]["commercial_contract"]["reference_scenario_groups"] = []
        result["indication_dossiers"][0]["preliminary_potential"] = {
            "revenue_contract": {
                "scope": None,
                "actual_estimate": None,
                "benchmarks": None,
                "revenue_scenarios": None,
                "first_missing_link": None,
                "usable_in_financial_model": False,
            }
        }
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        self.assertTrue(any(isinstance(row[0], str) and row[0] == "Коммерческий вывод · synthetic condition"
                            for row in summary))
        self.assertFalse(any(isinstance(row[0], str) and row[0].startswith("Сценарная выручка досье")
                             for row in summary))
        self.assertEqual(len(workbook["Итог"]._charts), 0)

    def test_empty_new_revenue_contract_does_not_hide_legacy_scenarios(self):
        result = preliminary_with_revenue_contract()
        result["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]["revenue_scenarios"] = []
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        scenario_rows = [
            row for row in summary
            if isinstance(row[0], str) and row[0].startswith("Сценарная выручка досье")
        ]
        self.assertEqual(len(scenario_rows), 3)
        self.assertEqual([row[1] for row in scenario_rows], [100.0, 200.0, 300.0])
        self.assertTrue(all("synthetic substance" in row[0] for row in scenario_rows))
        self.assertEqual(len(workbook["Итог"]._charts), 1)


    def test_empty_top_level_revenue_contract_falls_back_to_nested_contract(self):
        result = preliminary_with_revenue_contract()
        result["indication_dossiers"][0]["revenue_contract"] = {}
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        annual = next(
            row for row in summary
            if isinstance(row[0], str) and row[0].startswith("Оценка выручки досье")
        )
        self.assertIsNone(annual[1])
        scenario_rows = [
            row for row in summary
            if isinstance(row[0], str) and row[0].startswith("Сценарная выручка досье")
        ]
        self.assertEqual([row[1] for row in scenario_rows], [100000, 200000, 300000])
        self.assertTrue(any(
            isinstance(row[0], str) and row[0].startswith("Сценарная выручка включена в NPV?")
            and row[1] == "Нет" for row in summary
        ))
        self.assertEqual(len(workbook["Итог"]._charts), 1)


    def test_xlsx_reads_revenue_contract_from_label_dossier_container(self):
        result = preliminary_with_revenue_contract()
        dossier = result["indication_dossiers"].pop()
        revenue_contract = dossier.pop("preliminary_potential")["revenue_contract"]
        dossier["commercial_contract"]["funnel"]["revenue_contract"] = revenue_contract
        result["label_indication_dossiers"] = {"dossiers": [dossier]}
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        self.assertTrue(any(isinstance(row[0], str) and row[0] == "Коммерческий вывод · synthetic condition"
                            for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].startswith("Когорта · численность целевой группы · synthetic condition")
                            and row[1] == 120 for row in summary))
        self.assertTrue(any(isinstance(row[0], str) and row[0].endswith("Оптимистичный · не NPV")
                            and row[1] == 300000 for row in summary))
        self.assertEqual(len(workbook["Итог"]._charts), 1)


    def test_verified_cohort_remains_actual_and_is_separate_from_scenario_revenue(self):
        result = preliminary_with_revenue_contract()
        contract = result["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]
        contract["actual_estimate"]["eligible_patients"]["status"] = "verified"
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        eligible = next(row for row in summary
                        if row[0].startswith("Когорта · численность целевой группы · synthetic condition"))
        annual = next(row for row in summary
                      if isinstance(row[0], str) and row[0].startswith("Оценка выручки досье"))
        self.assertEqual(eligible[1], 120)
        self.assertIsNone(annual[1])
        scenario_rows = [row for row in summary
                         if isinstance(row[0], str) and row[0].startswith("Сценарная выручка досье")]
        self.assertEqual([row[1] for row in scenario_rows], [100000, 200000, 300000])
        self.assertEqual(len(workbook["Итог"]._charts), 1)

    def test_protocol_unverified_cohort_stays_benchmark_and_does_not_create_revenue(self):
        result = preliminary_with_revenue_contract()
        contract = result["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]
        contract["actual_estimate"]["eligible_patients"] = {
            "value": None, "unit": "patients_RU", "status": "missing", "country": "RU",
            "date": "2026", "date_precision": "year", "source": None, "method": None,
            "assumption": None, "reason": "Protocol applicability is not verified.",
        }
        contract["benchmarks"]["protocol_unverified_cohort"] = {
            "value": 800, "unit": "patients_RU", "status": "benchmark", "country": "RU",
            "date": "2026", "date_precision": "year",
            "source": [{"url": "https://example.org/cohort-candidate", "locator": "candidate table"}],
            "method": "Source-backed candidate count; protocol match is partial.",
            "assumption": None, "reason": "Candidate is not eligible until protocol criteria are matched.",
        }
        contract["protocol_applicability"] = {
            "status": "missing", "match_status": "partial", "date": "2026",
            "date_precision": "year", "source": {"url": "https://example.org/protocol", "locator": "criteria"},
            "method": "Conservative criteria comparison.",
            "reason": "Severity and treatment-line criteria remain unresolved.",
            "missing_criteria": ["severity", "treatment_line"],
        }
        contract["first_missing_link"] = {
            "field": "protocol_applicability", "stage": "trial_eligibility",
            "required_evidence": "Resolve severity and treatment-line criteria.",
            "next_action": "Verify the selected protocol against the source-defined target cohort.",
            "reason": "The selected study is only partially applicable.",
        }
        for scenario in contract["revenue_scenarios"]:
            scenario["manufacturer_revenue"] = {
                "value": None, "unit": "RUB_per_52_week_equivalent_year", "status": "missing",
                "country": "RU", "date": "2026", "date_precision": "year", "source": None,
                "method": None, "assumption": None, "reason": "Blocked by protocol applicability.",
            }
            scenario["blocked_by"] = ["protocol_applicability"]
            scenario["first_blocked_stage"] = "trial_eligibility"
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        eligible = next(row for row in summary
                        if row[0].startswith("Когорта · численность целевой группы · synthetic condition"))
        candidate = next(row for row in summary
                         if isinstance(row[0], str) and row[0].startswith("Непроверенный кандидат когорты"))
        self.assertIsNone(eligible[1])
        self.assertIn("Значение: 800 пациентов (Россия)", candidate[1])
        self.assertIn("Ориентир · не подтверждённый факт", candidate[1])
        scenario_rows = [row for row in summary
                         if isinstance(row[0], str) and row[0].startswith("Сценарная выручка досье")]
        self.assertEqual(len(scenario_rows), 3)
        self.assertTrue(all(row[1] is None for row in scenario_rows))
        self.assertEqual(len(workbook["Итог"]._charts), 0)
        funnel = list(workbook["Воронка"].values)
        candidate_funnel = next(row for row in funnel
                                if isinstance(row[0], str)
                                and row[0].endswith("Оценка выручки.Справочные ориентиры.Непроверенный кандидат когорты"))
        self.assertEqual(candidate_funnel[1], 800)
        self.assertEqual(candidate_funnel[3], "Ориентир · не подтверждённый факт")
        evidence = list(workbook["Доказательства"].values)
        candidate_evidence = next(row for row in evidence
                                  if isinstance(row[0], str)
                                  and row[0].endswith("Справочные ориентиры.Непроверенный кандидат когорты"))
        self.assertEqual(candidate_evidence[11], "Candidate is not eligible until protocol criteria are matched.")
        missing_row = next(row for row in funnel
                           if isinstance(row[0], str) and row[0].endswith("Оценка выручки.Первое недостающее звено"))
        self.assertEqual(missing_row[9], "The selected study is only partially applicable.")
        self.assertEqual(missing_row[10], "Resolve severity and treatment-line criteria.")
        self.assertEqual(missing_row[11], "Verify the selected protocol against the source-defined target cohort.")
        revenue_header = next(row for row in summary if len(row) > 9 and row[4] == "Выручка")
        self.assertEqual(revenue_header[9], "Причина пропуска")
        pessimistic = next(row for row in summary if len(row) > 9 and row[3] == "Пессимистичный")
        self.assertEqual(pessimistic[9], "Blocked by protocol applicability.")

    def test_xlsx_alternates_very_light_blue_data_rows_and_keeps_table_headers(self):
        workbook = load_workbook(BytesIO(render(preliminary_with_revenue_contract())), data_only=False)

        def fill_hex(cell):
            if cell.fill.fill_type != "solid":
                return None
            return cell.fill.fgColor.rgb[-6:]

        summary = workbook["Итог"]
        self.assertEqual(fill_hex(summary["A2"]), "F2F8FC")
        self.assertIsNone(fill_hex(summary["A3"]))
        revenue_header = next(
            row for row in range(1, summary.max_row + 1)
            if summary.cell(row, 1).value == "Показание"
            and summary.cell(row, 5).value == "Выручка"
        )
        self.assertEqual(fill_hex(summary.cell(revenue_header, 1)), "24445C")
        self.assertEqual(fill_hex(summary.cell(revenue_header + 1, 1)), "F2F8FC")
        self.assertIsNone(fill_hex(summary.cell(revenue_header + 2, 1)))

        funnel = workbook["Воронка"]
        self.assertEqual(fill_hex(funnel["A1"]), "24445C")
        self.assertEqual(fill_hex(funnel["A2"]), "F2F8FC")
        self.assertIsNone(fill_hex(funnel["A3"]))

    def test_empty_revenue_contract_scenarios_remain_blank_without_chart_or_zero(self):
        result = preliminary_with_revenue_contract()
        for scenario in result["indication_dossiers"][0]["preliminary_potential"]["revenue_contract"]["revenue_scenarios"]:
            scenario["manufacturer_revenue"]["value"] = None
            scenario["manufacturer_revenue"]["status"] = "missing"
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        summary = list(workbook["Итог"].values)
        scenario_rows = [row for row in summary if isinstance(row[0], str) and "Сценарная выручка досье" in row[0]]
        self.assertEqual(len(scenario_rows), 3)
        self.assertTrue(all(row[1] is None for row in scenario_rows))
        self.assertEqual(len(workbook["Итог"]._charts), 0)

    def test_route_matrix_keeps_owner_npvs_numeric_and_separate(self):
        routes = {}
        for route in ("development", "licensing", "localization", "rights_acquisition"):
            scenarios = {}
            for name in ("pessimistic", "base", "optimistic"):
                scenarios[name] = {"perspectives": {
                    "izvarino": {"status": "complete", "expected_npv": 2_370_000 if route == "localization" else 400_000},
                    "manufacturing_partner": {"status": "complete", "expected_npv": 45_000} if route == "localization"
                        else {"status": "not_modelled", "expected_npv": None},
                }}
            routes[route] = {"status": "modelled", "scenarios": scenarios}
        result = {"schema": "pharmaradar.commercial.route_comparison.v1", "status": "reviewed_comparison_not_decision",
                  "basis": {"currency": "RUB"}, "routes": routes,
                  "refusal": {"status": "scenario_assumption", "expected_npv": 0},
                  "calculations": {}}
        book = load_workbook(BytesIO(render(result)), data_only=True)
        self.assertIn("Матрица маршрутов", book.sheetnames)
        matrix = book["Матрица маршрутов"]
        self.assertEqual(matrix["E4"].value, 2_370_000)
        self.assertEqual(matrix["F4"].value, 45_000)
        self.assertEqual(matrix["E5"].value, 400_000)
        self.assertEqual(matrix["E6"].value, 0)
        self.assertEqual(matrix["E4"].data_type, "n")
        self.assertEqual(matrix["F4"].data_type, "n")
        self.assertIn("руб.", matrix["C1"].value)
        self.assertEqual(matrix["E4"].number_format, MONEY_FORMAT)

    def test_route_threshold_sheet_includes_feasibility_evidence_as_blockers(self):
        routes = {}
        break_even = {}
        route_labels = {
            "development": "Разработка",
            "licensing": "Лицензирование",
            "localization": "Локализация",
            "rights_acquisition": "Покупка прав",
        }
        for route in route_labels:
            scenarios = {
                name: {"feasibility": {
                    "status": "needs_evidence",
                    "missing_evidence": [
                        "clinical_benefit", "manufacturing_rights", "site_qualification",
                        "tech_transfer", "contract_terms", "territorial_rights",
                    ],
                    "blocking_evidence": ["freedom_to_operate"],
                }}
                for name in ("pessimistic", "base", "optimistic")
            }
            routes[route] = {"status": "modelled", "scenarios": scenarios}
            break_even[route] = {
                "status": "conditional_calculated",
                "current_net_price_per_unit": 5000,
                "break_even_net_price_per_unit": 10000,
                "price_unit": "RUB/scenario_pack_equivalent",
                "basis": "Conditional model: fixed unit cost, royalty proportional to sales, fixed annual and initial costs; launch-weighted PV.",
                "limitation": "Stress-test only; not an observed Russian price, actual patient count or feasible contract.",
                "npv_basis": "probability_weighted_event_paths",
                "blockers": [],
                "next_action": "Verify territorial rights and freedom to operate.",
            }
        route_decisions = {
            route: {
                "status": "blocked",
                "blockers": ["route_evidence.territorial_rights", "route_evidence.freedom_to_operate"],
                "next_action": "Resolve route evidence before comparison.",
            }
            for route in route_labels
        }
        result = {
            "schema": "pharmaradar.commercial.route_comparison.v1",
            "status": "reviewed_comparison_not_decision",
            "basis": {"currency": "RUB"},
            "routes": routes,
            "decision": {
                "break_even": break_even,
                "first_route_to_study": None,
                "route_blockers": route_decisions,
            },
            "calculations": {},
        }
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        sheet = workbook["Приоритет и пороги"]
        for route, label in route_labels.items():
            row = next(
                row for row in sheet.iter_rows(min_row=2, values_only=True)
                if row[0] == label
            )
            self.assertEqual(row[1], "Условно рассчитано · стресс-допущения")
            self.assertEqual(row[7], "руб./эквивалент сценарной упаковки")
            self.assertIn("Conditional model: fixed unit cost", str(row[8]))
            self.assertIn("Stress-test only", str(row[9]))
            self.assertEqual(row[10], "Вероятностно-взвешенные сценарии событий")
            self.assertIn("Нужны доказательства", str(row[16]))
            self.assertIn("Статус полного допуска маршрута: Заблокировано", str(row[16]))
            self.assertIn("Территориальные права", str(row[16]))
            self.assertIn("Свобода действий", str(row[16]))
            self.assertIn("Verify territorial rights", str(row[17]))
            self.assertIn("Resolve route evidence before comparison.", str(row[17]))

    def test_xlsx_summary_is_human_readable_and_numeric_units_are_formatted(self):
        workbook = load_workbook(BytesIO(render(preliminary_with_revenue_contract())), data_only=True)
        summary = list(workbook["Итог"].values)
        summary_text = " ".join(str(value) for row in summary for value in row if value is not None)
        self.assertNotIn("pharmaradar.", summary_text)
        self.assertNotIn("manufacturer_net_rub_per_pack", summary_text)
        self.assertNotIn('{"value"', summary_text)
        self.assertIn("Чистая цена производителя за упаковку", summary_text)
        self.assertIn("пациентов (Россия)", summary_text)
        self.assertIn("Ориентир · не подтверждённый факт", summary_text)
        self.assertIn("Коммерческий вывод", summary_text)
        self.assertIn("Следующее действие", summary_text)
        self.assertTrue(any(
            row[0].startswith("Когорта · численность целевой группы") and "пациентов (Россия)" in row[0]
            for row in summary
        ))
        for sheet in workbook.worksheets:
            for row in sheet.iter_rows(values_only=True):
                for value in row:
                    if isinstance(value, str):
                        self.assertFalse(value.lstrip().startswith("{"))
                        self.assertFalse(value.lstrip().startswith("["))
        funnel = workbook["Воронка"]
        cohort_row = next(
            (index, row) for index, row in enumerate(funnel.iter_rows(min_row=2, values_only=True), start=2)
            if "Целевая когорта" in str(row[0])
        )
        self.assertEqual(cohort_row[1][2], "пациентов (Россия)")
        self.assertEqual(cohort_row[1][3], "Оценка")
        self.assertEqual(funnel.cell(cohort_row[0], 2).number_format, COUNT_FORMAT)
        protocol_row = next(
            (index, row) for index, row in enumerate(funnel.iter_rows(min_row=2, values_only=True), start=2)
            if "Применимость критериев протокола" in str(row[0])
        )
        self.assertEqual(protocol_row[1][3], "Подтверждено источником")

    def test_source_evidence_statuses_have_localized_non_equivalent_labels(self):
        expected = {
            "found_metadata_only": "Найдены только метаданные",
            "indexed_verified": "Рекомендация проверена",
            "source_checked_needs_clinical_review": "Сверено с источником · нужна клиническая проверка",
            "manual_source_checked_directive": "Положение сверено с источником",
        }
        for status, label in expected.items():
            self.assertEqual(_label_token(status), label)
        self.assertNotEqual(_label_token("found_metadata_only"), _label_token("found"))
        self.assertIn("клиническая проверка", _label_token("source_checked_needs_clinical_review").lower())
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

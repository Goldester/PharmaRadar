"""Four-route demo acceptance and strict financial-engine null/zero semantics."""
import json
import unittest
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from openpyxl import load_workbook

from radar.commercial.cashflow_engine import calculate
from radar.commercial.demo_finance import build_demo_package
from radar.commercial.dossier import candidate_approval_digest, build_dossier, build_route_comparison
from radar.commercial.xlsx_export import COUNT_FORMAT, MONEY_FORMAT, PERCENT_FORMAT, ROUTE_NAMES, render
from pharmaradar.analysis import task
from pharmaradar.packages import Problem


class FinanceDemoTest(unittest.TestCase):
    def test_all_four_routes_and_three_scenarios_use_real_engine(self):
        package = build_demo_package()
        self.assertEqual(package["molecule"], "Retatrutide · синтетическое демо")
        self.assertEqual(package["indication"], "Ожирение · синтетическая демо-когорта")
        candidate = package["routes"]["localization"]["cases"]["base"]["candidate"]
        self.assertEqual(candidate["nct"], "NCT99999999")
        self.assertEqual(candidate["label"], "Retatrutide · синтетическое демо")
        self.assertEqual(candidate["indication"], "Ожирение · синтетическая демо-когорта")
        self.assertTrue(candidate["registry_match"]["synthetic_placeholder"])
        self.assertTrue(candidate["registry_match"]["source"]["synthetic_demo"])
        self.assertTrue(candidate["identity_review"]["demo_only"])
        self.assertTrue(candidate["review"]["demo_only"])
        self.assertEqual(candidate["registry_match"]["source"]["source_type"],
                         "synthetic_clinicaltrials_api_cache")
        self.assertTrue(candidate["registry_match"]["source"]["url"].startswith(
            "https://example.org/pharmaradar-demo/clinicaltrials/"
        ))
        result = build_route_comparison(package, allow_demo=True)
        self.assertEqual(set(result["routes"]), {
            "development", "licensing", "localization", "rights_acquisition",
        })
        for route in result["routes"].values():
            self.assertEqual(route["status"], "modelled")
            self.assertEqual(set(route["scenarios"]), {"pessimistic", "base", "optimistic"})
        for route_name, route in result["calculations"].items():
            self.assertEqual(route["status"], "reviewed_scenarios")
            for scenario_name, case in route["cases"].items():
                self.assertIn(case["status"], {"complete", "partial"})
                self.assertEqual(case["patient_forecast"]["status"], "complete")
                self.assertEqual(case["patient_forecast"]["kind"], "chronic")
                expected_revenue = {
                    "pessimistic": 2_000_000, "base": 2_500_000, "optimistic": 3_000_000,
                }[scenario_name]
                self.assertEqual(case["patient_forecast"]["annual_schedule"][0]["gross_net_price_revenue"], 0)
                self.assertEqual(case["patient_forecast"]["annual_schedule"][1]["gross_net_price_revenue"], expected_revenue)
                self.assertEqual(case["cashflow"]["perspectives"]["izvarino"]["status"], "complete")
                self.assertTrue(case["cashflow"]["perspectives"]["izvarino"]["metrics"]["probabilistic_model_specified"])
                partner_status = case["cashflow"]["perspectives"]["manufacturing_partner"]["status"]
                self.assertEqual(partner_status, "complete" if route_name == "localization" else "not_modelled")
                self.assertEqual(case["candidate"]["identity_review"]["status"], "approved")
                self.assertEqual(case["candidate"]["review"]["status"], "approved")

        expected_company_npv = {
            "development": (1_870_000, 2_370_000, 2_870_000),
            "licensing": (1_550_000, 2_050_000, 2_550_000),
            "localization": (1_880_000, 2_370_000, 2_860_000),
            "rights_acquisition": (-100_000, 400_000, 900_000),
        }
        self.assertEqual(result["decision"]["first_route_to_study"], "development")
        self.assertEqual(result["decision"]["scenario_priority"]["pessimistic"], "localization")
        self.assertEqual(result["decision"]["scenario_priority"]["base"], "development")
        self.assertEqual(result["decision"]["scenario_priority"]["optimistic"], "development")
        self.assertEqual(result["decision"]["break_even"]["development"]["status"], "calculated")
        self.assertEqual(result["decision"]["break_even"]["licensing"]["status"], "not_calculated")
        self.assertEqual(result["decision"]["break_even"]["localization"]["status"], "not_calculated")
        for route_name, expected_values in expected_company_npv.items():
            for scenario_name, expected_value in zip(
                ("pessimistic", "base", "optimistic"), expected_values
            ):
                actual = result["routes"][route_name]["scenarios"][scenario_name]["perspectives"]["izvarino"]["expected_npv"]
                self.assertEqual(actual, expected_value, f"{route_name}/{scenario_name}")
        expected_partner_npv = {"pessimistic": 37_000, "base": 45_000, "optimistic": 53_000}
        for scenario_name, expected_value in expected_partner_npv.items():
            actual = result["routes"]["localization"]["scenarios"][scenario_name]["perspectives"]["manufacturing_partner"]["expected_npv"]
            self.assertEqual(actual, expected_value, f"localization/{scenario_name}/manufacturing_partner")

        local = result["routes"]["localization"]["scenarios"]["base"]["perspectives"]
        rights = result["routes"]["rights_acquisition"]["scenarios"]["base"]["perspectives"]
        self.assertEqual(local["izvarino"]["expected_npv"], 2_370_000)
        self.assertEqual(rights["izvarino"]["expected_npv"], 400_000)
        self.assertEqual(local["manufacturing_partner"]["expected_npv"], 45_000)

        localization_case = result["calculations"]["localization"]["cases"]["base"]
        categories = {
            (row["owner"], row["category"])
            for row in localization_case["cashflow_model"]["cash_flows"]
        }
        self.assertIn(("izvarino", "technology_transfer_fee"), categories)
        self.assertIn(("manufacturing_partner", "technology_transfer_revenue"), categories)
        self.assertIn(("manufacturing_partner", "capex"), categories)
        self.assertIn(("manufacturing_partner", "production_cogs"), categories)
        self.assertEqual(len(localization_case["cashflow"]["internal_transfers"]), 2)

        rights_case = result["calculations"]["rights_acquisition"]["cases"]["base"]
        rights_rows = {
            row["category"]: row["amount"]["value"]
            for row in rights_case["cashflow_model"]["cash_flows"]
            if row["owner"] == "izvarino"
        }
        self.assertEqual(rights_rows["rights_acquisition"], 1_700_000)
        self.assertEqual(rights_rows["acquisition_milestone"], 400_000)


    def test_demo_screen_and_xlsx_route_values_share_same_engine_result(self):
        result = build_route_comparison(build_demo_package(), allow_demo=True)
        self.assertEqual(result["refusal"]["status"], "scenario_assumption")
        self.assertEqual(result["refusal"]["expected_npv"], 0)
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        matrix = workbook["Матрица маршрутов"]
        self.assertEqual(matrix["E4"].value, result["routes"]["localization"]["scenarios"]["base"]["perspectives"]["izvarino"]["expected_npv"])
        self.assertEqual(matrix["F4"].value, result["routes"]["localization"]["scenarios"]["base"]["perspectives"]["manufacturing_partner"]["expected_npv"])
        self.assertEqual(matrix["E5"].value, result["routes"]["rights_acquisition"]["scenarios"]["base"]["perspectives"]["izvarino"]["expected_npv"])
        self.assertEqual(matrix["E4"].value, 2_370_000)
        self.assertEqual(matrix["E5"].value, 400_000)
        self.assertIn("руб.", matrix["C1"].value)
        self.assertEqual(matrix["E4"].number_format, MONEY_FORMAT)
        scenario_sheet = workbook["Сценарии"]
        self.assertTrue(any(
            scenario_sheet.cell(row, 6).data_type == "n" and
            scenario_sheet.cell(row, 6).number_format == MONEY_FORMAT
            for row in range(2, scenario_sheet.max_row + 1)
        ))
        self.assertTrue(any(
            scenario_sheet.cell(row, 10).data_type == "n" and
            scenario_sheet.cell(row, 10).number_format == PERCENT_FORMAT
            for row in range(2, scenario_sheet.max_row + 1)
        ))
        annual_sheet = workbook["Годовой прогноз"]
        self.assertTrue(any(
            annual_sheet.cell(row, 3).data_type == "n" and
            annual_sheet.cell(row, 3).number_format == COUNT_FORMAT
            for row in range(2, annual_sheet.max_row + 1)
        ))
        self.assertTrue(any(
            annual_sheet.cell(row, 9).data_type == "n" and
            annual_sheet.cell(row, 9).number_format == MONEY_FORMAT
            for row in range(2, annual_sheet.max_row + 1)
        ))
        cashflow_sheet = workbook["Денежные потоки"]
        self.assertTrue(any(
            cashflow_sheet.cell(row, 8).data_type == "n" and
            cashflow_sheet.cell(row, 8).number_format == MONEY_FORMAT
            for row in range(2, cashflow_sheet.max_row + 1)
        ))
        summary_text = " ".join(
            str(value) for row in workbook["Итог"].values for value in row if value is not None
        )
        self.assertNotIn("pharmaradar.", summary_text)
        self.assertNotIn('{"', summary_text)
        self.assertIn("Изучить альтернативные коммерческие маршруты", summary_text)
        self.assertIn("Приоритет и пороги", workbook.sheetnames)
        decision_sheet = workbook["Приоритет и пороги"]
        decision_rows = list(decision_sheet.values)
        first_row = next(row for row in decision_rows[1:] if row[2] == "Да")
        first_route = result["decision"]["first_route_to_study"]
        first_threshold = result["decision"]["break_even"][first_route]
        self.assertEqual(first_row[0], ROUTE_NAMES[first_route])
        self.assertEqual(first_row[3], first_threshold["expected_npv"])
        self.assertEqual(first_row[6], first_threshold["break_even_net_price_per_unit"])
        self.assertEqual([matrix[cell].value for cell in ("C6", "E6", "G6")], [0, 0, 0])
        self.assertEqual([matrix[cell].value for cell in ("D6", "F6", "H6")], [None, None, None])
        summary = list(workbook["Итог"].values)
        self.assertTrue(any(row[0] == "Демо-предупреждение" and "условные" in row[1] for row in summary))




    def test_xlsx_localization_and_rights_acquisition_blockers_are_readable(self):
        result = build_route_comparison(build_demo_package(), allow_demo=True)
        result["decision"]["break_even"]["localization"] = {
            "status": "blocked",
            "blockers": [
                "route_evidence.manufacturing_rights",
                "route_evidence.site_qualification",
                "manufacturing_partner cash-flow schedule: not_modelled",
            ],
            "next_action": "Confirm manufacturing rights and site qualification.",
        }
        result["decision"]["break_even"]["rights_acquisition"] = {
            "status": "blocked",
            "blockers": [
                "route_evidence.territorial_rights",
                "route_evidence.acquisition_terms",
                "route_evidence.freedom_to_operate",
            ],
            "next_action": "Confirm territorial rights, acquisition terms and freedom to operate.",
        }
        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        rows = list(workbook["Приоритет и пороги"].iter_rows(values_only=True))
        localization = next(row for row in rows if row[0] == "Локализация")
        rights = next(row for row in rows if row[0] == "Покупка прав")
        for row in (localization, rights):
            self.assertEqual(row[1], "Заблокировано")
            self.assertIsNone(row[3])
            self.assertIsNone(row[5])
            self.assertIsNone(row[6])
            self.assertTrue(row[16])
            self.assertTrue(row[17])
        self.assertIn("Права на производство", localization[16])
        self.assertIn("Квалификация производственной площадки", localization[13])
        self.assertIn("Не моделируется", localization[13])
        self.assertIn("график денежных потоков производителя / партнёра", localization[13])
        self.assertIn("Территориальные права", rights[16])
        self.assertIn("Условия приобретения прав", rights[13])
        self.assertIn("Свобода действий", rights[13])

    def test_partial_route_xlsx_preserves_missing_net_price_and_blocked_threshold(self):
        package = build_demo_package()
        missing_price = {
            "value": None,
            "status": "missing",
            "missing_reason": "No reviewed manufacturer net price is available.",
        }
        for route in package["routes"].values():
            for case in route["cases"].values():
                case["patient_forecast"]["inputs"]["net_price_per_unit"] = dict(missing_price)
                case["candidate"]["review"]["approved_input_sha256"] = candidate_approval_digest(case)

        result = build_route_comparison(package, allow_demo=True)
        self.assertIsNone(
            result["routes"]["development"]["scenarios"]["base"]["perspectives"]["izvarino"]["expected_npv"]
        )
        self.assertEqual(result["decision"]["first_route_to_study"], "no_project")
        threshold = result["decision"]["break_even"]["development"]
        self.assertEqual(threshold["status"], "blocked")
        self.assertIsNone(threshold.get("break_even_net_price_per_unit"))
        calculated_case = result["calculations"]["development"]["cases"]["base"]
        self.assertEqual(
            calculated_case["patient_forecast"]["input_evidence"]["net_price_per_unit"]["status"],
            "missing",
        )
        self.assertTrue(all(
            blocker.startswith("cash_flows[patient_forecast_sales_") and blocker.endswith("].amount")
            for blocker in threshold["blockers"]
        ))

        workbook = load_workbook(BytesIO(render(result)), data_only=True)
        matrix = workbook["Матрица маршрутов"]
        development = next(row for row in matrix.iter_rows(min_row=2, values_only=True)
                           if row[0] == ROUTE_NAMES["development"])
        self.assertEqual(development[1], "Смоделировано")
        self.assertTrue(all(value is None for value in development[2:]))
        decision = workbook["Приоритет и пороги"]
        development_decision = next(row for row in decision.iter_rows(min_row=2, values_only=True)
                                    if row[0] == ROUTE_NAMES["development"])
        self.assertEqual(development_decision[1], "Заблокировано")
        self.assertIsNone(development_decision[3])
        self.assertIsNone(development_decision[5])
        self.assertIsNone(development_decision[6])
        self.assertTrue(development_decision[16])
        self.assertTrue(development_decision[17])

    def test_second_non_demo_inn_requires_real_identity_review_before_any_npv(self):
        # Dupilumab / atopic dermatitis is a non-demo acceptance case.
        # It deliberately has no expert approvals and must not borrow demo attestations.
        nct = "NCT01859988"
        source = {
            "url": "https://clinicaltrials.gov/study/" + nct,
            "sha256": "b" * 64,
            "retrieved_at": "2026-12-05T00:00:00Z",
        }
        payload = {
            "schema_version": 1,
            "candidate": {
                "molecule_id": "dupilumab",
                "label": "Dupilumab",
                "indication": "atopic dermatitis",
                "nct": nct,
                "ranking_provenance": {
                    "schema": "pharmaradar.commercial.catboost_manifest.v1",
                    "ranking_type": "catboost_phase_transition",
                    "ranking_source": "test identity fixture only; not a ranking result",
                    "ranking_sha256": "a" * 64,
                    "ranking_date": "2026-12-05",
                    "rank": 1,
                    "molecule_id": "dupilumab",
                    "label": "Dupilumab",
                    "catboost_score": 0.5,
                    "baseline_phase": 3,
                    "model_event": "test_identity_fixture",
                },
                "registry_match": {
                    "nct": nct,
                    "exact_match": True,
                    "matched_search_terms": ["dupilumab"],
                    "matched_interventions": ["dupilumab"],
                    "source": source,
                },
                "identity_review": {"status": "pending"},
                "review": {"status": "pending"},
            },
        }
        with self.assertRaisesRegex(ValueError, "candidate.identity_review.status must be approved"):
            build_dossier(payload)

    def test_server_parses_original_json_text_and_reports_line_column(self):
        raw = '{\n  "schema_version": 1,\n  "candidate": }\n'
        request = SimpleNamespace(
            kind="finance", query="", operation="", demo_profile=False, payload=raw,
        )
        with self.assertRaisesRegex(Problem, "строка 3, столбец"):
            task(SimpleNamespace(home=None), request, SimpleNamespace())

    def test_api_demo_package_requires_isolated_home_marker(self):
        request = SimpleNamespace(
            kind="finance", query="", operation="demo-package", demo_profile=True, payload=None,
        )
        with TemporaryDirectory() as directory:
            root = Path(directory)
            invalid_home = root / "pharmaradar-demo-invalid"
            invalid_home.mkdir()
            (invalid_home / ".pharmaradar-demo-profile").write_text("not-json", encoding="utf-8")
            with self.assertRaisesRegex(Problem, "pharmaradar-demo-profile"):
                task(SimpleNamespace(home=invalid_home), request, SimpleNamespace())

            demo_home = root / "pharmaradar-demo"
            demo_home.mkdir()
            (demo_home / ".pharmaradar-demo-profile").write_text(json.dumps({
                "schema": "pharmaradar.demo_profile.v1",
                "demo_only": True,
                "created_at": "2026-12-05T00:00:00+00:00",
            }), encoding="utf-8")
            package = task(SimpleNamespace(home=demo_home), request, SimpleNamespace())
            self.assertTrue(package["demo_profile"])
            self.assertEqual(len(package["routes"]), 4)

    def test_demo_approvals_are_rejected_outside_demo_profile(self):
        with self.assertRaisesRegex(ValueError, "demo_profile"):
            build_route_comparison(build_demo_package())


    def test_demo_only_approval_marker_is_rejected_by_non_demo_dossier_builder(self):
        package = build_demo_package()
        case = package["routes"]["localization"]["cases"]["base"]
        case.pop("demo_profile", None)
        with self.assertRaisesRegex(ValueError, "Synthetic demo approvals"):
            build_dossier(case)

    def test_demo_route_package_cannot_be_smuggled_by_removing_all_demo_flags(self):
        package = build_demo_package()
        package.pop("demo_profile")
        for route in package["routes"].values():
            for case in route["cases"].values():
                case.pop("demo_profile", None)
        with self.assertRaises(ValueError):
            build_route_comparison(package)

    def test_changed_document_invalidates_financial_approval_digest(self):
        package = build_demo_package()
        case = package["routes"]["localization"]["cases"]["base"]
        case["patient_forecast"]["inputs"]["net_price_per_unit"]["value"] += 1
        with self.assertRaisesRegex(ValueError, "approval|approved_input_sha256|both current approvals"):
            build_dossier(case, allow_demo=True)


    def test_changed_identity_evidence_invalidates_identity_approval_digest(self):
        package = build_demo_package()
        case = package["routes"]["localization"]["cases"]["base"]
        case["candidate"]["registry_match"]["matched_interventions"].append("different intervention")
        with self.assertRaisesRegex(ValueError, "identity evidence changed after review"):
            build_dossier(case, allow_demo=True)

    def test_missing_inputs_remain_null_and_block_npv(self):
        missing = {"value": None, "status": "missing", "missing_reason": "not supplied"}
        model = {
            "currency": "RUB",
            "base_year": 2027,
            "horizon_years": 1,
            "money_basis": "nominal",
            "discount_rate_basis": "nominal",
            "tax_treatment": {"izvarino": "pre_tax", "manufacturing_partner": "pre_tax"},
            "discount_rate": {"izvarino": deepcopy(missing), "manufacturing_partner": deepcopy(missing)},
            "routes": {"izvarino": "own_development", "manufacturing_partner": None},
            "events": [],
            "cash_flows": [{
                "id": "missing_development_budget",
                "owner": "izvarino",
                "category": "clinical_development",
                "year": 0,
                "direction": "outflow",
                "amount": deepcopy(missing),
                "currency": "RUB",
                "conditional_on": None,
                "internal_transfer": False,
                "transaction_id": None,
            }],
        }
        result = calculate(model)
        company = result["perspectives"]["izvarino"]
        self.assertEqual(company["status"], "incomplete")
        self.assertIsNone(company["metrics"]["expected_npv"])
        self.assertIn("cash_flows[missing_development_budget].amount", company["missing_inputs"])
        self.assertIn("discount_rate.izvarino", company["missing_inputs"])


    def test_empty_financial_inputs_return_partial_without_inventing_npv(self):
        package = build_demo_package()
        case = package["routes"]["development"]["cases"]["base"]
        case["patient_forecast"]["inputs"]["base_year"] = {"value": None, "status": "missing"}
        case["patient_forecast"]["inputs"]["horizon_years"] = {"value": None, "status": "missing"}
        case["integration"] = {
            "currency": None, "treatment_unit": None, "price_basis": None, "launch_event_id": None,
        }
        case["cashflow_model"] = {}
        case["cashflow_coverage"] = {}
        case["candidate"]["review"]["approved_input_sha256"] = candidate_approval_digest(case)
        result = build_dossier(case, allow_demo=True)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["patient_forecast"]["annual_schedule"], [])
        self.assertIsNone(result["cashflow"]["perspectives"]["izvarino"]["metrics"]["expected_npv"])
        self.assertIn("patient_forecast.base_year", result["missing_inputs"])
        self.assertIn("cashflow_model.cash_flows", result["missing_inputs"])
        self.assertIn("integration.currency", result["missing_inputs"])

    def test_zero_is_a_real_numeric_value_not_missing(self):
        model = {
            "currency": "RUB",
            "base_year": 2027,
            "horizon_years": 1,
            "money_basis": "nominal",
            "discount_rate_basis": "nominal",
            "tax_treatment": {"izvarino": "pre_tax", "manufacturing_partner": "pre_tax"},
            "discount_rate": {
                "izvarino": {"value": 0, "status": "scenario", "assumption": "zero-rate test"},
                "manufacturing_partner": {"value": 0, "status": "scenario", "assumption": "zero-rate test"},
            },
            "routes": {"izvarino": "own_development", "manufacturing_partner": None},
            "events": [],
            "cash_flows": [{
                "id": "zero_development_cost",
                "owner": "izvarino",
                "category": "clinical_development",
                "year": 0,
                "direction": "outflow",
                "amount": {"value": 0, "status": "scenario", "assumption": "explicit zero"},
                "currency": "RUB",
                "conditional_on": None,
                "internal_transfer": False,
                "transaction_id": None,
            }],
        }
        result = calculate(model)
        company = result["perspectives"]["izvarino"]
        self.assertEqual(company["status"], "complete")
        self.assertEqual(company["metrics"]["expected_npv"], 0)
        self.assertEqual(company["missing_inputs"], [])
        self.assertFalse(company["metrics"]["probabilistic_model_specified"])
        self.assertEqual(company["metrics"]["npv_basis"], "deterministic_cash_flows")
        self.assertIsNone(company["metrics"]["probability_positive_npv"])
        self.assertIsNone(company["metrics"]["npv_p50"])


if __name__ == "__main__":
    unittest.main()

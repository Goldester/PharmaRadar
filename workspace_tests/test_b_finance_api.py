"""Isolated synthetic finance acceptance through real API, queue and engine."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import json
import unittest

from workspace_tests.b_http_client import TestClient
from pharmaradar.api import create_app
from pharmaradar.review_approval import CHECKS
from radar.commercial.xlsx_export import _cashflow_rows

HEADERS = {"X-PharmaRadar": "1"}


def pending_packet():
    template = Path(__file__).resolve().parents[1] / "radar/commercial/templates/commercial_dossier.template.json"
    p = json.loads(template.read_text(encoding="utf8"))
    nct, label, indication = "NCT00000001", "Synthetic only", "Synthetic condition"
    source = {"url": "https://clinicaltrials.gov/api/v2/studies/" + nct,
              "retrieved_at": "2026-01-01T00:00:00Z", "sha256": "a"*64}
    c = p["candidate"]
    c.update(nct=nct, label=label, indication=indication, molecule_id=None, ranking_provenance=None,
             registry_match={"nct":nct,"exact_match":True,"matched_search_terms":[label],
                 "matched_interventions":[label],"matched_intervention_types":["DRUG"],
                 "conditions":[indication],"source":source},
             discovery={"cohort":{"nct":nct,"source":source,"conditions":[indication],
                                 "interventions":[{"type":"DRUG","name":label}]},
                        "review_triage":{"focus_condition":indication},"evidence_candidates":[]},
             selection_provenance={"schema":"pharmaradar.commercial.direct_selection.v1",
                 "source":"user_query","query":label,"nct":nct,"indication":indication,
                 "draft_sha256":"b"*64,"search_terms":[label],"registry_source":source,"cohort_source":source})
    c["review_decisions"].update(kind="chronic",nct=nct)

    def ev(value):
        return {"status":"scenario","value":value,"assumption":"Synthetic only"}

    p["patient_forecast"]["inputs"] = {key:ev(value) for key,value in dict(
        base_year=2027,horizon_years=2,existing_eligible=120,new_eligible_annual=0,
        access_fraction=1,share_fraction=1,units_per_month=1,duration_months=12,
        net_price_per_unit=10,variable_cost_per_unit=0,royalty_fraction=0,
        fixed_annual_cost=0,monthly_discontinuation_fraction=0).items()}
    p["integration"].update(currency="RUB",treatment_unit="pack",price_basis="per_treatment_unit")
    model = p["cashflow_model"]
    model.update(currency="RUB",base_year=2026,horizon_years=3,money_basis="nominal",
        discount_rate_basis="nominal",routes={"izvarino":"license_in","manufacturing_partner":None},
        tax_treatment={"izvarino":"pre_tax","manufacturing_partner":"pre_tax"})
    model["discount_rate"]["izvarino"] = ev(.1)
    model["events"][0].update(year=1,conditional_probability=ev(1))
    model["cash_flows"] = [{"id":"synthetic-upfront","owner":"izvarino","category":"license_upfront",
        "year":0,"direction":"outflow","currency":"RUB","amount":ev(100),"conditional_on":None,
        "internal_transfer":False,"transaction_id":None}]
    for owner,status in (("izvarino","complete"),("manufacturing_partner","not_modelled")):
        p["cashflow_coverage"][owner].update(status=status,reviewer="Synthetic reviewer",
                                           reviewed_at="2026-01-01",rationale="Synthetic only")
    return p


class FinanceApiTests(unittest.TestCase):
    def calculate(self,client,packet):
        response = client.post("/api/v1/jobs",headers=HEADERS,json={"kind":"finance","query":"","payload":json.dumps(packet)})
        self.assertEqual(response.status_code,200,response.text)
        ident=response.json()["id"]
        deadline=monotonic()+10
        while monotonic()<deadline:
            state=client.get("/api/v1/jobs/"+ident).json()
            if state["status"] not in ("queued","running"):
                return state
            sleep(.02)
        self.fail("Finance job did not finish")

    def approve(self,client,packet,gate):
        record={"reviewer":"Synthetic "+gate,"reviewed_at":"2026-01-01","rationale":"Synthetic only"}
        if gate=="identity":
            record.update(evidence_locator="Synthetic locator",**{key:True for key in CHECKS})
        else:
            record["assumptions_confirmed"]=True
        response=client.post("/api/v1/review-approval",headers=HEADERS,json={"packet":packet,"gate":gate,"record":record})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_real_finance_and_stale_approval(self):
        with TemporaryDirectory() as home, TestClient(create_app(home),base_url="http://localhost") as client:
            packet=pending_packet()
            self.assertEqual(self.calculate(client,packet)["status"],"failed")
            identity=self.approve(client,packet,"identity")
            self.assertEqual(self.calculate(client,identity)["status"],"failed")
            signed=self.approve(client,identity,"commercial")
            state=self.calculate(client,signed)
            self.assertEqual(state["status"],"done",state)
            result=state["result"]
            self.assertEqual([r["gross_net_price_revenue"] for r in result["patient_forecast"]["annual_schedule"]],[7800,6600,0])
            self.assertAlmostEqual(result["cashflow"]["perspectives"]["izvarino"]["metrics"]["expected_npv"],12445.454545454544)
            self.assertEqual(result["cashflow"]["perspectives"]["manufacturing_partner"]["status"],"not_modelled")
            edited=deepcopy(signed)
            edited["patient_forecast"]["inputs"]["net_price_per_unit"]["value"]=20
            self.assertEqual(self.calculate(client,edited)["status"],"failed")
            self.assertEqual(edited["candidate"]["identity_review"],signed["candidate"]["identity_review"])
            refreshed=self.approve(client,edited,"commercial")
            self.assertEqual(self.calculate(client,refreshed)["status"],"done")
            edited["patient_forecast"]["inputs"]["access_fraction"]["value"]=2
            self.assertEqual(self.calculate(client,self.approve(client,edited,"commercial"))["status"],"failed")


    def test_conditional_route_draft_two_approvals_and_standard_xlsx(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from radar.commercial.auto_route_draft import POLICY, ROUTES, SCENARIOS
        from radar.commercial.xlsx_export import ROUTE_NAMES, _cell
        from radar.commercial.scenario_ranges import FIELD_UNITS, build_scenario_ranges

        def attach_complete_intake(packet):
            c = packet["candidate"]
            scope = {
                "molecule": c["label"], "indication": c["indication"], "nct": c["nct"],
                "territory": "RU", "demand_kind": "chronic",
                "population_definition": "Synthetic conditional cohort for API regression only.",
                "protocol_applicability": {
                    "status": "partial", "missing_criteria": ["RU eligible cohort not source-verified"],
                },
            }
            values = {
                "eligible_patients": (100, 1000, 10000),
                "new_eligible_annual": (10, 100, 1000),
                "access_fraction": (0.10, 0.35, 0.70),
                "share_fraction": (0.03, 0.15, 0.35),
                "duration_months": (6, 12, 24),
                "packs_per_treated_patient_year": (6, 12, 24),
                "manufacturer_net_rub_per_pack": (1000, 10000, 100000),
                "monthly_discontinuation_fraction": (0.01, 0.04, 0.08),
                "regulatory": (8000000, 20000000, 50000000),
                "development.clinical_development": (50000000, 120000000, 300000000),
                "development.product_cogs": (600, 3500, 20000),
                "development.commercialization": (5000000, 15000000, 30000000),
                "licensing.license_upfront": (20000000, 80000000, 200000000),
                "licensing.license_milestone": (10000000, 40000000, 100000000),
                "licensing.royalty": (0.03, 0.08, 0.15),
                "variable_cost_per_unit": (600, 3500, 20000),
                "fixed_annual_cost": (5000000, 15000000, 30000000),
                "localization.technology_transfer_fee": (10000000, 40000000, 100000000),
                "localization.capex": (15000000, 60000000, 150000000),
                "localization.manufacturing_service": (650, 4500, 30000),
                "localization.production_cogs": (552.5, 3150, 16500),
                "rights_acquisition.rights_acquisition": (50000000, 200000000, 500000000),
                "rights_acquisition.acquisition_milestone": (15000000, 60000000, 150000000),
                "rights_acquisition.royalty": (0.03, 0.08, 0.15),
                "rights_acquisition.product_cogs": (600, 3500, 20000),
                "rights_acquisition.commercialization": (5000000, 15000000, 30000000),
            }
            stress = {
                field: {
                    "low": triple[0], "base": triple[1], "high": triple[2],
                    "unit": FIELD_UNITS[field], "status": "scenario_range",
                    "method": "Synthetic test-only stress coordinate; not a source observation.",
                    "assumption": "Synthetic conditional sensitivity only; not an empirical market estimate.",
                }
                for field, triple in values.items()
            }
            ranges = build_scenario_ranges(scope, {}, stress_inputs=stress)
            self.assertTrue(ranges["readiness"]["can_calculate_npv"], ranges["readiness"])
            facts = {
                field: {"value": None, "unit": FIELD_UNITS[field], "status": "missing",
                        "missing_reason": "Synthetic fixture has no source evidence."}
                for field in (
                    "eligible_patients", "new_eligible_annual", "access_fraction", "share_fraction",
                    "duration_months", "packs_per_treated_patient_year", "manufacturer_net_rub_per_pack",
                )
            }
            scenarios = {
                name: {"forecast_prefill": {"kind": "chronic", "inputs": {}}}
                for name in SCENARIOS
            }
            c["review_decisions"].update(kind="chronic", nct=c["nct"], reviews={}, assumptions={})
            manual_price = {
                "value": 12345, "unit": "RUB_per_pack", "status": "scenario",
                "method": "User-entered scenario override for API regression only.",
                "assumption": "Manual net-price override belongs only to the base scenario.",
                "confidence": "low", "provenance_tier": "manual_scenario",
                "usable_in_financial_model": True, "scenario_id": "base", "intake_scenario": "base",
            }
            scenarios["base"]["forecast_prefill"]["inputs"]["net_price_per_unit"] = deepcopy(manual_price)
            c["research_context"] = {"auto_finance_intake": {
                "schema": "pharmaradar.commercial.auto_finance_intake.v1",
                "scope": scope, "source_inputs": facts, "scenarios": scenarios,
                "selected_forecast_scenario": "base",
                "scenario_ranges": ranges,
                "multi_year_forecast": {"suggested_demand_kind": "chronic"},
            }}
            packet["patient_forecast"]["inputs"] = {"net_price_per_unit": deepcopy(manual_price)}
            return packet

        with TemporaryDirectory() as home, TestClient(create_app(home),base_url="http://localhost") as client:
            packet = attach_complete_intake(pending_packet())

            def calculate_envelope(value):
                reply=client.post("/api/v1/jobs",headers=HEADERS,json={
                    "kind":"finance","query":"","operation":"route-comparison","payload":json.dumps(value)})
                self.assertEqual(reply.status_code,200,reply.text)
                ident=reply.json()["id"]
                deadline=monotonic()+20
                while monotonic()<deadline:
                    state=client.get("/api/v1/jobs/"+ident).json()
                    if state["status"] not in ("queued","running"):
                        return ident,state
                    sleep(.02)
                self.fail("Conditional finance job did not finish")

            def approve(value,gate,**extra):
                record=dict(reviewer="Synthetic QA "+gate,reviewed_at="2026-01-01",
                    rationale="Synthetic conditional sensitivity regression only",all_cases_confirmed=True)
                if gate=="identity":
                    record.update(evidence_locator="Synthetic locator",**{key:True for key in CHECKS})
                else:
                    record.update(assumptions_confirmed=True,conditional_coverage_confirmed=True,no_project_confirmed=True)
                record.update(extra)
                return client.post("/api/v1/review-approval",headers=HEADERS,json={"packet":value,"gate":gate,"record":record})

            # A missing required net price must be an explicit blocker, not a
            # zero, unrelated comparator or generic GRID default.
            blocked_packet = deepcopy(packet)
            blocked_intake = blocked_packet["candidate"]["research_context"]["auto_finance_intake"]
            blocked_ranges = blocked_intake["scenario_ranges"]
            for name in SCENARIOS:
                price = blocked_ranges["scenarios"][name]["inputs"]["manufacturer_net_rub_per_pack"]
                price.update(value=None, status="missing", usable_in_financial_model=False,
                             missing_reason="QA intentionally removed required manufacturer net price.")
                blocked_ranges["scenarios"][name]["usable_in_financial_model"] = False
            blocked_ranges["readiness"].update(
                status="partial", can_calculate_npv=False,
                calculation_blockers=[
                    {"scenario": name, "field": "manufacturer_net_rub_per_pack",
                     "reason": "Required net price deliberately removed by QA."}
                    for name in SCENARIOS
                ],
            )
            blocked_response = client.post("/api/v1/finance-route-draft",headers=HEADERS,json=blocked_packet)
            self.assertEqual(blocked_response.status_code,200,blocked_response.text)
            blocked = blocked_response.json()
            self.assertEqual(blocked["status"],"blocked")
            self.assertEqual(blocked["routes"],{})
            self.assertTrue(any(x["field"]=="manufacturer_net_rub_per_pack" for x in blocked["blockers"]))
            blocked_id,blocked_state=calculate_envelope(blocked)
            self.assertEqual(blocked_state["status"],"failed",blocked_state)
            self.assertNotEqual(client.get("/api/v1/jobs/"+blocked_id+"/result.xlsx").status_code,200)

            response = client.post("/api/v1/finance-route-draft",headers=HEADERS,json=packet)
            self.assertEqual(response.status_code,200,response.text)
            draft=response.json()
            self.assertEqual(draft["status"],"ready",draft)
            self.assertTrue(draft["readiness"]["can_calculate_npv"])
            self.assertEqual(draft["conditional_policy"], POLICY)
            self.assertEqual(set(draft["routes"]),set(ROUTES))
            signatures = set()
            for name in SCENARIOS:
                base_case = draft["routes"]["development"]["cases"][name]
                forecast_inputs = base_case["patient_forecast"]["inputs"]
                original = base_case["candidate"]["research_context"]["auto_finance_intake"]["source_inputs"]
                self.assertIsNone(original["eligible_patients"]["value"])
                self.assertIsNone(original["manufacturer_net_rub_per_pack"]["value"])
                self.assertEqual(forecast_inputs["existing_eligible"]["provenance_tier"],"stress")
                self.assertTrue(forecast_inputs["existing_eligible"]["usable_in_financial_model"])
                self.assertTrue(forecast_inputs["net_price_per_unit"]["usable_in_financial_model"])
                self.assertEqual(forecast_inputs["net_price_per_unit"]["status"],"scenario")
                self.assertTrue(forecast_inputs["net_price_per_unit"]["assumption"])
                self.assertEqual(
                    forecast_inputs["net_price_per_unit"]["value"],
                    {"pessimistic": 1000, "base": 12345, "optimistic": 100000}[name],
                )
                for field, unit in (("base_year", "calendar_year"), ("horizon_years", "years")):
                    record = forecast_inputs[field]
                    self.assertEqual(record["unit"], unit)
                    self.assertEqual(record["scenario_id"], name)
                    self.assertTrue(record["usable_in_financial_model"])
                    self.assertEqual(record["status"], "scenario")
                signatures.add((
                    forecast_inputs["existing_eligible"]["value"],
                    forecast_inputs["new_eligible_annual"]["value"],
                    forecast_inputs["access_fraction"]["value"],
                    forecast_inputs["share_fraction"]["value"],
                    forecast_inputs["duration_months"]["value"],
                    forecast_inputs["net_price_per_unit"]["value"],
                ))
            self.assertEqual(len(signatures),3)

            # Reproduce the original admission bug directly: keep all 12
            # scenario forecasts and cash-flow amounts numeric and explicitly
            # usable, but flip the authoritative readiness flag to false.
            # Even after both approvals for that exact packet, no NPV/XLSX may
            # be produced while can_calculate_npv is false.
            unready_numeric = deepcopy(draft)
            for route in ROUTES:
                for name in SCENARIOS:
                    case = unready_numeric["routes"][route]["cases"][name]
                    intake = case["candidate"]["research_context"]["auto_finance_intake"]
                    intake["scenario_ranges"]["readiness"].update(
                        status="partial", can_calculate_npv=False,
                        calculation_blockers=[{
                            "scenario": name,
                            "field": "manufacturer_net_rub_per_pack",
                            "reason": "QA: readiness deliberately set false while numeric inputs remain.",
                        }],
                    )
            unready_identity = approve(unready_numeric,"identity")
            self.assertEqual(unready_identity.status_code,200,unready_identity.text)
            unready_commercial = approve(unready_identity.json(),"commercial")
            self.assertEqual(unready_commercial.status_code,200,unready_commercial.text)
            unready_id,unready_state = calculate_envelope(unready_commercial.json())
            self.assertEqual(unready_state["status"],"failed",unready_state)
            self.assertNotEqual(
                client.get("/api/v1/jobs/"+unready_id+"/result.xlsx").status_code,200,
                "A numerically populated packet with can_calculate_npv=false must not expose an XLSX.",
            )

            for route in ROUTES:
                cases=draft["routes"][route]["cases"]
                self.assertEqual(set(cases),set(SCENARIOS))
                for case in cases.values():
                    self.assertEqual(case["candidate"]["identity_review"]["status"],"pending")
                    self.assertEqual(case["candidate"]["review"]["status"],"pending")
                    original=case["candidate"]["research_context"]["auto_finance_intake"]["source_inputs"]
                    self.assertIsNone(original["eligible_patients"]["value"])
                    self.assertIsNone(original["manufacturer_net_rub_per_pack"]["value"])
                    self.assertEqual(case["route_evidence"],{})
                    for item in case["patient_forecast"]["inputs"].values():
                        self.assertIsNot(item.get("usable_in_financial_model"),False)

            self.assertEqual(calculate_envelope(draft)[1]["status"],"failed")
            self.assertNotEqual(approve(draft,"identity",all_cases_confirmed=False).status_code,200)
            response=approve(draft,"identity")
            self.assertEqual(response.status_code,200,response.text)
            identity=response.json()
            self.assertEqual(calculate_envelope(identity)[1]["status"],"failed")
            self.assertNotEqual(approve(identity,"commercial",conditional_coverage_confirmed=False).status_code,200)
            response=approve(identity,"commercial")
            self.assertEqual(response.status_code,200,response.text)
            signed=response.json()
            ident,state=calculate_envelope(signed)
            self.assertEqual(state["status"],"done",str(state)[:4000])
            result=state["result"]
            self.assertIsNone(result["decision"]["first_route_to_study"])
            self.assertEqual(result["refusal"]["expected_npv"],0)
            self.assertEqual(set(result["decision"]["conditional_scenario_priority"]),set(SCENARIOS))
            for route in ROUTES:
                for name in SCENARIOS:
                    calculated=result["calculations"][route]["cases"][name]
                    forecast=calculated["patient_forecast"]
                    self.assertGreater(len(forecast["annual_schedule"]),1)
                    self.assertTrue(all(row["gross_net_price_revenue"] is not None for row in forecast["annual_schedule"]))
                    self.assertIsNotNone(result["routes"][route]["scenarios"][name]["perspectives"]["izvarino"]["expected_npv"])
                    self.assertEqual(result["routes"][route]["scenarios"][name]["feasibility"]["status"],"needs_evidence")
                self.assertIsNotNone(result["decision"]["break_even"][route]["break_even_net_price_per_unit"])
            self.assertIsNotNone(result["routes"]["localization"]["scenarios"]["base"]["perspectives"]["manufacturing_partner"]["expected_npv"])

            # The API route-comparison job must reject a numerically present
            # forecast coordinate without an explicit usable marker, even after
            # both reviewers sign that exact packet.
            unusable = deepcopy(draft)
            unusable["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["access_fraction"].pop("usable_in_financial_model", None)
            identity_unusable = approve(unusable,"identity")
            if identity_unusable.status_code == 200:
                commercial_unusable = approve(identity_unusable.json(),"commercial")
                if commercial_unusable.status_code == 200:
                    unusable_id,unusable_state=calculate_envelope(commercial_unusable.json())
                    self.assertEqual(unusable_state["status"],"failed",unusable_state)
                else:
                    self.assertNotEqual(commercial_unusable.status_code,200)
            else:
                self.assertNotEqual(identity_unusable.status_code,200)

            from radar.commercial.auto_route_draft import validate_conditional_ledger
            for kind in ("discount_rate", "event_probability", "cashflow_amount"):
                unmarked_case=deepcopy(draft["routes"]["development"]["cases"]["base"])
                if kind=="discount_rate":
                    record=unmarked_case["cashflow_model"]["discount_rate"]["izvarino"]
                elif kind=="event_probability":
                    record=unmarked_case["cashflow_model"]["events"][0]["conditional_probability"]
                else:
                    record=unmarked_case["cashflow_model"]["cash_flows"][0]["amount"]
                record.pop("usable_in_financial_model",None)
                with self.assertRaisesRegex(ValueError,"explicit usable approval"):
                    validate_conditional_ledger(unmarked_case,"development","base")

            response=client.get("/api/v1/jobs/"+ident+"/result.xlsx",timeout=30)
            self.assertEqual(response.status_code,200,response.text if response.status_code!=200 else "")
            book=load_workbook(BytesIO(response.content),data_only=True)
            for i,route in enumerate(ROUTES,start=2):
                value=book["Матрица маршрутов"].cell(i,5).value
                self.assertAlmostEqual(value,result["routes"][route]["scenarios"]["base"]["perspectives"]["izvarino"]["expected_npv"],places=4)
            self.assertEqual(book["Матрица маршрутов"]["E6"].value,0)
            approved=[row for row in book["Подтверждения"].values if row[3]=="Подтверждено"]
            self.assertEqual(len(approved),24)
            self.assertTrue(all(isinstance(row[6],str) and len(row[6])==64 for row in approved))
            self.assertTrue(all(row[8]=="Тестовое подтверждение · QA ONLY · не экспертное" for row in approved))
            self.assertTrue(any(row[0]=="Условный экономический приоритет" for row in book["Итог"].values))
            evidence_rows=list(book["Доказательства"].values)[1:]
            base_range=draft["routes"]["development"]["cases"]["base"]["candidate"]["research_context"]["auto_finance_intake"]["scenario_ranges"]["scenarios"]["base"]["inputs"]["eligible_patients"]
            evidence_marker=_cell("scenario_ranges.scenarios.base.inputs.eligible_patients")
            matching=[row for row in evidence_rows if evidence_marker in str(row[0])]
            self.assertTrue(matching)
            self.assertEqual(matching[0][1],base_range["value"])
            self.assertEqual(matching[0][2],_cell(base_range["unit"]))
            self.assertEqual(matching[0][3],_cell(base_range["status"]))
            self.assertEqual(matching[0][9],_cell(base_range["method"]))
            self.assertEqual(matching[0][10],_cell(base_range["assumption"]))
            self.assertEqual(matching[0][13],_cell(base_range["provenance_tier"]))
            self.assertEqual(matching[0][14],_cell(base_range["confidence"]))
            self.assertEqual(matching[0][15], "Стресс-допущение")
            self.assertEqual(matching[0][16], "Очень низкая")
            threshold_sheet=book["Приоритет и пороги"]
            for route in ROUTES:
                threshold_rows=[row for row in threshold_sheet.iter_rows(min_row=2,values_only=True)
                                if row[0]==ROUTE_NAMES[route]]
                self.assertTrue(threshold_rows,route)
                threshold = result["decision"]["break_even"][route]
                self.assertAlmostEqual(
                    threshold_rows[0][6],
                    threshold["break_even_net_price_per_unit"],
                    places=4,
                )
                self.assertEqual(threshold_rows[0][7], _cell(threshold.get("price_unit")))
                self.assertEqual(threshold_rows[0][8], _cell(threshold.get("basis")))
                self.assertEqual(threshold_rows[0][9], _cell(threshold.get("limitation")))
                self.assertEqual(threshold_rows[0][10], _cell(threshold.get("npv_basis")))
                self.assertTrue(threshold_rows[0][16],route)
            book.close()

            stale=deepcopy(signed)
            stale["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"]*=2
            self.assertEqual(calculate_envelope(stale)[1]["status"],"failed")
            stale=deepcopy(signed)
            stale.pop("refusal")
            self.assertEqual(calculate_envelope(stale)[1]["status"],"failed")

    def test_cashflow_export_has_readable_provenance_and_confidence_labels(self):
        case = {"cashflow_model": {"cash_flows": [
            {"id": "stress", "amount": {"value": 1, "provenance_tier": "stress", "confidence": "very_low"}},
            {"id": "missing", "amount": {"value": 0, "provenance_tier": "missing", "confidence": "very_low"}},
        ]}}
        rows = _cashflow_rows([("base", "development", case)])
        self.assertEqual(rows[0][20], "stress")
        self.assertEqual(rows[0][22], "Стресс-допущение")
        self.assertEqual(rows[0][23], "Очень низкая")
        self.assertEqual(rows[1][20], "missing")
        self.assertEqual(rows[1][22], "missing")


if __name__=="__main__":
    unittest.main()

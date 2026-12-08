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

HEADERS = {"X-PharmaRadar": "1"}


def pending_packet(nct="NCT00000001", label="Synthetic only", indication="Synthetic condition"):
    template = Path(__file__).resolve().parents[1] / "radar/commercial/templates/commercial_dossier.template.json"
    p = json.loads(template.read_text(encoding="utf8"))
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


    def test_conditional_route_draft_blocks_incomplete_scenario_inputs(self):
        from radar.commercial.auto_route_draft import SCENARIOS

        packet = pending_packet("NCT07363252", "Osimertinib", "EGFR-mutated NSCLC")
        packet["patient_forecast"]["inputs"] = {}
        c = packet["candidate"]
        scenarios = {}
        for name in SCENARIOS:
            scenarios[name] = {"inputs": {
                "eligible_patients": {"value": 100, "unit": "patients_RU", "status": "scenario",
                    "scenario_id": name, "provenance_tier": "stress", "method": "QA stress fixture",
                    "assumption": "QA ONLY stress cohort", "confidence": "very_low"},
            }}
        # Deliberately omit the base net-price range. A generic route GRID must
        # not silently fill this required commercial driver.
        packet["candidate"]["research_context"] = {"auto_finance_intake": {
            "schema": "pharmaradar.commercial.auto_finance_intake.v1",
            "scope": {"nct": c["nct"], "indication": c["indication"], "territory": "RU"},
            "selected_forecast_scenario": "base",
            "source_inputs": {
                "eligible_patients": {"value": None, "unit": "patients_RU", "status": "missing"},
                "manufacturer_net_rub_per_pack": {"value": None, "unit": "RUB_per_pack_manufacturer_net", "status": "missing"},
            },
            "scenario_ranges": {"scenarios": scenarios},
            "scenarios": {name: {"forecast_prefill": {"kind": "chronic", "inputs": {}}} for name in SCENARIOS},
        }}
        with TemporaryDirectory() as home, TestClient(create_app(home),base_url="http://localhost") as client:
            response=client.post("/api/v1/finance-route-draft",headers=HEADERS,json=packet)
            self.assertGreaterEqual(response.status_code,400,response.text)
            self.assertIn("NPV",response.text)
            self.assertIn("pessimistic.new_eligible_annual",response.text)
            self.assertIn("base.net_price_per_unit",response.text)
            self.assertIn("optimistic.monthly_discontinuation_fraction",response.text)

    def test_conditional_route_draft_two_approvals_and_standard_xlsx(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from radar.commercial.auto_route_draft import POLICY, ROUTES, SCENARIOS, validate_conditional_ledger

        def range_input(value, unit, scenario, label):
            return {
                "value": value, "unit": unit, "status": "scenario",
                "source": None, "source_date": None,
                "method": "QA-only explicit scenario fixture; not a sourced Russian fact.",
                "assumption": "QA ONLY: " + label + "; hypothetical sensitivity, not observed market data.",
                "confidence": "very_low", "provenance_tier": "stress",
                "scenario_id": scenario, "usable_in_financial_model": False,
            }

        def complete_packet(nct, label, indication):
            packet = pending_packet(nct, label, indication)
            packet["patient_forecast"]["inputs"] = {}
            c = packet["candidate"]
            c["review_decisions"]["kind"] = "chronic"
            c["research_context"] = {"auto_finance_intake": {
                "schema": "pharmaradar.commercial.auto_finance_intake.v1",
                "scope": {"nct": nct, "indication": indication, "territory": "RU"},
                # Source facts stay missing. Explicit stress coordinates are
                # scenario-only and are copied into a separate admitted input.
                "source_inputs": {
                    "eligible_patients": {"value": None, "unit": "patients_RU", "status": "missing"},
                    "access_fraction": {"value": None, "unit": "fraction_of_eligible", "status": "missing"},
                    "share_fraction": {"value": None, "unit": "fraction_of_accessible", "status": "missing"},
                    "packs_per_treated_patient_year": {"value": None, "unit": "pack_equivalents_per_patient_52_weeks", "status": "missing"},
                    "manufacturer_net_rub_per_pack": {"value": None, "unit": "RUB_per_pack_manufacturer_net", "status": "missing"},
                },
                "selected_forecast_scenario": "base",
                "financial_readiness": {
                    "status": "blocked", "can_calculate_npv": False,
                    "missing_inputs": ["eligible_patients", "manufacturer_net_rub_per_pack",
                                       "both_current_expert_approvals", "owner_specific_route_cashflow_ledgers"],
                },
                "scenario_ranges": {
                    "readiness": {"status": "partial", "can_calculate_npv": False,
                                  "missing_inputs": ["eligible_patients", "manufacturer_net_rub_per_pack"]},
                    "scenarios": {},
                },
                "scenarios": {name: {"forecast_prefill": {"kind": "chronic", "inputs": {}}} for name in SCENARIOS},
            }}
            values = {
                "pessimistic": {
                    "eligible_patients": (100, "patients_RU"),
                    "new_eligible_annual": (10, "patients_per_year"),
                    "access_fraction": (0.10, "fraction_of_eligible"),
                    "share_fraction": (0.03, "fraction_of_accessible"),
                    "packs_per_treated_patient_year": (12, "pack_equivalents_per_patient_52_weeks"),
                    "duration_months": (6, "months_per_patient_course"),
                    "monthly_discontinuation_fraction": (0.08, "fraction"),
                    "manufacturer_net_rub_per_pack": (1000, "RUB_per_pack_manufacturer_net"),
                },
                "base": {
                    "eligible_patients": (1000, "patients_RU"),
                    "new_eligible_annual": (100, "patients_per_year"),
                    "access_fraction": (0.35, "fraction_of_eligible"),
                    "share_fraction": (0.15, "fraction_of_accessible"),
                    "packs_per_treated_patient_year": (12, "pack_equivalents_per_patient_52_weeks"),
                    "duration_months": (12, "months_per_patient_course"),
                    "monthly_discontinuation_fraction": (0.04, "fraction"),
                    "manufacturer_net_rub_per_pack": (10000, "RUB_per_pack_manufacturer_net"),
                },
                "optimistic": {
                    "eligible_patients": (10000, "patients_RU"),
                    "new_eligible_annual": (1000, "patients_per_year"),
                    "access_fraction": (0.70, "fraction_of_eligible"),
                    "share_fraction": (0.35, "fraction_of_accessible"),
                    "packs_per_treated_patient_year": (12, "pack_equivalents_per_patient_52_weeks"),
                    "duration_months": (24, "months_per_patient_course"),
                    "monthly_discontinuation_fraction": (0.01, "fraction"),
                    "manufacturer_net_rub_per_pack": (100000, "RUB_per_pack_manufacturer_net"),
                },
            }
            for scenario in SCENARIOS:
                packet["candidate"]["research_context"]["auto_finance_intake"]["scenario_ranges"]["scenarios"][scenario] = {
                    "inputs": {field: range_input(value, unit, scenario, field)
                               for field, (value, unit) in values[scenario].items()}
                }
            return packet

        def calculate_envelope(client, value):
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

        def approve(client, value, gate):
            record=dict(reviewer="Synthetic QA ONLY "+gate,reviewed_at="2026-01-01",
                rationale="Synthetic conditional sensitivity regression only; not a real expert approval.",
                all_cases_confirmed=True)
            if gate=="identity":
                record.update(evidence_locator="Synthetic QA-only locator",**{key:True for key in CHECKS})
            else:
                record.update(assumptions_confirmed=True,conditional_coverage_confirmed=True,no_project_confirmed=True)
            return client.post("/api/v1/review-approval",headers=HEADERS,json={"packet":value,"gate":gate,"record":record})

        for nct, label, indication in (
            ("NCT07363252", "Osimertinib QA fixture", "EGFR-mutated NSCLC"),
            ("NCT03626688", "Ralinepag QA fixture", "Pulmonary Arterial Hypertension"),
        ):
            with self.subTest(nct=nct), TemporaryDirectory() as home, TestClient(create_app(home),base_url="http://localhost") as client:
                packet=complete_packet(nct,label,indication)
                response=client.post("/api/v1/finance-route-draft",headers=HEADERS,json=packet)
                self.assertEqual(response.status_code,200,response.text)
                draft=response.json()
                self.assertEqual(draft["conditional_policy"],POLICY)
                self.assertFalse(draft["financial_admission"]["can_calculate_npv"])
                self.assertTrue(draft["financial_admission"]["scenario_inputs_complete"])
                self.assertEqual(set(draft["routes"]),set(ROUTES))
                for route in ROUTES:
                    cases=draft["routes"][route]["cases"]
                    self.assertEqual(set(cases),set(SCENARIOS))
                    for name,case in cases.items():
                        self.assertEqual(case["candidate"]["identity_review"]["status"],"pending")
                        self.assertEqual(case["candidate"]["review"]["status"],"pending")
                        original=case["candidate"]["research_context"]["auto_finance_intake"]["source_inputs"]
                        self.assertIsNone(original["eligible_patients"]["value"])
                        self.assertIsNone(original["manufacturer_net_rub_per_pack"]["value"])
                        self.assertTrue(all(v["usable_in_financial_model"] is True
                                            for v in case["patient_forecast"]["inputs"].values()))
                        self.assertEqual(case["patient_forecast"]["inputs"]["existing_eligible"]["scenario_id"],name)
                        self.assertEqual(case["route_evidence"],{})

                self.assertEqual(calculate_envelope(client,draft)[1]["status"],"failed")
                response=approve(client,draft,"identity")
                self.assertEqual(response.status_code,200,response.text)
                identity=response.json()
                self.assertEqual(calculate_envelope(client,identity)[1]["status"],"failed")
                response=approve(client,identity,"commercial")
                self.assertEqual(response.status_code,200,response.text)
                signed=response.json()
                ident,state=calculate_envelope(client,signed)
                self.assertEqual(state["status"],"done",str(state)[:4000])
                result=state["result"]
                self.assertTrue(result["financial_admission"]["can_calculate_npv"])
                self.assertTrue(result["financial_admission"]["both_independent_gates_approved"])
                self.assertFalse(result["financial_admission"]["source_facts_promoted"])
                self.assertIsNone(result["decision"]["first_route_to_study"])
                self.assertEqual(result["refusal"]["expected_npv"],0)
                self.assertEqual(set(result["decision"]["conditional_scenario_priority"]),set(SCENARIOS))
                for route in ROUTES:
                    revenues=[]
                    for name in SCENARIOS:
                        calculated=result["calculations"][route]["cases"][name]
                        forecast=calculated["patient_forecast"]
                        self.assertGreater(len(forecast["annual_schedule"]),1)
                        self.assertTrue(all(row["gross_net_price_revenue"] is not None for row in forecast["annual_schedule"]))
                        self.assertIsNotNone(result["routes"][route]["scenarios"][name]["perspectives"]["izvarino"]["expected_npv"])
                        self.assertEqual(result["routes"][route]["scenarios"][name]["feasibility"]["status"],"needs_evidence")
                        revenues.append(forecast["annual_schedule"][0]["gross_net_price_revenue"])
                    self.assertEqual(len({round(value, 4) for value in revenues}),3)
                    self.assertIsNotNone(result["decision"]["break_even"][route]["break_even_net_price_per_unit"])
                self.assertIsNotNone(result["routes"]["localization"]["scenarios"]["base"]["perspectives"]["manufacturing_partner"]["expected_npv"])

                blocked=deepcopy(signed["routes"]["development"]["cases"]["base"])
                blocked["patient_forecast"]["inputs"]["existing_eligible"]["usable_in_financial_model"]=False
                with self.assertRaisesRegex(ValueError,"Conditional forecast input is missing or unusable"):
                    validate_conditional_ledger(blocked,"development","base")

                response=client.get("/api/v1/jobs/"+ident+"/result.xlsx")
                self.assertEqual(response.status_code,200,response.text if response.status_code!=200 else "")
                book=load_workbook(BytesIO(response.content),data_only=True)
                matrix=book["Матрица маршрутов"]
                for i,route in enumerate(ROUTES,start=2):
                    for j,name in enumerate(SCENARIOS):
                        for owner_index,owner in enumerate(("izvarino","manufacturing_partner")):
                            value=matrix.cell(i,3+j*2+owner_index).value
                            expected=result["routes"][route]["scenarios"][name]["perspectives"][owner]["expected_npv"]
                            if expected is None:
                                self.assertIsNone(value)
                            else:
                                self.assertAlmostEqual(value,expected,places=4)
                self.assertEqual(matrix["E6"].value,0)
                approved=[row for row in book["Подтверждения"].values if row[3]=="Подтверждено"]
                self.assertEqual(len(approved),24)
                self.assertTrue(all(isinstance(row[6],str) and len(row[6])==64 for row in approved))
                evidence_text=" ".join(str(cell) for row in book["Доказательства"].values for cell in row)
                self.assertIn("QA ONLY",evidence_text)
                self.assertTrue(any(row[0]=="Условный экономический приоритет" for row in book["Итог"].values))
                book.close()

                stale=deepcopy(signed)
                stale["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"]*=2
                self.assertEqual(calculate_envelope(client,stale)[1]["status"],"failed")
                stale=deepcopy(signed)
                stale.pop("refusal")
                self.assertEqual(calculate_envelope(client,stale)[1]["status"],"failed")


if __name__=="__main__":
    unittest.main()

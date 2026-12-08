"""Opt-in live-source finance QA in an isolated temporary profile.

Uses actual collected dossier evidence and the ordinary API, but records
explicit QA-only attestations, never real clinical or commercial approvals.
No data, QA signatures or workbooks are installed into user profiles.
"""
from argparse import ArgumentParser
from copy import deepcopy
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import json
import traceback
import math

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from pharmaradar.api import create_app
from pharmaradar.review_approval import CHECKS
from radar.commercial.auto_route_draft import ROUTES, SCENARIOS, POLICY
from radar.commercial.xlsx_export import ROUTE_NAMES, _cell, _label_token, _provenance_label

HEADERS = {"X-PharmaRadar": "1"}
CASES = (("осимертиниб", "NCT07363252"), ("ралинепаг", "NCT03626688"))
CASE_MAP = {"osimertinib": CASES[0], "ralinepag": CASES[1]}
QA = "QA ONLY — not a clinical or commercial expert approval"


def job(client, timeout, **operation):
    response = client.post("/api/v1/jobs", headers=HEADERS, json=operation)
    response.raise_for_status()
    ident = response.json()["id"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        state = client.get("/api/v1/jobs/" + ident).json()
        if state["status"] in ("done", "failed", "cancelled"):
            return ident, state
        sleep(.25)
    client.delete("/api/v1/jobs/" + ident, headers=HEADERS)
    return ident, {"status": "timeout"}


def require_job(client, phase, timeout, **operation):
    ident, state = job(client, timeout, **operation)
    if state["status"] != "done":
        raise RuntimeError(phase + ": " + str(state.get("error") or state["status"])[:2000])
    return ident, state["result"]


def post(client, path, body):
    response = client.post("/api/v1/" + path, headers=HEADERS, json=body)
    if not response.is_success:
        raise RuntimeError(path + ": " + response.text[:2000])
    return response.json()


def approve(client, packet, gate):
    record = dict(reviewer=QA, reviewed_at=date.today().isoformat(),
                  rationale=QA + "; test conditional plumbing only, no real decision.",
                  all_cases_confirmed=True)
    if gate == "identity":
        record.update(evidence_locator="QA ONLY: selected live dossier NCT",
                      **{key: True for key in CHECKS})
    else:
        record.update(assumptions_confirmed=True, conditional_coverage_confirmed=True,
                      no_project_confirmed=True)
    return post(client, "review-approval", {"packet": packet, "gate": gate, "record": record})


def close(a, b):
    assert isinstance(a, (int, float)) and isinstance(b, (int, float)) and math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-4), (a, b)


def _blank_as_empty(value):
    """openpyxl reads a saved empty string cell back as None."""
    return "" if value is None else value


def assert_parity(client, ident, result, source_facts=None):
    summary = {}
    scenario_signatures = {}
    for route in ROUTES:
        summary[route] = {}
        for scenario in SCENARIOS:
            case = result["calculations"][route]["cases"][scenario]
            forecast = case["patient_forecast"]
            model = case["cashflow_model"]
            probabilities = case["cashflow"]["event_probabilities"]
            rows = forecast["annual_schedule"]
            assert len(rows) > 1
            price = forecast["input_evidence"]["net_price_per_unit"]["value"]
            for row in rows:
                close(row["gross_net_price_revenue"], row["treatment_units"] * price)
            intake = case["candidate"]["research_context"]["auto_finance_intake"]
            if source_facts is not None and intake["source_inputs"] != source_facts:
                raise AssertionError("Scenario calculation changed original factual source inputs")
            range_record = intake["scenario_ranges"]["scenarios"][scenario]
            range_inputs = range_record["inputs"]
            if range_record.get("usable_in_financial_model") is not True:
                raise AssertionError("Selected scenario is not marked usable in the financial model")
            if intake["scenario_ranges"]["readiness"].get("can_calculate_npv") is not True:
                raise AssertionError("Conditional NPV proceeded while scenario readiness was blocked")
            for required_field in (
                "eligible_patients", "new_eligible_annual", "access_fraction", "share_fraction",
                "packs_per_treated_patient_year", "duration_months",
                "manufacturer_net_rub_per_pack", "monthly_discontinuation_fraction",
            ):
                ranged = range_inputs.get(required_field) or {}
                assert ranged.get("value") is not None, "Missing numeric scenario range: " + required_field
                assert ranged.get("status") == "scenario"
                assert ranged.get("usable_in_financial_model") is True
                assert ranged.get("provenance_tier") in {"direct", "analog", "benchmark", "stress"}
                assert ranged.get("confidence") and ranged.get("unit")
                assert ranged.get("method") and ranged.get("assumption")
                assert ranged.get("scenario_id") == scenario
            if route == ROUTES[0]:
                scenario_signatures[scenario] = tuple(
                    range_inputs[field]["value"] for field in (
                        "eligible_patients", "new_eligible_annual", "access_fraction",
                        "share_fraction", "duration_months", "manufacturer_net_rub_per_pack",
                    )
                )
            forecast_map = {
                "eligible_patients": "existing_eligible",
                "new_eligible_annual": "new_eligible_annual",
                "access_fraction": "access_fraction",
                "share_fraction": "share_fraction",
                "packs_per_treated_patient_year": "units_per_month",
                "duration_months": "duration_months",
                "monthly_discontinuation_fraction": "monthly_discontinuation_fraction",
                "manufacturer_net_rub_per_pack": "net_price_per_unit",
            }
            for range_field, forecast_field in forecast_map.items():
                ranged = range_inputs.get(range_field) or {}
                if ranged.get("value") is None:
                    continue
                actual = forecast["input_evidence"].get(forecast_field) or {}
                expected = ranged["value"] / 12 if range_field == "packs_per_treated_patient_year" else ranged["value"]
                close(actual.get("value"), expected)
                assert actual.get("provenance_tier") == ranged.get("provenance_tier")
                assert actual.get("status") == "scenario"
                assert actual.get("assumption") and actual.get("unit")
                assert actual.get("confidence") and actual.get("usable_in_financial_model") is True
            variable_field = {
                "development": "development.product_cogs",
                "localization": "localization.manufacturing_service",
                "rights_acquisition": "rights_acquisition.product_cogs",
            }.get(route, "variable_cost_per_unit")
            ranged_variable = range_inputs.get(variable_field) or range_inputs.get("variable_cost_per_unit") or {}
            if ranged_variable.get("value") is not None:
                actual_variable = forecast["input_evidence"]["variable_cost_per_unit"]
                close(actual_variable["value"], ranged_variable["value"])
                assert actual_variable.get("provenance_tier") == ranged_variable.get("provenance_tier")
            fixed_field = {
                "development": "development.commercialization",
                "rights_acquisition": "rights_acquisition.commercialization",
            }.get(route, "fixed_annual_cost")
            ranged_fixed = range_inputs.get(fixed_field) or {}
            if ranged_fixed.get("value") is not None:
                close(forecast["input_evidence"]["fixed_annual_cost"]["value"], ranged_fixed["value"])
            royalty_field = {
                "licensing": "licensing.royalty",
                "rights_acquisition": "rights_acquisition.royalty",
            }.get(route)
            if royalty_field:
                ranged_royalty = range_inputs.get(royalty_field) or {}
                if ranged_royalty.get("value") is not None:
                    close(forecast["input_evidence"]["royalty_fraction"]["value"], ranged_royalty["value"])
            upfront_ranges = {
                "regulatory": ("development.regulatory" if route == "development" else "regulatory"),
                "clinical_development": "development.clinical_development",
                "license_upfront": "licensing.license_upfront",
                "license_milestone": "licensing.license_milestone",
                "rights_acquisition": "rights_acquisition.rights_acquisition",
                "acquisition_milestone": "rights_acquisition.acquisition_milestone",
                "technology_transfer_fee": "localization.technology_transfer_fee",
                "capex": "localization.capex",
            }
            for flow in model["cash_flows"]:
                range_field = upfront_ranges.get(flow["category"])
                ranged = range_inputs.get(range_field) if range_field else None
                if ranged and ranged.get("value") is not None:
                    close(flow["amount"]["value"], ranged["value"])
                    assert flow["amount"].get("provenance_tier") == ranged.get("provenance_tier")
            for flow in model["cash_flows"]:
                if flow["year"] <= 0:
                    continue
                row = rows[flow["year"] - 1]
                category = flow["category"]
                if category in ("product_cogs", "manufacturing_service"):
                    expected = row["variable_manufacturing_cost"]
                    source = forecast["input_evidence"]["variable_cost_per_unit"]
                    close(flow["amount"]["value"], expected)
                    assert flow["amount"].get("provenance_tier") == source.get("provenance_tier")
                elif category == "commercialization":
                    close(flow["amount"]["value"], row["fixed_annual_cost"])
                    assert flow["amount"].get("provenance_tier") == forecast["input_evidence"]["fixed_annual_cost"].get("provenance_tier")
                elif category == "royalty":
                    close(flow["amount"]["value"], row["royalty"])
                    assert flow["amount"].get("provenance_tier") == forecast["input_evidence"]["royalty_fraction"].get("provenance_tier")
                elif category == "production_cogs" and route == "localization":
                    partner_cost = range_inputs["localization.production_cogs"]
                    close(flow["amount"]["value"], row["treatment_units"] * partner_cost["value"])
                    assert flow["amount"].get("provenance_tier") == partner_cost.get("provenance_tier")
            owners = result["routes"][route]["scenarios"][scenario]["perspectives"]
            for owner in ("izvarino", "manufacturing_partner"):
                if owner == "manufacturing_partner" and route != "localization":
                    assert owners[owner]["expected_npv"] is None
                    continue
                rate = model["discount_rate"][owner]["value"]
                pv = 0.0
                for flow in model["cash_flows"]:
                    if flow["owner"] != owner:
                        continue
                    condition = flow["conditional_on"]
                    probability = 1 if condition is None else probabilities[condition["event_id"]][condition["outcome"] + "_probability"]
                    sign = 1 if flow["direction"] == "inflow" else -1
                    pv += sign * flow["amount"]["value"] * probability / (1 + rate) ** flow["year"]
                close(pv, owners[owner]["expected_npv"])
            assert result["routes"][route]["scenarios"][scenario]["feasibility"]["status"] == "needs_evidence"
            summary[route][scenario] = dict(npv=owners["izvarino"]["expected_npv"],
                partner_npv=owners["manufacturing_partner"]["expected_npv"],
                first_year_revenue=rows[0]["gross_net_price_revenue"],
                first_year_patients=rows[0]["treatment_starts"],
                first_year_units=rows[0]["treatment_units"])
        threshold_record = result["decision"]["break_even"][route]
        threshold = threshold_record.get("break_even_net_price_per_unit")
        if threshold is None:
            raise AssertionError(
                "Break-even net-price threshold missing for " + route + ": "
                + json.dumps(threshold_record, ensure_ascii=False)
            )
        summary[route]["threshold"] = threshold
    assert len(set(scenario_signatures.values())) == 3, "Pessimistic/base/optimistic inputs collapsed to identical coordinates"
    assert result["decision"]["first_route_to_study"] is None
    assert result["refusal"]["expected_npv"] == 0
    response = client.get("/api/v1/jobs/" + ident + "/result.xlsx")
    response.raise_for_status()
    book = load_workbook(BytesIO(response.content), data_only=True)
    try:
        matrix = book["Матрица маршрутов"]
        for row, route in enumerate(ROUTES, 2):
            for col, scenario in enumerate(SCENARIOS, 0):
                close(matrix.cell(row, 3 + 2 * col).value, summary[route][scenario]["npv"])
                partner = matrix.cell(row, 4 + 2 * col).value
                if route == "localization":
                    close(partner, summary[route][scenario]["partner_npv"])
                else:
                    assert partner is None
        threshold_sheet = book["Приоритет и пороги"]
        decision = result.get("decision") or {}
        route_records = result.get("routes") or {}
        route_decisions = decision.get("route_blockers") or {}
        break_even = decision.get("break_even") or {}
        for route in ROUTES:
            threshold_rows = [row for row in threshold_sheet.iter_rows(min_row=2, values_only=True)
                              if row[0] == ROUTE_NAMES[route]]
            assert threshold_rows, "XLSX omitted route threshold: " + route
            close(threshold_rows[0][6], summary[route]["threshold"])
            threshold = break_even.get(route) or {}
            assert threshold_rows[0][1] == _cell(threshold.get("status"))
            assert threshold_rows[0][7] == _cell(threshold.get("price_unit"))
            assert threshold_rows[0][8] == _cell(threshold.get("basis"))
            assert threshold_rows[0][9] == _cell(threshold.get("limitation"))
            assert threshold_rows[0][10] == _cell(threshold.get("npv_basis"))
            route_record = route_records.get(route) or {}
            route_scenarios = route_record.get("scenarios") or {}
            feasibility = (route_scenarios.get("base") or {}).get("feasibility") or {}
            expected_blockers = (
                list(feasibility.get("missing_evidence") or [])
                + list(feasibility.get("blocking_evidence") or [])
            )
            assert expected_blockers, "QA fixture omitted route feasibility blockers: " + route
            blocker_cell = str(threshold_rows[0][16] or "")
            if feasibility.get("status"):
                status_label = _cell("Статус осуществимости маршрута: " + _label_token(str(feasibility["status"])))
                assert status_label in blocker_cell, "XLSX omitted route feasibility status: " + route
            for blocker in expected_blockers:
                assert _cell(blocker) in blocker_cell, (
                    "XLSX omitted route feasibility blocker: " + str((route, blocker, blocker_cell))
                )
            route_decision = route_decisions.get(route) or {}
            if route_decision.get("status"):
                decision_status = _cell(
                    "Статус полного допуска маршрута: " + _label_token(str(route_decision["status"]))
                )
                assert decision_status in blocker_cell, (
                    "XLSX omitted overall route admission status: " + route
                )
            route_action = route_decision.get("next_action")
            if route_action:
                assert route_action in str(threshold_rows[0][17]), (
                    "XLSX omitted route feasibility next action: " + str((route, route_action))
                )
        evidence_rows = list(book["Доказательства"].values)
        for route in ROUTES:
            for scenario in SCENARIOS:
                case = result["calculations"][route]["cases"][scenario]
                intake = case["candidate"]["research_context"]["auto_finance_intake"]
                for field, ranged in intake["scenario_ranges"]["scenarios"][scenario]["inputs"].items():
                    if ranged.get("value") is None:
                        continue
                    marker = _cell("scenario_ranges.scenarios." + scenario + ".inputs." + field)
                    rows = [row for row in evidence_rows[1:] if marker in str(row[0])]
                    assert rows, "XLSX omitted scenario-range input: " + marker
                    row = rows[0]
                    close(row[1], ranged["value"])
                    assert row[2] == _cell(ranged.get("unit"))
                    assert row[3] == _cell(ranged.get("status"))
                    assert row[9] == _cell(ranged.get("method"))
                    assert row[10] == _cell(ranged.get("assumption"))
                    assert row[13] == _cell(ranged.get("provenance_tier"))
                    assert row[14] == _cell(ranged.get("confidence"))
                    assert row[15] == _provenance_label(ranged.get("provenance_tier"))
                    assert row[16] == _label_token(ranged.get("confidence"))
        cashflow_rows = list(book["Денежные потоки"].values)
        cashflow_headers = cashflow_rows[0]
        assert cashflow_headers[20:22] == ("Происхождение", "Уверенность")
        assert cashflow_headers[22:24] == ("Происхождение · метка", "Уверенность · метка")
        for route in ROUTES:
            for scenario in SCENARIOS:
                case = result["calculations"][route]["cases"][scenario]
                for flow in case["cashflow_model"]["cash_flows"]:
                    rows = [row for row in cashflow_rows[1:]
                            if row[0] == _cell(route) and row[1] == _cell(scenario)
                            and row[2] == _cell(flow["id"])]
                    assert len(rows) == 1, "XLSX cashflow row mismatch: " + str((route, scenario, flow["id"]))
                    row = rows[0]
                    close(row[7], flow["amount"]["value"])
                    assert row[20] == _cell(flow["amount"].get("provenance_tier"))
                    assert row[21] == _cell(flow["amount"].get("confidence"))
                    expected_provenance = _provenance_label(flow["amount"].get("provenance_tier"))
                    assert _blank_as_empty(row[22]) == _blank_as_empty(expected_provenance), (
                        "XLSX cashflow provenance label mismatch: "
                        + str((route, scenario, flow["id"], flow["amount"].get("provenance_tier"), row[22], expected_provenance))
                    )
                    if flow["id"].startswith("patient_forecast_sales_"):
                        assert flow["amount"].get("provenance_tier") == "stress", (
                            "Generated patient sales flow lost stress provenance: "
                            + str((route, scenario, flow["id"], flow["amount"].get("provenance_tier")))
                        )
                        assert flow["amount"].get("confidence") == "very_low", (
                            "Generated patient sales flow lost very-low confidence: "
                            + str((route, scenario, flow["id"], flow["amount"].get("confidence")))
                        )
                        trace = flow["amount"].get("input_trace")
                        assert isinstance(trace, list) and trace, (
                            "Generated patient sales flow omitted input provenance trace: "
                            + str((route, scenario, flow["id"]))
                        )
                        assert all(
                            isinstance(item.get("unit"), str) and item["unit"].strip()
                            for item in trace
                        ), (
                            "Generated patient sales flow lost input units: "
                            + str((route, scenario, flow["id"], trace))
                        )
                    confidence = flow["amount"].get("confidence")
                    expected_confidence = _label_token(confidence) if confidence not in (None, "") else ""
                    assert _blank_as_empty(row[23]) == _blank_as_empty(expected_confidence), (
                        "XLSX cashflow confidence label mismatch: "
                        + str((route, scenario, flow["id"], confidence, row[23], expected_confidence))
                    )
        approvals = [row for row in book["Подтверждения"].values if row[3] == "Подтверждено"]
        assert len(approvals) == 24
        assert all(QA in row[4] for row in approvals)
        assert all(isinstance(row[6], str) and len(row[6]) == 64 for row in approvals)
        assert all(row[8] == "Тестовое подтверждение · QA ONLY · не экспертное" for row in approvals)
        assert any(row[0] == "Условный экономический приоритет" for row in book["Итог"].values)
    finally:
        book.close()
    return summary, response.content


def check_case(query, nct, output):
    with TemporaryDirectory(prefix="pharmaradar-live-finance-qa-") as profile:
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            _, dossier = require_job(client, "dossier", 360, kind="commercial", query=query, nct=nct, live=True)
            choices = [row for row in dossier.get("indication_dossiers", []) if row.get("anchor_nct") == nct and not row.get("error")]
            if len(choices) != 1:
                raise RuntimeError("Preselected NCT missing or ambiguous: " + str([(row.get("indication"), row.get("anchor_nct")) for row in dossier.get("indication_dossiers", [])]))
            indication = choices[0]["indication"]
            if output:
                output.mkdir(parents=True, exist_ok=True)
                row = choices[0]
                snapshot = {
                    "query": dossier.get("query"), "molecule": dossier.get("molecule"),
                    "search_terms": dossier.get("search_terms"),
                    "identity_resolution": dossier.get("identity_resolution"),
                    "indication_dossier": {key: row.get(key) for key in (
                        "indication", "anchor_nct", "discovery", "cohort_estimate", "population_context",
                        "source_market_evidence", "preliminary_potential", "therapeutic_alternatives",
                        "regimen_source_candidates", "market_research", "error"
                    )}
                }
                (output / (nct + "-DOSSIER-QA-ONLY.json")).write_text(
                    json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf8"
                )
            print(json.dumps({"query": query, "stage": "dossier", "nct": nct, "indication": indication,
                  "identity": (dossier.get("identity_resolution") or {}).get("status"),
                  "literature": (dossier.get("global_literature") or {}).get("status")}, ensure_ascii=False), flush=True)
            _, packet = require_job(client, "cached review", 90, kind="review", query="", nct=nct,
                                     indication=indication, payload=dossier)
            intake = packet["candidate"]["research_context"]["auto_finance_intake"]
            facts = deepcopy(intake["source_inputs"])
            availability = intake.get("source_availability") or {}
            expected_literature = dossier.get("global_literature") or {"status": "not_supplied"}
            expected_literature_detail = dossier.get("global_literature_detail") or {}
            if availability.get("global_literature") != expected_literature:
                raise AssertionError("Finance intake lost global literature status/error details")
            if availability.get("global_literature_detail") != expected_literature_detail:
                raise AssertionError("Finance intake lost global literature source outcome")
            if (availability.get("cohort") or {}).get("protocol_applicability") != intake["scope"].get("protocol_applicability"):
                raise AssertionError("Finance intake lost protocol applicability")
            ranges = deepcopy(intake.get("scenario_ranges") or {})
            if set((ranges.get("scenarios") or {})) != set(SCENARIOS):
                raise AssertionError("Scenario-range helper did not return all three numeric scenarios")
            readiness = ranges.get("readiness") or {}
            if readiness.get("can_calculate_npv") is not True:
                raise AssertionError("Live case is not conditionally calculable: " + json.dumps(
                    readiness.get("calculation_blockers"), ensure_ascii=False
                ))
            for scenario in SCENARIOS:
                scenario_record = ranges["scenarios"][scenario]
                if scenario_record.get("usable_in_financial_model") is not True:
                    raise AssertionError("Scenario is not usable: " + scenario)
                for field in readiness.get("required_fields") or ():
                    item = scenario_record["inputs"].get(field) or {}
                    if (item.get("value") is None or item.get("usable_in_financial_model") is not True
                            or item.get("scenario_id") != scenario or not item.get("unit")
                            or not item.get("method") or not item.get("assumption")
                            or not item.get("confidence") or not item.get("provenance_tier")):
                        raise AssertionError("Required scenario coordinate incomplete: " + scenario + "/" + field)
            input_ranges = ranges.get("input_ranges") or {}
            if not input_ranges:
                raise AssertionError("Scenario-range helper returned no input provenance")
            for field, item in input_ranges.items():
                if not isinstance(item, dict) or not item.get("unit") or not item.get("status"):
                    raise AssertionError("Scenario range is missing unit/status: " + str(field))
                if not item.get("confidence") or not item.get("provenance_tier"):
                    raise AssertionError("Scenario range is missing confidence/provenance: " + str(field))
            if output:
                (output / (nct + "-INTAKE-QA-ONLY.json")).write_text(
                    json.dumps(intake, ensure_ascii=False, indent=2), encoding="utf8"
                )

            blocked_packet = deepcopy(packet)
            blocked_intake = blocked_packet["candidate"]["research_context"]["auto_finance_intake"]
            blocked_ranges = blocked_intake["scenario_ranges"]
            for scenario in SCENARIOS:
                price = blocked_ranges["scenarios"][scenario]["inputs"]["manufacturer_net_rub_per_pack"]
                price.update(value=None, status="missing", usable_in_financial_model=False,
                             missing_reason="QA intentionally removed required net price.")
                blocked_ranges["scenarios"][scenario]["usable_in_financial_model"] = False
                blocked_ranges["scenarios"][scenario]["calculation_blockers"] = [{
                    "field": "manufacturer_net_rub_per_pack",
                    "reason": "Required net price deliberately removed by QA.",
                }]
            blocked_ranges["readiness"].update(
                status="partial", can_calculate_npv=False,
                calculation_blockers=[
                    {"scenario": scenario, "field": "manufacturer_net_rub_per_pack",
                     "reason": "Required net price deliberately removed by QA."}
                    for scenario in SCENARIOS
                ],
            )
            blocked = post(client, "finance-route-draft", blocked_packet)
            if blocked.get("status") != "blocked" or blocked.get("routes") != {}:
                raise AssertionError("Missing net price did not block route draft: " + json.dumps(blocked, ensure_ascii=False)[:1500])
            if not any(row.get("field") == "manufacturer_net_rub_per_pack" for row in blocked.get("blockers", [])):
                raise AssertionError("Blocked route draft omitted the missing net-price reason")
            blocked_id, blocked_state = job(
                client, 60, kind="finance", query="", operation="route-comparison", payload=blocked
            )
            if blocked_state.get("status") != "failed":
                raise AssertionError("Route-comparison API accepted incomplete scenario inputs")
            if client.get("/api/v1/jobs/" + blocked_id + "/result.xlsx").status_code == 200:
                raise AssertionError("Blocked route-comparison unexpectedly produced an XLSX")

            draft = post(client, "finance-route-draft", packet)
            if draft.get("status") != "ready" or draft.get("readiness", {}).get("can_calculate_npv") is not True:
                raise AssertionError("Complete live scenario draft is not ready: " + json.dumps(draft.get("blockers"), ensure_ascii=False)[:1500])
            assert draft["conditional_policy"] == POLICY
            for route in ROUTES:
                for name in SCENARIOS:
                    case = draft["routes"][route]["cases"][name]
                    assert case["candidate"]["research_context"]["auto_finance_intake"]["source_inputs"] == facts
                    assert case["candidate"]["identity_review"]["status"] == "pending"
                    assert case["candidate"]["review"]["status"] == "pending"
            def calculate(value):
                return job(client, 60, kind="finance", query="", operation="route-comparison", payload=value)
            assert calculate(draft)[1]["status"] == "failed"
            identity = approve(client, draft, "identity")
            assert calculate(identity)[1]["status"] == "failed"
            signed = approve(client, identity, "commercial")
            ident, state = calculate(signed)
            if state["status"] != "done":
                raise RuntimeError("finance: " + str(state.get("error") or state["status"])[:2000])
            if output:
                (output / (nct + "-FINANCE-RESULT-QA-ONLY.json")).write_text(
                    json.dumps(state["result"], ensure_ascii=False, indent=2), encoding="utf8"
                )
            summary, workbook = assert_parity(client, ident, state["result"], facts)
            edited = deepcopy(signed)
            edited["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"] += 1
            assert calculate(edited)[1]["status"] == "failed"
            result = dict(query=query, nct=nct, indication=indication, status="passed_conditional_scenario_QA",
                           notice=QA, source_facts={key: {field: value.get(field) for field in
                                ("value", "unit", "status", "source", "method", "assumption", "source_date", "missing_reason")}
                                for key, value in facts.items() if isinstance(value, dict)},
                           xlsx_labels={
                               "stress_provenance": "Стресс-допущение",
                               "very_low_confidence": "Очень низкая",
                               "synthetic_approval": "Тестовое подтверждение · QA ONLY · не экспертное",
                           },
                           scenario_ranges=ranges, scenarios=summary, xlsx_parity=True,
                           commercial_decision=deepcopy(state["result"]["decision"]),
                           route_feasibility={route: deepcopy(state["result"]["routes"][route]["scenarios"]["base"]["feasibility"])
                                              for route in ROUTES},
                           refusal=deepcopy(state["result"]["refusal"]),
                           approval_rows=24, stale_rejected=True)
            if output:
                output.mkdir(parents=True, exist_ok=True)
                (output / (nct + "-QA-ONLY.xlsx")).write_bytes(workbook)
                (output / (nct + "-QA-ONLY.json")).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
            return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional isolated QA-only report directory")
    parser.add_argument("--case", choices=tuple(CASE_MAP), help="Run one case independently for staged acceptance")
    args = parser.parse_args()
    selected_cases = (CASE_MAP[args.case],) if args.case else CASES
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
    failures = []
    for query, nct in selected_cases:
        try:
            report = check_case(query, nct, args.output)
        except Exception as exc:
            report = dict(query=query, nct=nct, status="failed", error=type(exc).__name__ + ": " + str(exc)[:2000],
                          traceback=traceback.format_exc()[-5000:])
            failures.append(report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    print(json.dumps({"summary": "live conditional finance QA", "passed": len(selected_cases)-len(failures),
                      "total": len(selected_cases), "failed": failures, "notice": QA}, ensure_ascii=False), flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

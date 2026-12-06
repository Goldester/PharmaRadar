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
import math

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from pharmaradar.api import create_app
from pharmaradar.review_approval import CHECKS
from radar.commercial.auto_route_draft import ROUTES, SCENARIOS, POLICY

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


def assert_parity(client, ident, result):
    summary = {}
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
        summary[route]["threshold"] = result["decision"]["break_even"][route]["break_even_net_price_per_unit"]
        assert summary[route]["threshold"] is not None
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
        approvals = [row for row in book["Подтверждения"].values if row[3] == "Подтверждено"]
        assert len(approvals) == 24
        assert all(QA in row[4] for row in approvals)
        assert all(isinstance(row[6], str) and len(row[6]) == 64 for row in approvals)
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
            ranges = deepcopy(intake.get("scenario_ranges") or {})
            if set((ranges.get("scenarios") or {})) != set(SCENARIOS):
                raise AssertionError("Scenario-range helper did not return all three numeric scenarios")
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
            draft = post(client, "finance-route-draft", packet)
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
            summary, workbook = assert_parity(client, ident, state["result"])
            edited = deepcopy(signed)
            edited["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"] += 1
            assert calculate(edited)[1]["status"] == "failed"
            result = dict(query=query, nct=nct, indication=indication, status="passed_conditional_QA",
                           notice=QA, source_facts={key: {field: value.get(field) for field in
                               ("value", "unit", "status", "source", "method", "assumption", "source_date", "reason")}
                               for key, value in facts.items() if isinstance(value, dict)},
                           scenario_ranges=ranges, scenarios=summary, xlsx_parity=True,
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
            report = dict(query=query, nct=nct, status="failed", error=type(exc).__name__ + ": " + str(exc)[:2000])
            failures.append(report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    print(json.dumps({"summary": "live conditional finance QA", "passed": len(selected_cases)-len(failures),
                      "total": len(selected_cases), "failed": failures, "notice": QA}, ensure_ascii=False), flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

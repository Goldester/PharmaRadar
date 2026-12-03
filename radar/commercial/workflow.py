"""Batch orchestration and conservative, evidence-gated commercial route cards."""
from datetime import date
import json
from pathlib import Path
import re

from .discovery import discover
from .market import calculate
from .prices import search_prices
from .sources import SourceClient, SourceError

SCENARIOS = ("low", "base", "high")


def commercial_actions(program, market):
    evidence = program.get("commercial_evidence", {})
    if not isinstance(evidence, dict):
        evidence = {}
    gates = {
        "development": ("clinical_benefit", "freedom_to_operate", "development_budget",
                        "development_capability"),
        "licensing": ("clinical_benefit", "territorial_rights", "license_terms"),
        "manufacturing": ("customer_interest", "manufacturing_rights",
                          "site_qualification", "transfer_requirements", "contract_terms"),
    }
    actions = []
    for action, requirements in gates.items():
        unknown, negative = [], []
        for key in requirements:
            item = evidence.get(key, {})
            if not isinstance(item, dict) or not item.get("source") or not item.get("date"):
                unknown.append(key)
            elif item.get("status") == "confirmed_negative":
                negative.append(key)
            elif item.get("status") != "confirmed_positive":
                unknown.append(key)
        actions.append({"action": action,
                        "status": "deprioritize" if negative else
                                  "ready_for_due_diligence" if not unknown else "needs_evidence",
                        "blocking_evidence": negative, "missing_evidence": unknown})

    if not market or market.get("revenue_annual") is None:
        economics = "insufficient_market_inputs"
        recommended = "collect_data"
    elif market.get("operating_balance_annual") is None:
        economics = "cost_or_margin_inputs_missing"
        recommended = "complete_cost_model"
    elif market["operating_balance_annual"] <= 0:
        economics = "non_positive_operating_balance"
        recommended = "reassess_economics"
    else:
        economics = "positive_scenario_only"
        recommended = "continue_due_diligence"
    return {
        "recommended_action": recommended,
        "economics_status": economics,
        "basis": "Scenario economics do not establish deal feasibility or investment return.",
        "main_risk": "Clinical value, rights, costs, price and addressable demand need independent evidence.",
        "review_condition": "Compare action-specific cash flows, rights, obligations and risk before a go/no-go decision.",
        "routes": actions,
        "decision_limit": "No automatic licensing, acquisition, manufacturing-transfer or launch approval.",
    }


def run_batch(manifest, cache, offline=False, page_size=20, max_queries=10):
    if not isinstance(manifest, dict):
        raise ValueError("Manifest must be a JSON object")
    ranking_source = manifest.get("ranking_source")
    ranking_date = manifest.get("ranking_date")
    if not isinstance(ranking_source, str) or not ranking_source.strip():
        raise ValueError("Record ranking source")
    try:
        date.fromisoformat(ranking_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("ranking_date must be YYYY-MM-DD") from exc
    if not 1 <= page_size <= 50 or not 1 <= max_queries <= 15:
        raise ValueError("page_size must be 1..50 and max_queries 1..15")
    programs = manifest.get("programs")
    if not isinstance(programs, list) or not 1 <= len(programs) <= 10:
        raise ValueError("Expected 1..10 selected programs")

    identifiers = [p.get("id") for p in programs if isinstance(p, dict)]
    valid_ids = [value for value in identifiers if isinstance(value, str) and value.strip()]
    if len(valid_ids) != len(set(valid_ids)):
        raise ValueError("Program IDs must be unique")
    client = SourceClient(Path(cache) / "literature", offline=offline)
    rows = []

    for index, program in enumerate(programs, start=1):
        if not isinstance(program, dict):
            rows.append({"id": f"record-{index}", "nct": None, "errors": [
                {"stage": "manifest", "error": "Program entry must be an object"}],
                "discovery": None, "price_evidence": [], "scenarios": {},
                "commercial": commercial_actions({}, None)})
            continue
        program_id = program.get("id")
        if not isinstance(program_id, str) or not program_id.strip():
            program_id = f"record-{index}"
        raw_nct = program.get("nct")
        nct = raw_nct.upper().strip() if isinstance(raw_nct, str) else ""
        row = {"id": program_id, "rank": program.get("rank"),
               "clinical_score": program.get("clinical_score"),
               "nct": nct or None, "label": program.get("label"),
               "indication": program.get("indication"), "discovery": None,
               "price_evidence": [], "scenarios": {}, "errors": []}

        if not re.fullmatch(r"NCT[0-9]{8}", nct):
            row["errors"].append({"stage": "manifest", "error": "Invalid or missing NCT"})
        else:
            try:
                row["discovery"] = discover(client, nct, page_size, max_queries)
            except (SourceError, ValueError, KeyError, TypeError) as exc:
                row["errors"].append({"stage": "discovery", "error": str(exc)})

        comparators = program.get("comparators", [])
        if not isinstance(comparators, list):
            row["errors"].append({"stage": "price", "error": "Comparators must be a list"})
            comparators = []
        for comparator in comparators:
            if not isinstance(comparator, dict) or not comparator.get("inn_ru") or not comparator.get("source"):
                row["errors"].append({"stage": "price", "error": "Unconfirmed comparator mapping"})
                continue
            try:
                result = search_prices(comparator["inn_ru"], Path(cache) / "prices", offline)
                row["price_evidence"].append({"comparator": comparator, "result": result})
            except (SourceError, ValueError, OSError) as exc:
                row["errors"].append({"stage": "price", "error": str(exc)})

        scenario_inputs = program.get("scenarios", {})
        if not isinstance(scenario_inputs, dict):
            row["errors"].append({"stage": "scenario", "error": "Scenarios must be an object"})
            scenario_inputs = {}
        demand_kind = program.get("demand_kind")
        for scenario in SCENARIOS:
            inputs = scenario_inputs.get(scenario)
            if inputs is None or not demand_kind:
                row["scenarios"][scenario] = None
                continue
            try:
                row["scenarios"][scenario] = calculate(demand_kind, inputs)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                row["scenarios"][scenario] = None
                row["errors"].append({"stage": scenario, "error": str(exc)})
        row["commercial"] = commercial_actions(program, row["scenarios"].get("base"))
        rows.append(row)

    return {"schema": "pharmaradar.commercial.batch.v1",
            "ranking_source": ranking_source, "ranking_type": manifest.get("ranking_type"),
            "ranking_date": ranking_date, "programs": rows,
            "warning": "Search candidates and registry ceilings do not populate net price or cohort inputs automatically."}


def load_manifest(path):
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Manifest root must be an object")
    return payload

"""Run independent, bounded live commercial source probes for selected INNs.

This workflow is separate from the ICD therapy-map gate: slow commercial
intake must be reported as timeout rather than masking successful map checks.
It is an evidence-path probe, not a claim that the INN is finance-ready.
"""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from pharmaradar.api import create_app

_HELPERS_SPEC = spec_from_file_location(
    "pharmaradar_accept_sources_live",
    Path(__file__).with_name("accept_sources_live.py"),
)
if _HELPERS_SPEC is None or _HELPERS_SPEC.loader is None:
    raise ImportError("Cannot load sibling accept_sources_live.py")
_HELPERS = module_from_spec(_HELPERS_SPEC)
_HELPERS_SPEC.loader.exec_module(_HELPERS)
commerce_summary = _HELPERS.commerce_summary
one_attempt = _HELPERS.one_attempt
report = _HELPERS.report
run = _HELPERS.run

MOLECULE_CASES = ("levodopa", "macitentan", "canakinumab", "ralinepag")
CASE_TIMEOUT_SECONDS = 180


def compact(row, keys):
    if not isinstance(row, dict):
        return row
    return {key: row[key] for key in keys if key in row}


def classify_probe(summary):
    substage_errors = []
    literature_status = summary.get("literature")
    if literature_status in {"partial", "error", "source_unavailable", "timeout"}:
        substage_errors.append(f"global_literature_{literature_status}")
    if any(row.get("error") for row in summary.get("indications", [])):
        substage_errors.append("indication_dossier_error")
    if "card_projection" in summary:
        card = summary.get("card_projection") or {}
        if (card.get("status") != "preliminary_not_approved" or not card.get("card_count")
                or card.get("open_status") != "opened"):
            substage_errors.append("commercial_card_unavailable")
        elif literature_status in {"partial", "error", "source_unavailable", "timeout"}:
            rows = card.get("literature_rows") or []
            if len(rows) < card.get("card_count", 0) or any(not row.get("reason") for row in rows):
                substage_errors.append("commercial_card_literature_reason_missing")
    job_status = summary.get("job")
    probe_status = (
        "timeout" if job_status == "timeout"
        else "partial" if job_status != "done" or summary.get("error") or substage_errors
        else "done"
    )
    return probe_status, substage_errors


def detail_summary(result, card_projection=None):
    summary = commerce_summary(result)
    if card_projection is None:
        summary["card_projection"] = {"status": "unavailable", "card_count": 0, "literature_rows": []}
    else:
        cards = card_projection.get("cards") or []
        literature_rows = []
        for card in cards:
            for row in card.get("rows") or []:
                if row.get("path") == "/global_literature":
                    literature_rows.append({
                        "index": card.get("index"), "status": row.get("status"),
                        "reason": row.get("reason"), "source": row.get("links"),
                    })
        summary["card_projection"] = {
            "status": card_projection.get("status"), "card_count": len(cards),
            "open_status": "opened", "literature_rows": literature_rows,
        }
    summary["identity_resolution_detail"] = result.get("identity_resolution")
    summary["global_literature_detail"] = result.get("global_literature")
    summary["literature_budget"] = result.get("literature_budget")
    for index, dossier in enumerate(result.get("indication_dossiers", [])):
        if index >= len(summary.get("indications", [])):
            break
        potential = dossier.get("preliminary_potential") or {}
        summary["indications"][index]["price_anchors_detail"] = [
            compact(anchor, (
                "role", "status", "price_type", "price", "value", "currency",
                "unit", "pack", "source_date", "date", "period", "territory",
                "geography", "source", "locator", "reason", "limitations",
                "comparison_basis", "parsed", "raw_value",
            ))
            for anchor in potential.get("price_anchors", [])[:20]
        ]
    summary["timeout_seconds"] = CASE_TIMEOUT_SECONDS
    return summary


def main():
    failed_cases = []
    partial_cases = []
    with TemporaryDirectory(prefix="pharmaradar-commercial-inn-") as profile:
        assert all(
            not (Path(profile) / (name + ".json")).exists()
            for name in ("therapy_map_index", "ru_access_index", "cohort_publications")
        )
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            with patch("pharmaradar.network.retry", one_attempt):
                for inn in MOLECULE_CASES:
                    result = run(
                        client, kind="commercial", query=inn, live=True,
                        timeout=CASE_TIMEOUT_SECONDS, return_job_id=True,
                    )
                    job_id = result.pop("_acceptance_job_id", None)
                    card_projection = None
                    if job_id:
                        card_response = client.get("/api/v1/jobs/" + job_id + "/card")
                        card_response.raise_for_status()
                        card_projection = card_response.json()
                    summary = detail_summary(result, card_projection)
                    probe_status, substage_errors = classify_probe(summary)
                    summary["substage_errors"] = substage_errors
                    summary["probe_status"] = probe_status
                    report(f"INN {inn} · independent commercial source probe", summary)
                    expected_partial = {
                        "global_literature_partial", "global_literature_error",
                        "global_literature_source_unavailable", "global_literature_timeout",
                    }
                    hard_errors = [error for error in substage_errors if error not in expected_partial]
                    outcome = {
                        "inn": inn, "probe_status": probe_status, "job": summary["job"],
                        "literature": summary.get("literature"),
                        "literature_reason": summary.get("literature_reason"),
                        "card_projection": summary.get("card_projection"),
                        "substage_errors": substage_errors,
                    }
                    if summary.get("job") != "done" or summary.get("error") or hard_errors:
                        failed_cases.append(dict(outcome, error=summary.get("error")))
                    elif probe_status != "done":
                        partial_cases.append(outcome)
    report("commercial INN probe summary", {
        "cases": list(MOLECULE_CASES),
        "timeout_seconds_per_case": CASE_TIMEOUT_SECONDS,
        "partial_cases": partial_cases,
        "failed_cases": failed_cases,
        "cards_opened": all(
            (case.get("card_projection") or {}).get("open_status") == "opened"
            and (case.get("card_projection") or {}).get("card_count", 0) > 0
            for case in partial_cases
        ),
        "finance_ready": False if failed_cases or partial_cases else "inspect_per_case_results",
        "note": "A completed source job does not imply a verified Russian eligible cohort, registration, access or net price.",
    })
    if failed_cases:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

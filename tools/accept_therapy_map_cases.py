"""Run a bounded live source matrix for ICD therapy maps and linked INNs.

The held-out cases are Parkinson disease (G20), Crohn disease (K50), CKD (N18) and epilepsy (G40); E11, C34 and I27.0 are controls. N18 additionally requests licensed full-text retrieval. The workflow can select only therapy-map checks; the default invocation also runs linked INN commercial probes.
"""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from pharmaradar.api import create_app
from pharmaradar import network

DEFAULT_NETWORK_RETRY = network.retry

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
therapy_summary = _HELPERS.therapy_summary

THERAPY_CASES = (
    # N18 runs first because its curated full-text receipt and partial-map behavior
    # are release gates; a later unrelated source failure must not hide that result.
    ("N18", "new_therapeutic_area"),
    ("G20", "new_therapeutic_area"),
    ("K50", "new_therapeutic_area"),
    ("G40", "new_therapeutic_area"),
    ("E11", "control"),
    ("C34", "control"),
    # I27.0 is primary pulmonary hypertension; it is not a synonym for all PAH.
    ("I27.0", "control"),
)
TEXT_CASES = (
    ("Parkinson's disease", "G20"),
    ("Crohn's disease", "K50"),
    ("Chronic kidney disease", "N18"),
    ("Epilepsy", "G40"),
)
AMBIGUOUS_QUERY = "malignant neoplasm"
FULL_TEXT_CASES = {"N18"}
MOLECULE_CASES = ("levodopa", "macitentan")


def compact(row, keys):
    if not isinstance(row, dict):
        return row
    return {key: row[key] for key in keys if key in row}


def source_rows(rows):
    keys = (
        "source", "status", "source_outcome", "reason", "error", "query_url", "url", "matched",
        "checked", "total", "coverage", "scope", "checked_at", "snapshot_date",
        "source_receipt", "sha256", "full_text_status", "full_text_source_outcome",
        "full_text_sha256", "full_text_license", "full_text_error", "pmcid", "pmid",
        "response_origin", "redirect_verified", "doi",
    )
    return [compact(row, keys) for row in rows if isinstance(row, dict)]


def therapy_detail(result):
    summary = therapy_summary(result)
    summary["country_details"] = []
    for page in result.get("countries", []):
        summary["country_details"].append(dict(
            country=page.get("country"),
            documents=[
                compact(row, (
                    "id", "title", "edition", "publication_date", "source_date", "checked_on",
                    "url", "status", "access", "document_type", "coverage", "scope", "pmid", "pmcid", "doi", "rights_url", "full_text_source",
                    "source_status", "rights_status", "license_url", "match_scope",
                    "full_text_status", "full_text_url", "full_text_sha256",
                    "full_text_license", "full_text_rights_status", "full_text_error",
                ))
                for row in page.get("documents", [])[:30]
            ],
            recommendations=[
                compact(row, (
                    "doc_id", "original", "inns", "regimen_mentions", "section", "statement",
                    "polarity", "strength", "line", "cohort", "review_status", "source_url",
                    "timing", "guideline_mention", "registration_evidence",
                    "market_availability", "market_signals",
                ))
                for row in page.get("recommendations", [])[:30]
            ],
            guideline_evidence=[
                compact(row, (
                    "doc_id", "original", "inns", "section", "statement", "polarity",
                    "strength", "line", "cohort", "review_status", "source_url", "timing",
                    "evidence_status", "consumer_drug_projection_allowed", "cohort", "limitations",
                    "line_status", "place_in_therapy", "locator", "source_status",
                    "complete_regimen_verified",
                ))
                for row in page.get("guideline_evidence", [])[:30]
            ],
            guideline_candidates=[
                compact(row, (
                    "doc_id", "original", "inns", "section", "statement", "polarity",
                    "review_status", "source_url", "timing", "consumer_drug_projection_allowed",
                    "cohort", "line", "line_status", "locator", "regimen_mentions",
                    "fragment_status", "source_status",
                ))
                for row in page.get("guideline_candidates", [])[:30]
            ],
            sources=source_rows(page.get("discovery", {}).get("sources", [])),
            source_receipts=source_rows(page.get("source_receipts", [])),
        ))
    context = result.get("population_context", {})
    literature = context.get("literature", {})
    summary["population_context_detail"] = dict(
        literature=dict(
            status=literature.get("status"),
            coverage_summary=literature.get("coverage_summary"),
            searches=[compact(row, (
                "kind", "status", "source", "query", "query_url", "checked_at",
                "total", "reason", "error", "coverage",
            )) for row in literature.get("searches", [])],
            documents=[compact(row, (
                "id", "title", "year", "publication_date", "source_date", "doi",
                "url", "source", "license", "full_text_status",
            )) for row in literature.get("documents", [])[:20]],
        ),
        reference_observations=[
            compact(row, (
                "id", "metric", "value", "low", "high", "unit", "territory",
                "period", "year", "status", "source", "locator", "population_basis",
                "match_scope", "reason", "usable_as_eligible_population",
            )) for row in context.get("reference_observations", [])
        ],
        official_statistics=[
            compact(row, (
                "id", "metric", "value", "low", "high", "unit", "territory",
                "geography", "period", "year", "source_date", "status", "source",
                "locator", "population_basis", "match_scope", "reason",
                "limitations", "usable_as_eligible_population", "usable_in_financial_model",
            )) for row in context.get("official_statistics", [])
        ],
    )
    summary["source_diagnostics"] = result.get("_acceptance_diagnostics")
    summary["literature_budget"] = result.get("literature_budget")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--therapy-only",
        action="store_true",
        help="Run ICD therapy-map cases without the linked INN commercial probes",
    )
    parser.add_argument(
        "--case",
        choices=[code for code, _ in THERAPY_CASES],
        help="Run exactly one ICD therapy-map case, without text, ambiguity or INN checks",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=150,
        help="Maximum seconds to wait for each live case (default: 150)",
    )
    args = parser.parse_args()
    therapy_cases = tuple(
        (code, role) for code, role in THERAPY_CASES
        if args.case is None or code == args.case
    )
    text_cases = TEXT_CASES if args.case is None else ()
    failed_cases = []
    with TemporaryDirectory(prefix="pharmaradar-therapy-matrix-") as profile:
        assert all(
            not (Path(profile) / (name + ".json")).exists()
            for name in ("therapy_map_index", "ru_access_index", "cohort_publications")
        )
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            with patch("pharmaradar.network.retry", one_attempt):
                for code, role in therapy_cases:
                    if code in FULL_TEXT_CASES:
                        with patch("pharmaradar.network.retry", DEFAULT_NETWORK_RETRY):
                            result = run(
                                client, kind="therapy", query=code, live=True,
                                icd_consent=True, full_text=True, timeout=args.timeout,
                            )
                    else:
                        result = run(
                            client, kind="therapy", query=code, live=True,
                            icd_consent=True, timeout=args.timeout,
                        )
                    summary = therapy_detail(result)
                    report(f"{code} · {role}", summary)
                    if summary["job"] != "done" or summary["error"]:
                        diagnostics = summary.get("source_diagnostics") or {}
                        history = diagnostics.get("progress_history") or []
                        failed_cases.append({
                            "scenario": code,
                            "reason": "job_failed_or_timeout",
                            "job": summary["job"],
                            "error": summary["error"],
                            "last_active_stage": diagnostics.get("progress") or history[-3:],
                            "job_state": diagnostics.get("status"),
                            "completed_preview_stages": diagnostics.get("partial_stages") or [],
                            "active_request_at_timeout": diagnostics.get("active_request"),
                            "n18_local_cq_at_timeout": diagnostics.get("n18_local_cq"),
                            "n18_full_text_at_timeout": diagnostics.get("n18_full_text"),
                            "source_receipts_at_timeout": diagnostics.get("source_receipts") or [],
                        })
                        continue
                    if summary["selected"] != code:
                        failed_cases.append({
                            "scenario": code,
                            "reason": "wrong_selected_code",
                            "selected": summary["selected"],
                            "expected": code,
                        })
                        continue
                    if code == "N18":
                        jp = next((p for p in summary["country_details"] if p["country"] == "JP"), {})
                        source_doc = next((
                            d for d in jp.get("documents", [])
                            if d.get("pmid") == "38713253" or d.get("pmcid") == "PMC11116248"
                        ), None)
                        target_receipts = [
                            receipt for receipt in summary.get("source_receipts", [])
                            if "PMC11116248/fullTextXML" in str(receipt.get("url") or "")
                        ]
                        if source_doc and source_doc.get("full_text_status") == "found":
                            if (
                                source_doc.get("full_text_license") != "https://creativecommons.org/licenses/by/4.0/"
                                or not source_doc.get("full_text_sha256")
                            ):
                                failed_cases.append({
                                    "scenario": "N18",
                                    "reason": "full_text_identity_license_or_hash_not_verified",
                                    "source_doc": source_doc,
                                })
                            else:
                                summary["n18_target_full_text"] = {
                                    "status": "downloaded", "license": source_doc.get("full_text_license"),
                                    "sha256": source_doc.get("full_text_sha256"),
                                }
                        else:
                            timeout_receipt = next((
                                receipt for receipt in target_receipts
                                if receipt.get("status") in {"error", "source_unavailable"}
                                and receipt.get("source_outcome") in {"timeout", "source_budget_exhausted", "source_unavailable", "invalid_response"}
                                and not receipt.get("sha256")
                            ), None)
                            if timeout_receipt:
                                summary["n18_target_full_text"] = {
                                    "status": "source_unavailable",
                                    "source_outcome": timeout_receipt.get("source_outcome"),
                                    "reason": timeout_receipt.get("error") or timeout_receipt.get("reason"),
                                }
                            else:
                                failed_cases.append({
                                    "scenario": "N18",
                                    "reason": "licensed_full_text_not_found_or_exact_timeout_missing",
                                    "pmid": "38713253",
                                    "pmcid": "PMC11116248",
                                    "source_doc": source_doc,
                                    "source_receipts": target_receipts,
                                })
                        n18_rows = [
                            r for r in jp.get("guideline_evidence", [])
                            if r.get("doc_id") == "JP:JSN:CKD:2023:2024-english-digest"
                        ]
                        additional_full_text = [
                            receipt for receipt in summary.get("source_receipts", [])
                            if "/fullTextXML" in str(receipt.get("url") or "")
                            and "PMC11116248/fullTextXML" not in str(receipt.get("url") or "")
                        ]
                        if not additional_full_text:
                            failed_cases.append({
                                "scenario": "N18",
                                "reason": "additional_full_text_receipt_missing",
                                "expected": "an additional fullTextXML receipt other than PMC11116248",
                            })
                        else:
                            for receipt in additional_full_text:
                                status = receipt.get("status")
                                outcome = receipt.get("source_outcome")
                                failed = not (
                                    status in {"error", "source_unavailable"}
                                    and outcome in {"timeout", "source_budget_exhausted", "source_unavailable", "invalid_response"}
                                    and not receipt.get("sha256")
                                ) and not (
                                    status in {"downloaded", "cache", "found"}
                                    and bool(receipt.get("sha256"))
                                )
                                if failed:
                                    failed_cases.append({
                                        "scenario": "N18",
                                        "reason": "additional_full_text_status_or_hash_invalid",
                                        "receipt": receipt,
                                    })
                        if len(n18_rows) != 2 or any(
                            r.get("review_status") != "source_checked_needs_clinical_review"
                            or r.get("line_status") != "not_stated_in_source"
                            for r in n18_rows
                        ):
                            failed_cases.append({
                                "scenario": "N18",
                                "reason": "cohort_or_unknown_line_semantics_not_preserved",
                                "rows": n18_rows,
                            })
                for query, expected in text_cases:
                    result = run(
                        client, kind="therapy", query=query, live=True,
                        icd_consent=True, timeout=args.timeout,
                    )
                    summary = therapy_detail(result)
                    report(f"{query} · text name", summary)
                    if summary["job"] != "done" or summary["error"] or summary["selected"] != expected:
                        failed_cases.append({
                            "scenario": f"{query} · text name",
                            "reason": "text_resolution_failed",
                            "job": summary["job"],
                            "error": summary["error"],
                            "selected": summary["selected"],
                            "expected": expected,
                            "source_diagnostics": summary.get("source_diagnostics"),
                        })
                if args.case is None:
                    result = run(
                        client, kind="therapy", query=AMBIGUOUS_QUERY, live=True,
                        icd_consent=True, timeout=args.timeout,
                    )
                    summary = therapy_detail(result)
                    report(f"{AMBIGUOUS_QUERY} · ambiguous text", summary)
                    ambiguous_ok = (
                        summary["job"] == "done"
                        and not summary["error"]
                        and summary.get("resolution") == "ambiguous"
                        and len(summary.get("candidates") or []) >= 2
                        and summary.get("selected") is None
                    )
                    if not ambiguous_ok:
                        failed_cases.append({
                            "scenario": f"{AMBIGUOUS_QUERY} · ambiguous text",
                            "reason": "ambiguous_query_did_not_preserve_candidates",
                            "job": summary["job"],
                            "error": summary["error"],
                            "resolution": summary.get("resolution"),
                            "selected": summary.get("selected"),
                            "candidate_count": len(summary.get("candidates") or []),
                        })
                    else:
                        # The UI's candidate buttons resubmit the same query with the
                        # selected disease ID. Verify that this follow-up resolves the
                        # ambiguity instead of merely hiding the candidate list.
                        selected_code = "C34"
                        candidate = next(
                            (row for row in (result.get("resolution", {}).get("candidates") or [])
                             if row.get("code") == selected_code),
                            None,
                        )
                        if not candidate or not candidate.get("id"):
                            failed_cases.append({
                                "scenario": f"{AMBIGUOUS_QUERY} · user selection {selected_code}",
                                "reason": "selectable_candidate_missing",
                                "candidate_code": selected_code,
                            })
                        else:
                            selected_id = candidate["id"]
                            selected_result = run(
                                client, kind="therapy", query=AMBIGUOUS_QUERY,
                                selection=selected_id, live=True,
                                icd_consent=True, timeout=args.timeout,
                            )
                            selected_summary = therapy_detail(selected_result)
                            report(f"{AMBIGUOUS_QUERY} · user selection {selected_code}", selected_summary)
                            if (selected_summary["job"] != "done" or selected_summary["error"]
                                    or selected_summary.get("resolution") != "resolved"
                                    or selected_summary.get("selected") != selected_code):
                                failed_cases.append({
                                    "scenario": f"{AMBIGUOUS_QUERY} · user selection {selected_code}",
                                    "reason": "explicit_candidate_selection_failed",
                                    "job": selected_summary["job"],
                                    "error": selected_summary["error"],
                                    "resolution": selected_summary.get("resolution"),
                                    "selected": selected_summary.get("selected"),
                                })
                report("therapy-map acceptance summary", {
                    "therapy_cases": [code for code, _ in therapy_cases],
                    "text_cases": [query for query, _ in text_cases],
                    "focused_case": args.case,
                    "ambiguous_query": AMBIGUOUS_QUERY if args.case is None else None,
                    "explicit_selection": "C34" if args.case is None else None,
                    "failed_cases": failed_cases,
                })
                if failed_cases:
                    raise SystemExit(1)

                if not args.therapy_only and args.case is None:
                    for inn in MOLECULE_CASES:
                        result = run(
                            client, kind="commercial", query=inn, live=True, timeout=args.timeout,
                        )
                        summary = commerce_summary(result)
                        summary["identity_resolution_detail"] = result.get("identity_resolution")
                        summary["global_literature_detail"] = result.get("global_literature")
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
                        report(f"INN {inn} · linked commercial dossier", summary)
                        if summary["job"] != "done" or summary["error"]:
                            raise RuntimeError(f"Commercial source run failed for {inn}: {summary}")


if __name__ == "__main__":
    main()

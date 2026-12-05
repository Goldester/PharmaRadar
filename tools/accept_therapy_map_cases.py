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
    ("E11", "control"),
    ("C34", "control"),
    # I27.0 is primary pulmonary hypertension; it is not a synonym for all PAH.
    ("I27.0", "control"),
    ("G20", "new_therapeutic_area"),
    ("K50", "new_therapeutic_area"),
    ("N18", "new_therapeutic_area"),
    ("G40", "new_therapeutic_area"),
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
        "source", "status", "reason", "error", "query_url", "url", "matched",
        "checked", "total", "coverage", "scope", "checked_at", "snapshot_date",
        "source_receipt", "sha256", "response_origin", "redirect_verified", "doi",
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
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--therapy-only",
        action="store_true",
        help="Run ICD therapy-map cases without the linked INN commercial probes",
    )
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pharmaradar-therapy-matrix-") as profile:
        assert all(
            not (Path(profile) / (name + ".json")).exists()
            for name in ("therapy_map_index", "ru_access_index", "cohort_publications")
        )
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            with patch("pharmaradar.network.retry", one_attempt):
                for code, role in THERAPY_CASES:
                    if code in FULL_TEXT_CASES:
                        with patch("pharmaradar.network.retry", DEFAULT_NETWORK_RETRY):
                            result = run(
                                client, kind="therapy", query=code, live=True,
                                icd_consent=True, full_text=True, timeout=150,
                            )
                    else:
                        result = run(
                            client, kind="therapy", query=code, live=True,
                            icd_consent=True, timeout=150,
                        )
                    summary = therapy_detail(result)
                    report(f"{code} · {role}", summary)
                    if summary["job"] != "done" or summary["error"]:
                        raise RuntimeError(f"Therapy-map source run failed for {code}: {summary}")
                    if summary["selected"] != code:
                        raise RuntimeError(
                            f"ICD resolver selected {summary['selected']!r}, expected {code!r}"
                        )
                    if code == "N18":
                        jp = next((p for p in summary["country_details"] if p["country"] == "JP"), {})
                        source_doc = next((
                            d for d in jp.get("documents", [])
                            if d.get("pmid") == "38713253"
                            and d.get("full_text_status") == "found"
                        ), None)
                        if not source_doc:
                            raise RuntimeError("N18 Japan full-text source PMID 38713253 / PMC11116248 was not discovered")
                        if (
                            source_doc.get("full_text_status") != "found"
                            or source_doc.get("full_text_license") != "https://creativecommons.org/licenses/by/4.0/"
                            or not source_doc.get("full_text_sha256")
                        ):
                            raise RuntimeError(f"N18 Japan full-text identity/license/hash not verified: {source_doc}")
                        n18_rows = [
                            r for r in jp.get("guideline_evidence", [])
                            if r.get("doc_id") == "JP:JSN:CKD:2023:2024-english-digest"
                        ]
                        if len(n18_rows) != 2 or any(
                            r.get("review_status") != "source_checked_needs_clinical_review"
                            or r.get("line_status") != "not_stated_in_source"
                            for r in n18_rows
                        ):
                            raise RuntimeError(f"N18 CKD recommendation cohorts/line status not preserved: {n18_rows}")
                for query, expected in TEXT_CASES:
                    result = run(
                        client, kind="therapy", query=query, live=True,
                        icd_consent=True, timeout=150,
                    )
                    summary = therapy_detail(result)
                    report(f"{query} · text name", summary)
                    if summary["job"] != "done" or summary["error"] or summary["selected"] != expected:
                        raise RuntimeError(
                            f"Text-name resolution for {query!r} selected {summary['selected']!r}; expected {expected}"
                        )
                result = run(
                    client, kind="therapy", query=AMBIGUOUS_QUERY, live=True,
                    icd_consent=True, timeout=150,
                )
                summary = therapy_detail(result)
                report(f"{AMBIGUOUS_QUERY} · ambiguous text", summary)
                if (summary["job"] != "done" or summary["error"]
                        or summary.get("resolution") != "ambiguous"
                        or len(summary.get("candidates") or []) < 2
                        or summary.get("selected") is not None):
                    raise RuntimeError(
                        f"Ambiguous query did not preserve candidate selection: {summary}"
                    )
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
                    raise RuntimeError(
                        f"Ambiguous query did not offer selectable candidate {selected_code}: {summary}"
                    )
                selected_id = candidate["id"]
                selected_result = run(
                    client, kind="therapy", query=AMBIGUOUS_QUERY,
                    selection=selected_id, live=True,
                    icd_consent=True, timeout=150,
                )
                selected_summary = therapy_detail(selected_result)
                report(f"{AMBIGUOUS_QUERY} · user selection {selected_code}", selected_summary)
                if (selected_summary["job"] != "done" or selected_summary["error"]
                        or selected_summary.get("resolution") != "resolved"
                        or selected_summary.get("selected") != selected_code):
                    raise RuntimeError(
                        f"Ambiguous query selection {selected_code} did not resolve: {selected_summary}"
                    )

                if not args.therapy_only:
                    for inn in MOLECULE_CASES:
                        result = run(
                            client, kind="commercial", query=inn, live=True, timeout=150,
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

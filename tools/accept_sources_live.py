"""Run bounded metadata-only acceptance against real providers in a new RC3 profile."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest.mock import patch

from fastapi.testclient import TestClient

from pharmaradar.api import create_app


def run(client, *, timeout=150, return_job_id=False, **operation):
    submit = client.post("/api/v1/jobs", json=operation, headers={"X-PharmaRadar": "1"})
    submit.raise_for_status()
    ident = submit.json()["id"]
    url = "/api/v1/jobs/" + ident
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        response = client.get(url)
        if response.status_code in {429, 500, 502, 503, 504}:
            sleep(0.5)
            continue
        response.raise_for_status()
        job = response.json()
        if not isinstance(job, dict) or "status" not in job:
            raise RuntimeError(
                "Job status response missing status: HTTP "
                + str(response.status_code) + " · " + str(job)[:600]
            )
        if job["status"] == "done":
            result = job["result"]
            if return_job_id and isinstance(result, dict):
                result = dict(result, _acceptance_job_id=ident)
            return result
        if job["status"] in ("failed", "cancelled"):
            partial = job.get("partial") or {}
            return {
                "job_status": job["status"],
                "error": job["error"],
                "_acceptance_diagnostics": {
                    "status": job.get("status"),
                    "progress": job.get("progress"),
                    "partial_stages": list(partial),
                    "active_request": partial.get("Активный запрос к источнику"),
                    "n18_local_cq": partial.get("N18 · локальные CQ"),
                    "n18_full_text": partial.get("N18 · curated full text"),
                    "source_receipts": [
                        {k: row[k] for k in ("url", "status", "source_outcome", "error", "sha256") if k in row}
                        for row in (partial.get("Источники") or [])[-12:]
                        if isinstance(row, dict)
                    ],
                },
            }
        sleep(0.5)
    # Capture the server snapshot before cancellation. In particular, keep the
    # last completed progress stage and country/source previews for a timed-out
    # live acceptance run; otherwise a timeout erases the only useful evidence.
    snapshot = client.get(url).json()
    if snapshot.get("status") == "done":
        result = snapshot["result"]
        if return_job_id and isinstance(result, dict):
            result = dict(result, _acceptance_job_id=ident)
        return result
    partial = snapshot.get("partial") or {}
    diagnostics = {
        "status": snapshot.get("status"),
        "progress": snapshot.get("progress"),
        "partial_stages": list(partial),
        "active_request": partial.get("Активный запрос к источнику"),
        "n18_local_cq": partial.get("N18 · локальные CQ"),
        "n18_full_text": partial.get("N18 · curated full text"),
        "source_receipts": [
            {k: row[k] for k in ("url", "status", "source_outcome", "error", "sha256") if k in row}
            for row in (partial.get("Источники") or [])[-12:]
            if isinstance(row, dict)
        ],
    }
    client.delete(url, headers={"X-PharmaRadar": "1"}).raise_for_status()
    return {
        "job_status": "timeout",
        "error": snapshot.get("error"),
        "_acceptance_diagnostics": diagnostics,
    }


def source_states(rows):
    keys = ("source", "status", "source_outcome", "url", "query_url", "final_url", "sha256",
            "full_text_status", "full_text_source_outcome", "full_text_sha256", "full_text_license",
            "full_text_error", "pmcid", "pmid", "retrieved_at", "checked_at", "matched", "checked",
            "total", "count", "version", "snapshot_date", "scope", "reason", "error")
    return [{k: row[k] for k in keys if k in row} for row in rows]


def guideline_details(page):
    evidence = page.get("guideline_evidence", [])
    candidates = page.get("guideline_candidates", [])
    related = page.get("related_document_evidence", [])
    return dict(
        **page.get("guideline_coverage", {}),
        class_rows=dict(evidence=sum(r.get("kind") == "class" for r in evidence),
                        candidates=sum(r.get("kind") == "class" for r in candidates),
                        document_only=sum(r.get("kind") == "class" for r in related)),
        scope_exclusions=Counter((r.get("directive_scope") or {}).get("reason") or r.get("document_scope") or "unspecified"
                                 for r in related),
        candidate_reasons=Counter(r.get("class_context_reason") or r.get("evidence_status") or "unspecified"
                                  for r in candidates),
        pdf_checks=[dict(id=doc.get("id"), edition=(doc.get("locator") or {}).get("code_version"),
                         url=doc.get("url"), status=check.get("status"),
                         sha256=(check.get("extraction") or {}).get("sha256"),
                         reason=check.get("reason"), class_blocks=(check.get("extraction") or {}).get("class_blocks"))
                    for doc in page.get("documents", []) if (check := doc.get("official_pdf_check"))],
    )


def compact(row, keys):
    if not isinstance(row, dict):
        return row
    return {key: row[key] for key in keys if key in row}


def cohort_summary(row):
    potential = row.get("preliminary_potential") or {}
    estimate = (potential.get("indication_funnel") or {}).get("cohort_estimate") or {}
    return dict(
        status=estimate.get("status"),
        scope=estimate.get("scope"),
        criteria=estimate.get("criteria"),
        criteria_source=estimate.get("criteria_source"),
        protocol_applicability=estimate.get("protocol_applicability"),
        protocol_unverified_candidate=estimate.get("protocol_unverified_candidate"),
        eligible_patients=estimate.get("eligible_patients"),
        demand_estimate=estimate.get("demand_estimate"),
        denominator_observations=[
            compact(x, ("id", "population_id", "metric", "value", "low", "high", "unit",
                        "territory", "period", "status", "source", "locator",
                        "population_basis", "missing_filters", "period_matches_target"))
            for x in estimate.get("denominator_observations", [])[:12]
        ],
        official_statistics=[
            compact(x, ("id", "metric", "value", "unit", "territory", "year", "period",
                        "status", "source", "locator", "match_scope", "reason",
                        "usable_as_eligible_population"))
            for x in estimate.get("official_statistics", [])[:12]
        ],
        first_missing=estimate.get("first_missing"),
        usable_in_financial_model=estimate.get("usable_in_financial_model"),
    )


def therapy_summary(result):
    resolution = result.get("resolution", {})
    context = result.get("population_context", {})
    literature = context.get("literature", {})
    return dict(
        job=result.get("job_status", "done"), error=result.get("error"), resolution=resolution.get("status"),
        selected=(resolution.get("selected") or {}).get("code"),
        candidates=[r["code"] for r in resolution.get("candidates", [])],
        classifiers=source_states(resolution.get("classification", {}).get("sources", {}).values()),
        source_receipts=source_states(result.get("sources", [])),
        literature_budget=result.get("literature_budget"),
        countries=[dict(country=p["country"], status=p["status"], documents=len(p["documents"]),
                        document_sources=[compact(d, ("id", "title", "url", "status", "edition",
                            "publication_date", "access", "full_text_status", "full_text_rights_status",
                            "source_url", "locator")) for d in p.get("documents", [])[:12]],
                        recommendations=len(p["recommendations"]),
                        label_evidence=len(p.get("therapy_evidence", [])),
                        guideline_evidence=len(p.get("guideline_evidence", [])),
                        guidelines=guideline_details(p), gap_reason=p.get("gap_reason"),
                        sources=source_states(p.get("discovery", {}).get("sources", [])))
                   for p in result.get("countries", [])],
        cohort_documents=len(literature.get("documents", [])),
        literature_documents=[compact(r, ("id", "title", "year", "doi", "url", "source", "license", "full_text_status", "source_date"))
                              for r in literature.get("documents", [])[:12]],
        literature_coverage=literature.get("coverage_summary"),
        cohorts={r["kind"]: r["status"] for r in literature.get("searches", [])},
        cohort_search_details=[compact(r, ("kind", "status", "reason", "error", "query", "source", "hit_count", "articles_scanned")) for r in literature.get("searches", [])],
        reference_ids=[r["id"] for r in context.get("reference_observations", [])],
        statistics=[compact(r, ("id", "metric", "value", "unit", "territory", "period", "year",
                                "status", "source", "locator", "match_scope", "reason",
                                "population_basis", "usable_as_eligible_population"))
                    for r in context.get("official_statistics", [])],
    )


def commerce_summary(result):
    bundle = result.get("ru_source_bundle") or {}
    registration = bundle.get("registration") or {}
    access = result.get("access") or {}
    registration_summary = dict(
        status=registration.get("status"), reason=registration.get("reason"),
        source=registration.get("source"), rows_scanned=registration.get("rows_scanned"),
        checked_status_counts=registration.get("checked_status_counts"),
        records=[compact(r, ("inn", "trade_name", "registration", "registration_status",
                             "review_status", "dosage_form", "strength", "source_date"))
                 for r in registration.get("records", [])[:12]],
        limits=registration.get("limits"),
    )
    access_summary = dict(
        status=access.get("status"), reason=access.get("reason"),
        source=access.get("source"),
        records=[compact(r, ("name", "program", "status", "observed_on", "eligibility",
                             "eligibility_coverage", "effective_from", "effective_until",
                             "review_status", "reason"))
                 for r in access.get("records", [])[:12]],
        funded_patients=access.get("funded_patients"), funded_share=access.get("funded_share"),
        limits=access.get("limits"),
    )
    indications = []
    for row in result.get("indication_dossiers", []):
        potential = row.get("preliminary_potential") or {}
        indications.append(dict(
            nct=row.get("anchor_nct"), indication=row.get("indication"),
            error=bool(row.get("error")), cohort=cohort_summary(row),
            price_anchors=[compact(x, ("role", "status", "price", "value", "currency", "unit",
                                       "pack", "source", "locator", "reason", "parsed", "raw_value"))
                           for x in potential.get("price_anchors", [])[:12]],
        ))
    return dict(
        job=result.get("job_status", "done"), error=result.get("error"),
        result=result.get("status"), identity=(result.get("identity_resolution") or {}).get("status"),
        registration=registration_summary, access=access_summary,
        access_counts=(access.get("source") or {}).get("counts"),
        literature=(result.get("global_literature") or {}).get("status"),
        literature_reason=(result.get("global_literature") or {}).get("error") or (result.get("global_literature") or {}).get("reason"),
        literature_source=compact((result.get("global_literature") or {}).get("source") or {}, ("url", "source", "retrieved_at", "sha256", "status", "reason")),
        literature_hit_count=(result.get("global_literature") or {}).get("hit_count"),
        literature_articles_scanned=(result.get("global_literature") or {}).get("articles_scanned"),
        literature_candidates=len((result.get("global_literature") or {}).get("evidence_candidates") or []),
        literature_publications=len((result.get("global_literature") or {}).get("publications") or []),
        indications=indications,
        net_price_status=result.get("net_price_status") or "not_verified_in_source_bundle",
        finance_ready=bundle.get("finance_ready", False),
    )


def validate_therapy_summary(label, summary):
    if summary.get("job") != "done" or summary.get("error"):
        raise RuntimeError(f"{label}: therapy job did not finish cleanly: {summary.get('error') or summary.get('job')}")
    if summary.get("resolution") != "resolved" or summary.get("selected") != "C34":
        raise RuntimeError(f"{label}: ICD resolution/selection is missing")
    countries = {row.get("country"): row for row in summary.get("countries", [])}
    expected = {"RU", "US", "JP", "CN"}
    if set(countries) != expected:
        raise RuntimeError(f"{label}: country coverage statuses missing: {sorted(countries)}")
    for country, row in countries.items():
        if not row.get("status"):
            raise RuntimeError(f"{label}: {country} has no therapy status")
        sources = row.get("sources") or []
        missing_status = [source for source in sources if not source.get("status")]
        if missing_status:
            detail = json.dumps(missing_status, ensure_ascii=False)[:2000]
            raise RuntimeError(f"{label}: {country} has a source row without status: {detail}")
        guidance = row.get("guidelines") or {}
        evidence = (row.get("documents") or sources or guidance.get("pdf_checks")
                   or row.get("guideline_evidence") or row.get("label_evidence"))
        if not evidence:
            raise RuntimeError(f"{label}: {country} has no source rows or checked-document evidence")
    expected_groups = {"epidemiology", "clinical_subgroups", "treatment_access"}
    cohorts = summary.get("cohorts") or {}
    if not expected_groups.issubset(cohorts) or any(not cohorts.get(group) for group in expected_groups):
        raise RuntimeError(f"{label}: cohort discovery did not report all evidence groups")
    if not summary.get("classifiers") or any(not item.get("status") for item in summary["classifiers"]):
        raise RuntimeError(f"{label}: ICD classifier sources have no status")


def validate_commercial_summary(label, summary):
    if summary.get("job") != "done" or summary.get("error"):
        raise RuntimeError(f"{label}: commercial job did not finish cleanly: {summary.get('error') or summary.get('job')}")
    if not summary.get("result") or not summary.get("identity"):
        raise RuntimeError(f"{label}: dossier or identity status is missing")
    if summary.get("result") == "preliminary_not_approved":
        for name in ("registration", "access"):
            section = summary.get(name) or {}
            status = section.get("status")
            if not status:
                raise RuntimeError(f"{label}: {name} has no status")
            if status in {"source_unavailable", "needs_manual_review"} and not section.get("reason"):
                raise RuntimeError(f"{label}: {name} is unavailable without a reason")
            if status == "found" and not section.get("records"):
                raise RuntimeError(f"{label}: {name} says found but has no source records")
        literature = summary.get("literature")
        if not literature:
            raise RuntimeError(f"{label}: global literature has no status")
        if literature == "error" and not summary.get("literature_reason"):
            raise RuntimeError(f"{label}: global literature error has no reason")
        if literature == "ok" and not (summary.get("literature_source") or summary.get("literature_hit_count") is not None):
            raise RuntimeError(f"{label}: global literature success has no source receipt or hit count")
    eligible_with_source = False
    priced_with_source = False
    for row in summary.get("indications", []):
        if row.get("error"):
            continue
        cohort = row.get("cohort") or {}
        status = cohort.get("status")
        if not status:
            raise RuntimeError(f"{label}: {row.get('indication')} has no cohort status")
        if status in {"missing_eligible_denominator", "needs_manual_review", "source_unavailable"} and not cohort.get("first_missing"):
            raise RuntimeError(f"{label}: {row.get('indication')} has no reason for its cohort gap")
        eligible = cohort.get("eligible_patients") or {}
        if eligible.get("value") is not None:
            if eligible.get("status") not in {"verified", "estimate"} or not eligible.get("source"):
                raise RuntimeError(f"{label}: eligible-patient count is not source-backed")
            eligible_with_source = True
        for anchor in row.get("price_anchors") or []:
            value = anchor.get("value", anchor.get("price"))
            if value is not None and anchor.get("status") in {"verified", "estimate", "found"}:
                if not anchor.get("source"):
                    raise RuntimeError(f"{label}: price anchor has no source")
                priced_with_source = True
    if summary.get("finance_ready") and not (eligible_with_source and priced_with_source):
        raise RuntimeError(f"{label}: finance-ready flag lacks source-backed cohort and price inputs")


def report(label, result):
    print(json.dumps({"scenario": label, **result}, ensure_ascii=False), flush=True)


def one_attempt(fetch, emit, label):
    emit(label)
    return fetch()


def held_out_case(label, fetch, validate, failures):
    """Run one independent live case; preserve its failure without aborting later cases."""
    try:
        summary = fetch()
        validate(label, summary)
    except Exception as exc:
        failure = {"scenario": label, "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
        failures.append(failure)
        print(json.dumps(failure, ensure_ascii=False), flush=True)
        return None
    report(label, summary)
    return summary


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--guidelines-only", action="store_true", help="Run N18/G40 once each, without network retries.")
    parser.add_argument("--held-out", action="store_true", help="After offline acceptance, check held-out ICD and Russian/English INNs once each in a fresh profile.")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="pharmaradar-sources-") as profile:
        assert all(not (Path(profile) / (name + ".json")).exists()
                   for name in ("therapy_map_index", "ru_access_index", "cohort_publications"))
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            if args.held_out:
                failures = []
                with patch("pharmaradar.network.retry", one_attempt):
                    held_out_case(
                        "C34 · held-out",
                        lambda: therapy_summary(run(
                            client, kind="therapy", query="C34", live=True, icd_consent=True, timeout=240)),
                        validate_therapy_summary,
                        failures,
                    )
                    held_out_case(
                        "osimertinib · held-out",
                        lambda: commerce_summary(run(
                            client, kind="commercial", query="osimertinib", live=True, timeout=240)),
                        validate_commercial_summary,
                        failures,
                    )
                    # Exercise ordinary Russian INN entry across unrelated therapy
                    # areas. These are source-path checks, not expected positive coverage:
                    # missing registry, cohort or price evidence must stay missing.
                    for query in ("канакинумаб", "мацитентан", "ралинепаг"):
                        held_out_case(
                            query + " · held-out",
                            # The independent commercial probe uses 180 s per INN;
                            # keep the held-out gate bounded but do not classify a
                            # slow source substage as a top-level job timeout at 90 s.
                            lambda query=query: commerce_summary(run(
                                client, kind="commercial", query=query, live=True, timeout=180)),
                            validate_commercial_summary,
                            failures,
                        )
                summary = {
                    "scenario": "held-out summary",
                    "status": "failed" if failures else "passed",
                    "failed_cases": failures,
                }
                print(json.dumps(summary, ensure_ascii=False), flush=True)
                if failures:
                    raise SystemExit(1)
                return
            if args.guidelines_only:
                with patch("pharmaradar.network.retry", one_attempt):
                    for code in ("N18", "G40"):
                        report(code, therapy_summary(run(client, kind="therapy", query=code, live=True, icd_consent=True)))
                return
            for query, code in (("N18", "N18"), ("Хроническая болезнь почек", "N18"),
                                ("G40", "G40"), ("Эпилепсия", "G40")):
                operation = dict(kind="therapy", query=query, live=True, icd_consent=True)
                summary = therapy_summary(run(client, **operation))
                report(query, summary)
                if summary["resolution"] == "ambiguous" and code in summary["candidates"]:
                    report(f"{query} · selection {code}", therapy_summary(run(client, selection=code, **operation)))
            access = run(client, kind="source", source="krug_dobra", operation="sync", consent=True)
            report("Круг добра", {k: access[k] for k in ("job_status", "error", "records", "receipt") if k in access})
            for query, english in (("мацитентан", "macitentan"), ("канакинумаб", "canakinumab"),
                                   ("ралинепаг", "ralinepag")):
                summary = commerce_summary(run(client, kind="commercial", query=query, live=True))
                report(query, summary)
                if not summary["indications"]:
                    report(english, commerce_summary(run(client, kind="commercial", query=english, live=True)))


if __name__ == "__main__":
    main()

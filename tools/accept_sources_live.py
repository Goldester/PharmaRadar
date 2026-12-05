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


def run(client, *, timeout=150, **operation):
    submit = client.post("/api/v1/jobs", json=operation, headers={"X-PharmaRadar": "1"})
    submit.raise_for_status()
    url = "/api/v1/jobs/" + submit.json()["id"]
    started = monotonic()
    deadline = started + timeout
    history, trace = [], {}
    diagnostic = operation.get("kind") in {"commercial", "therapy"}

    def observe(job):
        nonlocal trace
        if not diagnostic:
            return
        progress = job.get("progress")
        if not history or history[-1]["progress"] != progress:
            history.append(dict(progress=progress, status=job.get("status"),
                                elapsed_seconds=round(monotonic()-started, 2)))
            history[:] = history[-100:]
        trace = (job.get("partial") or {}).get("Сетевые запросы", trace)

    def attach(result, job):
        if not diagnostic:
            return result
        return dict(result, _acceptance_diagnostics=dict(
            elapsed_seconds=round(monotonic()-started, 2), status_at_return=job.get("status"),
            last_progress=job.get("progress"), progress_history=history,
            network_trace=trace))

    while monotonic() < deadline:
        job = client.get(url).json()
        observe(job)
        if job["status"] == "done":
            return attach(job["result"], job)
        if job["status"] in ("failed", "cancelled"):
            return attach({"job_status": job["status"], "error": job["error"]}, job)
        sleep(0.5)
    job = client.get(url).json()
    observe(job)
    if job["status"] == "done":
        return attach(job["result"], job)
    if job["status"] in ("failed", "cancelled"):
        return attach({"job_status": job["status"], "error": job["error"]}, job)
    result = attach({"job_status": "timeout"}, job)
    client.delete(url, headers={"X-PharmaRadar": "1"}).raise_for_status()
    return result


def source_states(rows):
    return [{k: row[k] for k in ("source", "status", "reason", "error", "checked", "total") if k in row}
            for row in rows]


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
        pdf_checks=[dict(edition=(doc.get("locator") or {}).get("code_version"), status=check.get("status"),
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
        countries=[dict(country=p["country"], status=p["status"], documents=len(p["documents"]),
                        recommendations=len(p["recommendations"]),
                        label_evidence=len(p.get("therapy_evidence", [])),
                        guideline_evidence=len(p.get("guideline_evidence", [])),
                        guidelines=guideline_details(p),
                        sources=source_states(p.get("discovery", {}).get("sources", [])))
                   for p in result.get("countries", [])],
        cohort_documents=len(literature.get("documents", [])),
        literature_documents=[compact(r, ("id", "title", "year", "doi", "url", "source", "license", "full_text_status", "source_date"))
                              for r in literature.get("documents", [])[:12]],
        literature_coverage=literature.get("coverage_summary"),
        cohorts={r["kind"]: r["status"] for r in literature.get("searches", [])},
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
        literature=result.get("global_literature", {}).get("status"),
        indications=indications,
        net_price_status=result.get("net_price_status") or "not_verified_in_source_bundle",
        finance_ready=bundle.get("finance_ready", False),
    )


def report(label, result):
    print(json.dumps({"scenario": label, **result}, ensure_ascii=False), flush=True)


def one_attempt(fetch, emit, label):
    emit(label)
    return fetch()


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
                with patch("pharmaradar.network.retry", one_attempt):
                    report("C34 · held-out (not demo)", therapy_summary(run(
                        client, kind="therapy", query="C34", live=True, icd_consent=True, timeout=240)))
                    report("осимертиниб · held-out (not demo)", commerce_summary(run(
                        client, kind="commercial", query="osimertinib", live=True, timeout=240)))
                    # Exercise ordinary Russian INN entry across unrelated therapy
                    # areas. These are source-path checks, not expected positive coverage:
                    # missing registry, cohort or price evidence must stay missing.
                    for query in ("канакинумаб", "мацитентан", "ралинепаг"):
                        summary = commerce_summary(run(
                            client, kind="commercial", query=query, live=True, timeout=90))
                        if summary["job"] != "done" or summary["error"]:
                            raise RuntimeError(f"Held-out commercial query failed: {query}")
                        report(query + " · held-out (not demo)", summary)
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

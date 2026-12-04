"""Run bounded metadata-only acceptance against real providers in a new RC3 profile."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from fastapi.testclient import TestClient

from pharmaradar.api import create_app


def run(client, **operation):
    submit = client.post("/api/v1/jobs", json=operation, headers={"X-PharmaRadar": "1"})
    submit.raise_for_status()
    url = "/api/v1/jobs/" + submit.json()["id"]
    deadline = monotonic() + 100
    while monotonic() < deadline:
        job = client.get(url).json()
        if job["status"] == "done":
            return job["result"]
        if job["status"] in ("failed", "cancelled"):
            return {"job_status": job["status"], "error": job["error"]}
        sleep(0.5)
    client.delete(url, headers={"X-PharmaRadar": "1"}).raise_for_status()
    return {"job_status": "timeout"}


def source_states(rows):
    return [{k: row[k] for k in ("source", "status", "reason", "error", "checked", "total") if k in row}
            for row in rows]


def therapy_summary(result):
    resolution = result.get("resolution", {})
    context = result.get("population_context", {})
    literature = context.get("literature", {})
    return dict(
        job=result.get("job_status", "done"), error=result.get("error"), resolution=resolution.get("status"),
        selected=(resolution.get("selected") or {}).get("code"),
        classifiers=source_states(resolution.get("classification", {}).get("sources", {}).values()),
        countries=[dict(country=p["country"], status=p["status"], documents=len(p["documents"]),
                        recommendations=len(p["recommendations"]),
                        sources=source_states(p.get("discovery", {}).get("sources", [])))
                   for p in result.get("countries", [])],
        cohort_documents=len(literature.get("documents", [])),
        cohorts={r["kind"]: r["status"] for r in literature.get("searches", [])},
        reference_ids=[r["id"] for r in context.get("reference_observations", [])],
        statistics=[(r["id"], r["match_scope"]) for r in context.get("official_statistics", [])],
    )


def commerce_summary(result):
    return dict(
        job=result.get("job_status", "done"), error=result.get("error"), result=result.get("status"),
        identity=(result.get("identity_resolution") or {}).get("status"),
        registration=result.get("ru_source_bundle", {}).get("registration", {}).get("status"),
        access=(result.get("access") or {}).get("status"),
        literature=result.get("global_literature", {}).get("status"),
        indications=[dict(nct=row.get("anchor_nct"), indication=row.get("indication"),
                          error=bool(row.get("error")),
                          cohort=(row.get("preliminary_potential") or {}).get("indication_funnel", {})
                          .get("cohort_estimate", {}).get("status"))
                     for row in result.get("indication_dossiers", [])],
    )


def report(label, result):
    print(json.dumps({"scenario": label, **result}, ensure_ascii=False), flush=True)


def main():
    with TemporaryDirectory(prefix="pharmaradar-sources-") as profile:
        assert all(not (Path(profile) / (name + ".json")).exists()
                   for name in ("therapy_map_index", "ru_access_index", "cohort_publications"))
        with TestClient(create_app(home=profile), base_url="http://localhost") as client:
            for query in ("N18", "Хроническая болезнь почек", "G40", "Эпилепсия"):
                report(query, therapy_summary(run(client, kind="therapy", query=query, live=True, icd_consent=True)))
            access = run(client, kind="source", source="krug_dobra", operation="sync", consent=True)
            report("Круг добра", {k: access[k] for k in ("job_status", "error", "records", "receipt") if k in access})
            for query in ("мацитентан", "канакинумаб", "ралинепаг"):
                report(query, commerce_summary(run(client, kind="commercial", query=query, live=True)))


if __name__ == "__main__":
    main()

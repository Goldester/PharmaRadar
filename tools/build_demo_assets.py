"""Build a reproducible, synthetic-only demo profile for the distributable workspace."""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
from urllib.parse import urlencode
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pharmaradar import catalog
from radar.commercial import cohort_evidence

DATE = "2026-12-05"
RETRIEVED_AT = DATE + "T00:00:00+00:00"
VERSION = "demo-snapshot-20261205"
MODEL_ID = "demo_snapshot_20261205"
NCT = "NCT99999999"
NOTICE = (
    "DEMO ONLY. Ranking, trial cache, therapy-map locators, cohort references and all "
    "financial inputs are synthetic. They are not clinical evidence, recommendations, "
    "market observations, forecasts or investment advice."
)


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def sha_bytes(value):
    return hashlib.sha256(value).hexdigest()


def write(path: Path, value: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(value)


def cache_entry(out: Path, url: str, payload: dict):
    raw = canonical(payload)
    key = sha_bytes(url.encode("utf-8"))
    folder = out / "cache" / "clinicaltrials" / key
    write(folder / "response.json", raw)
    write(
        folder / "meta.json",
        canonical(
            {
                "url": url,
                "retrieved_at": RETRIEVED_AT,
                "sha256": sha_bytes(raw),
                "provenance": "synthetic_demo_cache_not_a_source_snapshot",
                "demo_only": True,
            }
        ),
    )


def trial_payload():
    criteria = (
        "DEMO ONLY: adults aged 18 years and older with obesity; BMI of at least 30 kg/m2 "
        "or 27 with a weight-related comorbidity; inadequate response to prior diet and "
        "lifestyle therapy; no relevant contraindication to the illustrative regimen. "
        "These criteria are synthetic and are not clinical eligibility criteria."
    )
    return {
        "protocolSection": {
            "identificationModule": {
                "nctId": NCT,
                "briefTitle": "DEMO ONLY — Retatrutide in obesity",
                "officialTitle": "Synthetic demo protocol; not a clinical trial record",
            },
            "statusModule": {
                "overallStatus": "UNKNOWN",
                "studyFirstSubmitDate": "2026-12-01",
                "studyFirstPostDateStruct": {"date": "2026-12-02"},
                "lastUpdatePostDateStruct": {"date": DATE},
            },
            "sponsorCollaboratorsModule": {
                "leadSponsor": {"name": "PharmaRadar Synthetic Demo"}
            },
            "conditionsModule": {"conditions": ["Ожирение"], "keywords": ["Retatrutide", "DEMO ONLY"]},
            "designModule": {
                "studyType": "INTERVENTIONAL",
                "phases": ["PHASE2"],
                "enrollmentInfo": {"count": 120, "type": "ESTIMATED"},
                "primaryPurpose": "TREATMENT",
            },
            "armsInterventionsModule": {
                "armGroups": [
                    {
                        "label": "Synthetic retatrutide group",
                        "type": "EXPERIMENTAL",
                        "interventionNames": ["Retatrutide"],
                    }
                ],
                "interventions": [
                    {
                        "type": "DRUG",
                        "name": "Retatrutide",
                        "description": "Synthetic demo fixture; not a clinical intervention record.",
                    }
                ],
            },
            "eligibilityModule": {
                "sex": "ALL",
                "minimumAge": "18 Years",
                "maximumAge": "75 Years",
                "healthyVolunteers": False,
                "eligibilityCriteria": criteria,
            },
        },
        "demo_only": True,
        "demo_notice": NOTICE,
        "synthetic_registry_placeholder": NCT,
    }


def build_cache(out: Path):
    study = trial_payload()
    for term in ("Retatrutide", "retatrutide", "RETATRUTIDE", "LY3437943", "ретатрутид"):
        for page_size in (20, 50):
            url = "https://clinicaltrials.gov/api/v2/studies?" + urlencode(
                {
                    "query.intr": term,
                    "format": "json",
                    "pageSize": page_size,
                    "countTotal": "true",
                }
            )
            cache_entry(out, url, {"studies": [study], "totalCount": 1})
    cache_entry(out, "https://clinicaltrials.gov/api/v2/studies/" + NCT, study)


def cohort_fixture():
    source = {
        "url": "https://example.invalid/pharmaradar-demo",
        "locator": "Synthetic aggregate-only demo record; not an external evidence source",
        "source_date": "2026-01-01",
    }
    criteria = {
        "age": "Adults aged 18 years and older",
        "subtype": "Obesity",
        "severity": "BMI of at least 30 kg/m2 or 27 with a weight-related comorbidity",
        "treatment_line": "Inadequate response to prior diet and lifestyle therapy",
        "contraindications": "No relevant contraindication to the illustrative regimen",
    }

    def demo(**row):
        return {**row, "provenance": "synthetic_demo", "test_fixture": True}

    records = [
        demo(
            id="demo-retatrutide-obesity-definition",
            kind="target_definition",
            inn="retatrutide",
            indication="ожирение",
            territory="RU",
            period="2026",
            population_id="demo_retatrutide_obesity_eligible",
            metric="eligible_prevalent_patients",
            unit="patients",
            clinical_scope="drug_specific_market_eligibility",
            criteria=dict(criteria),
            status="estimate",
            source_date="2026-01-01",
            source=source,
            method="Synthetic demo-only target definition; not a real clinical or market estimate.",
        )
    ]
    denominator = demo(
        id="demo-obesity-denominator",
        inn="retatrutide",
        indication="ожирение",
        territory="RU",
        period="2026",
        population_id="demo_obesity_all",
        metric="population_count",
        unit="patients",
        value=100000,
        status="estimate",
        source_date="2026-01-01",
        source=source,
        method="Synthetic demo-only denominator.",
    )
    filters = [
        demo(
            id="demo-obesity-adult-filter",
            inn="retatrutide",
            indication="ожирение",
            territory="RU",
            period="2026",
            denominator_population_id="demo_obesity_all",
            numerator_population_id="demo_obesity_adult",
            metric="clinical_eligibility_filter",
            unit="fraction",
            value=0.8,
            low=0.8,
            high=0.8,
            status="estimate",
            source_date="2026-01-01",
            source=source,
            method="Synthetic demo-only adult-population filter.",
        ),
        demo(
            id="demo-obesity-severity-filter",
            inn="retatrutide",
            indication="ожирение",
            territory="RU",
            period="2026",
            denominator_population_id="demo_obesity_adult",
            numerator_population_id="demo_obesity_bmi_eligible",
            metric="clinical_eligibility_filter",
            unit="fraction",
            value=0.4,
            low=0.4,
            high=0.4,
            status="estimate",
            source_date="2026-01-01",
            source=source,
            method="Synthetic demo-only BMI eligibility filter.",
        ),
        demo(
            id="demo-obesity-treatment-line-filter",
            inn="retatrutide",
            indication="ожирение",
            territory="RU",
            period="2026",
            denominator_population_id="demo_obesity_bmi_eligible",
            numerator_population_id="demo_retatrutide_obesity_eligible",
            metric="clinical_eligibility_filter",
            unit="fraction",
            value=0.25,
            low=0.25,
            high=0.25,
            criteria=dict(criteria),
            status="estimate",
            source_date="2026-01-01",
            source=source,
            method="Synthetic demo-only product-specific treatment-line filter.",
        ),
    ]
    records.append(
        demo(
            id="demo-retatrutide-obesity-chain",
            kind="chain",
            inn="retatrutide",
            indication="ожирение",
            territory="RU",
            period="2026",
            status="estimate",
            source_date="2026-01-01",
            source=source,
            method="Synthetic demo chain: 100,000 × 0.8 × 0.4 × 0.25 = 8,000 eligible patients.",
            denominator=denominator,
            filters=filters,
        )
    )

    def commercial(record_id, field, value, unit, extra, method):
        records.append(
            demo(
                id=record_id,
                kind="commercial_input",
                inn="retatrutide",
                indication="ожирение",
                territory="RU",
                period="2026",
                population_id="demo_retatrutide_obesity_eligible",
                criteria=dict(criteria),
                basis="52_week_equivalents",
                field=field,
                value=value,
                unit=unit,
                status="estimate",
                source_date="2026-01-01",
                source=source,
                method=method,
                **extra,
            )
        )

    commercial(
        "demo-retatrutide-access",
        "access_fraction",
        0.5,
        "fraction_of_eligible",
        {
            "denominator_population_id": "demo_retatrutide_obesity_eligible",
            "numerator_population_id": "demo_retatrutide_obesity_accessible",
        },
        "Synthetic demo-only eligible-to-accessible transition.",
    )
    commercial(
        "demo-retatrutide-share",
        "share_fraction",
        0.2,
        "fraction_of_accessible",
        {
            "denominator_population_id": "demo_retatrutide_obesity_accessible",
            "numerator_population_id": "demo_retatrutide_obesity_treated",
        },
        "Synthetic demo-only accessible-to-treated transition.",
    )
    commercial(
        "demo-retatrutide-packs",
        "packs_per_exposure",
        13,
        "pack_equivalents_per_exposure",
        {
            "presentation_id": "demo-retatrutide-52-week-presentation",
            "regimen_id": "demo-retatrutide-obesity-52-week-regimen",
        },
        "Synthetic demo-only 52-week pack coefficient.",
    )
    commercial(
        "demo-retatrutide-net-price",
        "net_rub_per_pack",
        10000,
        "RUB_per_pack_manufacturer_net",
        {
            "presentation_id": "demo-retatrutide-52-week-presentation",
            "regimen_id": "demo-retatrutide-obesity-52-week-regimen",
            "price_basis": "manufacturer_net",
        },
        "Synthetic demo-only manufacturer net price; not a real commercial observation.",
    )
    return {
        "schema": cohort_evidence.SCHEMA,
        "demo_only": True,
        "description": "Synthetic aggregate-only fixture for Retatrutide/obesity; no patient data, real epidemiology, real price or licensed source text.",
        "records": records,
    }


def therapy_fixture():
    rows = [
        ["demo-us-l20", "L20", "Atopic dermatitis — DEMO ONLY",
         "https://example.invalid/pharmaradar-demo/us/L20", "2026-12-05 synthetic fixture",
         "Source locator only",
         "DEMO ONLY: no clinical recommendation or source text is distributed; this row demonstrates the US therapy-map import contract.",
         ""],
        ["demo-us-e11", "E11", "Type 2 diabetes — DEMO ONLY",
         "https://example.invalid/pharmaradar-demo/us/E11", "2026-12-05 synthetic fixture",
         "Source locator only",
         "DEMO ONLY: no clinical recommendation or source text is distributed; this row demonstrates a second US nosology code.",
         ""],
    ]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["id", "icd10", "title", "url", "edition", "section", "statement", "polarity"])
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def build_ranking_package(out: Path):
    ranking_rows = [
        (1, "DEMO-RETATRUTIDE", "Retatrutide", 0.87, 2.0, ["Ожирение"],
         {"retatrutide": "molecule_name", "ретатрутид": "russian_name", "LY3437943": "development_code"}),
        (2, "DEMO-DUPILUMAB", "Dupilumab", 0.72, 3.0, ["Atopic dermatitis"],
         {"dupilumab": "molecule_name", "дупилумаб": "russian_name"}),
        (3, "DEMO-SEMAGLUTIDE", "Semaglutide", 0.61, 4.0, ["Type 2 diabetes"],
         {"semaglutide": "molecule_name", "семаглутид": "russian_name"}),
    ]
    rows = [
        "model_id,target,horizon_months,score_date,issued_on,score_kind,molecule_id,rank,display,score"
    ]
    for rank, mid, display, score, _phase, _conditions, _aliases in ranking_rows:
        rows.append(
            ",".join(
                [
                    MODEL_ID,
                    "demo",
                    "12",
                    DATE,
                    DATE,
                    "synthetic_demo_ranking",
                    mid,
                    str(rank),
                    '"' + display.replace('"', '""') + '"',
                    str(score),
                ]
            )
        )
    ranking_csv = ("\n".join(rows) + "\n").encode("utf-8")
    write(out / "ranking-snapshot.csv", ranking_csv)
    ranking_sha = sha_bytes(ranking_csv)

    db_path = out / "catalog.sqlite"
    db = catalog.create(db_path)
    model = {
        "model_id": MODEL_ID,
        "target": "demo",
        "horizon_months": 12,
        "score_date": DATE,
        "issued_on": DATE,
        "score_kind": "synthetic_demo_ranking",
        "title": "Синтетический демонстрационный рейтинг",
        "score_interpretation": NOTICE,
        "target_definition": "Fixed synthetic ranking fixture; not a model output, forecast or probability.",
        "normalizer": "V2",
        "normalizer_version": 2,
        "risk_set": "synthetic_demo_molecules",
        "experimental": True,
        "risk": False,
        "model_issued_on": DATE,
        "training_date": DATE,
        "series_kind": "synthetic_demo_fixture",
        "ranking_rows": len(ranking_rows),
        "ranking_sha256": ranking_sha,
        "demo_only": True,
    }
    db.execute("INSERT INTO model VALUES(?,?)", (MODEL_ID, catalog.dump(model)))

    trial = trial_payload()
    protocol = trial["protocolSection"]
    catalog.insert_study(
        db,
        {
            **trial,
            "nct_id": NCT,
            "title": protocol["identificationModule"]["briefTitle"],
            "sponsor": "PharmaRadar Synthetic Demo",
            "conditions": ["Ожирение"],
            "interventions": ["Retatrutide"],
            "posted": DATE,
            "phase": "PHASE2",
        },
    )
    for rank, mid, display, score, phase, conditions, aliases in ranking_rows:
        identity = {
            "aliases": aliases,
            "external_ids": {},
            "source": {
                "provider": "PharmaRadar synthetic demo",
                "url": "https://example.invalid/pharmaradar/demo",
                "retrieved_at": RETRIEVED_AT,
                "sha256": ranking_sha,
                "provenance": "synthetic_fixture_not_external_evidence",
                "demo_only": True,
            },
        }
        catalog.insert_molecule(
            db, mid, display, phase, 1 if mid == "DEMO-RETATRUTIDE" else 0,
            ["PharmaRadar Synthetic Demo"], conditions, identity,
        )
        db.execute("INSERT INTO score VALUES(?,?,?,?,?)", (MODEL_ID, rank, mid, display, score))
    db.execute(
        "INSERT INTO link VALUES(?,?,?)",
        (
            "DEMO-RETATRUTIDE",
            NCT,
            catalog.dump(
                {
                    "kind": "synthetic_demo_link",
                    "demo_only": True,
                    "notice": "Not a real registry link or clinical evidence.",
                    "role": "investigational",
                    "raw_names": ["Retatrutide"],
                    "method": "synthetic_demo_exact_intervention_fixture",
                    "title_codes": [],
                }
            ),
        ),
    )
    db.commit()
    db.close()

    package_dir = out / "packages"
    package_dir.mkdir(parents=True, exist_ok=True)
    archive = package_dir / (VERSION + ".zip")
    info = ZipInfo("catalog.sqlite", date_time=(2026, 12, 5, 0, 0, 0))
    info.compress_type = ZIP_DEFLATED
    info.external_attr = 0o600 << 16
    with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=9) as bundle:
        bundle.writestr(info, db_path.read_bytes())
    db_raw = db_path.read_bytes()
    db_path.unlink()
    package = {
        "version": VERSION,
        "schema": catalog.SCHEMA,
        "dependencies": [],
        "models": [MODEL_ID],
        "files": {"catalog.sqlite": {"sha256": sha_bytes(db_raw), "bytes": len(db_raw)}},
        "installed_bytes": len(db_raw),
        "sha256": sha_bytes(archive.read_bytes()),
        "bytes": archive.stat().st_size,
        "distribution": "synthetic_demo",
        "demo_only": True,
        "title": "Synthetic PharmaRadar ranking · 2026-12-05",
        "date": DATE,
        "notice": NOTICE,
    }
    write(out / "packages.json", canonical([package]))
    return package, ranking_sha


def build(root=ROOT, out=None):
    out = Path(out or (Path.cwd() / "pharmaradar-demo-assets")).resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    package, ranking_sha = build_ranking_package(out)
    build_cache(out)
    write(out / "cohort_evidence.json", canonical(cohort_fixture()))
    write(out / "us_guidelines_l20.csv", therapy_fixture())

    files = {}
    for path in sorted(out.rglob("*")):
        if path.is_file() and path.name not in {"manifest.json", "packages.json", "catalog.sqlite"}:
            raw = path.read_bytes()
            files[path.relative_to(out).as_posix()] = {
                "sha256": sha_bytes(raw),
                "bytes": len(raw),
            }
    manifest = {
        "schema": "pharmaradar.demo-distribution.v1",
        "snapshot_date": DATE,
        "demo_only": True,
        "notice": NOTICE,
        "source_policy": (
            "All ranking, registry-cache, therapy-map and cohort values are synthetic fixtures. "
            "No ClinicalTrials.gov record, guideline text, patient data or proprietary source dataset is redistributed."
        ),
        "package": {
            "version": package["version"],
            "sha256": package["sha256"],
            "bytes": package["bytes"],
            "model_id": MODEL_ID,
            "ranking_sha256": ranking_sha,
        },
        "synthetic_registry_placeholder": NCT,
        "files": files,
    }
    write(out / "manifest.json", canonical(manifest))
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    build(ROOT, parser.parse_args().out)

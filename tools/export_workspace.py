"""Stage a data-free source candidate in a NEW directory. Does not publish anything."""

from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from pharmaradar import modelpack

MODULES = {
    "pharmaradar": "__main__ api catalog analysis asia_sources card_projection commercial_batch commerce connections demo_profile grls_archive market guidelines network ru_sources therapy library_files credentials ct_delta engine ingest ingest_files inspector jobs labels lineage packages pipeline projection refresh review_approval scoring september setup supplement training transfer",
    "radar": "asia_catalog_probe authorized_asia guideline_discovery icd_reference jp_guideline_facts cn_guideline_facts ru_guideline_facts us_guideline_facts oa_guideline_rights ru_access ru_class_directives ru_directive_names ru_directive_scope ru_guideline_discovery ru_guideline_extract ru_pdf_identity ru_registration ru_source_contract source_profile therapy_discovery therapy_map va_guidelines",
    "radar/editions": "locking registry_cards release_history",
    "radar/registries": "pmda_library regulatory_refresh regulatory_refresh_fetch",
    "radar/evidence": "indication_context source_library stop_reasons",
    "radar/catalog": "build_molecule_crosswalk ingredient_names intervention_kind molecule_catalog molecule_normalization registry_alias_mapper registry_synonyms unii_aact unii_cards unii_dictionary update_registry_synonyms",
    "radar/commercial": """__main__ auto_finance auto_route_draft cashflow_engine catboost catboost_dossier chronic_sku cohort_coverage cohort_discovery cohort_estimate cohort_evidence
         cohort_reference cohort_reference_seed official_statistics official_statistics_seed scenario_ranges
         competitors demo_finance direct_review discovery dossier evidence_triage exposure_mix extended_regimen funnel_applicability identity_resolution indication_funnel label_dossiers
         manifest market market_reference molecule_dossier multi_pack numeric_evidence patient_cashflow_adapter patient_forecast preliminary_potential
         presentation prices ranking_views registry_identity_hint regimen_candidates regimen_exposure report review ru_regimen_candidates source_catalog sku_finance source_market_evidence sources therapeutic_alternatives valuation workflow xlsx_export""",
    "phase_rank": "extract features historical_mira identity panel train verify",
    "phase_rank/multitarget": "calendar_time condition_vocabulary registry_targets target_definitions targets train train_population train_report train_selection",
}
FIXED = """README.md Windows.cmd start.sh tools/start.py .gitattributes .gitignore .env.example pyproject.toml setup.py DATA_LICENSES.md THIRD_PARTY_NOTICES Dockerfile .dockerignore
    .github/workflows/workspace.yml tools/python_notices.py tools/package_workspace.py tools/export_workspace.py tools/client_bundle.py
    tools/accept_sources_live.py tools/accept_therapy_map_cases.py tools/accept_commercial_inn_cases.py tools/build_demo_assets.py tools/import_demo_evidence.py
    tools/check_distribution.py tools/test_installed.py
    docs/packaging.md docs/finance-demo.md docs/engine-setup.md docs/workspace.md docs/sources.md
    docs/ru-directive-names.md docs/ru-directive-scope.md docs/ru-class-directives.md docs/guideline-source-followup.md docs/authorized-asia-guidelines.md docs/cohort-discovery.md docs/cohort-reference.md docs/official-statistics.md docs/therapy-map-validation.md docs/finance-scenario-ranges.md
    pharmaradar/sources.json pharmaradar/packages.json phase_rank/archives.json phase_rank/FEATURES.md
    radar/commercial/templates/cashflow_model.template.json radar/commercial/templates/patient_forecast.template.json
    radar/commercial/templates/commercial_dossier.template.json
    web/index.html web/notices.mjs web/package-lock.json web/package.json web/playwright.config.ts web/tsconfig.json web/vite.config.ts"""


def files(demo_root):
    for raw in FIXED.split():
        dst = Path(raw)
        if raw == "pharmaradar/packages.json":
            yield demo_root / "packages.json", dst
        else:
            yield dst, dst
    for name in (
        "tools/compile_v2.py",
        "radar/catalog/catalog_identity.py",
        "pharmaradar/modelpack.py",
        "pharmaradar/portable.py",
        "pharmaradar/live_registry.py",
        "pharmaradar/mira-files.json",
        "pharmaradar/labels.py",
        "pharmaradar/normalizer.py",
        "pharmaradar/mira_worker.py",
        "pharmaradar/full_identity.py",
    ):
        yield Path(name), Path(name)
    spec = modelpack.manifest(verify=True)
    for name in ["manifest.json", *spec["files"]]:
        p = Path("pharmaradar/v2") / name
        yield p, p
    for pkg, names in MODULES.items():
        for name in ["__init__", *names.split()]:
            p = Path(pkg) / (name + ".py")
            yield p, p
    for directory, pattern in [
        ("tests", r"test_\w+\.py"),
        ("workspace_tests", r"(?:test_\w+|b_http_client)\.py"),
        ("web/src", r"[\w.-]+\.(tsx?|css)"),
        ("web/tests", r"[\w.-]+\.(ts|mjs)"),
    ]:
        for src in sorted((ROOT / directory).iterdir()):
            if re.fullmatch(pattern, src.name):
                p = src.relative_to(ROOT)
                yield p, p
    for item in sorted(demo_root.rglob("*")):
        if item.is_file() and item.name != "packages.json":
            yield item, Path("pharmaradar/demo") / item.relative_to(demo_root)
    dist = Path("web/dist")
    for p in ("index.html", "THIRD_PARTY_NOTICES.txt"):
        yield dist / p, Path("pharmaradar/static") / p
    assets = sorted((ROOT / dist / "assets").iterdir())
    if not assets or not any(p.suffix == ".js" for p in assets):
        raise ValueError("Build the frontend first")
    for item in assets:
        if not re.fullmatch(r"[\w-]+\.(css|js)", item.name):
            raise ValueError("Unexpected frontend asset")
        yield item.relative_to(ROOT), Path("pharmaradar/static/assets") / item.name


def stage(out):
    if json.loads((ROOT / "pharmaradar/packages.json").read_bytes()) != []:
        raise ValueError("Data packages cannot be distributed from the research checkout")
    for row in (ROOT / ".env.example").read_text("utf8").splitlines():
        if row.strip() and not row.startswith("#") and not re.fullmatch("[A-Z0-9_]+=", row):
            raise ValueError("Non-empty sample setting")
    sys.path.insert(0, str(ROOT / "tools"))
    from build_demo_assets import build as build_demo_assets

    with TemporaryDirectory(prefix="pharmaradar-demo-assets-") as temporary:
        demo_root = Path(temporary) / "demo"
        manifest = build_demo_assets(ROOT, demo_root)
        pins = json.loads((demo_root / "packages.json").read_bytes())
        package = manifest["package"]
        if (
            len(pins) != 1
            or pins[0].get("distribution") != "synthetic_demo"
            or pins[0].get("version") != package.get("version")
            or pins[0].get("sha256") != package.get("sha256")
            or pins[0].get("bytes") != package.get("bytes")
        ):
            raise ValueError("Only the checksum-pinned synthetic demo package may be distributed")
        paths = list(files(demo_root))
        for src, _ in paths:
            path = src if src.is_absolute() else ROOT / src
            resolved = path.resolve()
            allowed_root = demo_root.resolve() if src.is_absolute() else ROOT.resolve()
            limit = 20 if src.as_posix() == "pharmaradar/v2/encoder.json.gz" else 5
            if (
                not resolved.is_relative_to(allowed_root)
                or not path.is_file()
                or path.stat().st_size > limit * 1024**2
            ):
                raise ValueError("Missing or unexpected input: " + str(src))
        out.mkdir(parents=True, exist_ok=False)
        for src, dst in paths:
            source = src if src.is_absolute() else ROOT / src
            (out / dst).parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source, out / dst)
        print(
            f"Staged {len(paths)} files including isolated synthetic demo assets "
            f"({manifest['snapshot_date']}). Review and scan this tree before distribution."
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("out", type=Path)
    stage(cli.parse_args().out)

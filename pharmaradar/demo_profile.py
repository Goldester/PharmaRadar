"""Select and validate a separate demo home; never copy data into the working profile."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

from platformdirs import user_config_path, user_data_path

from . import connections, ingest
from .jobs import Job
from .packages import Problem, Store, digest

DEMO_DIR = Path(__file__).resolve().parent / "demo"
DEMO_VERSION = "demo-snapshot-20261205"
PROFILE_MARKER = ".pharmaradar-demo-profile"
PROFILE_SCHEMA = "pharmaradar.demo_profile.v1"


def _normal_home():
    configured = os.environ.get("PHARMARADAR_NORMAL_HOME") or os.environ.get("PHARMARADAR_HOME")
    if not configured:
        # Match the ordinary profile selected in Settings -> Data directory.
        config_file = user_config_path("PharmaRadar", appauthor=False) / "directory.txt"
        try:
            configured = config_file.read_text(encoding="utf-8").strip() or None
        except OSError:
            configured = None
    if not configured:
        configured = str(user_data_path("PharmaRadar", appauthor=False))
    resolved = Path(configured).expanduser().resolve()
    os.environ["PHARMARADAR_NORMAL_HOME"] = str(resolved)
    return resolved


def _demo_home():
    configured = os.environ.get("PHARMARADAR_DEMO_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(user_data_path("PharmaRadar-Demo", appauthor=False)).expanduser().resolve()


def _manifest():
    path = DEMO_DIR / "manifest.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise Problem("Демо-материалы отсутствуют или манифест повреждён") from exc
    if (
        manifest.get("schema") != "pharmaradar.demo-distribution.v1"
        or manifest.get("demo_only") is not True
        or manifest.get("snapshot_date") != "2026-12-05"
        or manifest.get("package", {}).get("version") != DEMO_VERSION
    ):
        raise Problem("Неподдерживаемый манифест демо-дистрибутива")
    return manifest


def _verify_assets(manifest):
    root = DEMO_DIR.resolve()
    expected = set(manifest.get("files", {}))
    for relative, spec in manifest.get("files", {}).items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise Problem("Отсутствует демо-материал: " + relative)
        if path.stat().st_size != spec.get("bytes") or digest(path) != spec.get("sha256"):
            raise Problem("Контрольная сумма демо-материала не совпадает: " + relative)
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name not in {"manifest.json", "packages.json"}
    }
    if actual != expected:
        raise Problem("Состав демо-материалов не совпадает с манифестом")


def _marker(home):
    path = home / PROFILE_MARKER
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise Problem("Маркер демопрофиля повреждён") from exc
    if (
        not isinstance(value, dict)
        or value.get("schema") != PROFILE_SCHEMA
        or value.get("demo_only") is not True
        or not isinstance(value.get("created_at"), str)
        or not value["created_at"].strip()
    ):
        raise Problem("Маркер не подтверждает отдельный демопрофиль")
    return value


def _verify_cohort_bundle(home):
    from radar.commercial.cohort_evidence import load_bundle

    bundle = load_bundle(home / "cache", allow_demo_records=True)
    records = bundle.get("records", [])
    demo_records = [
        row for row in records
        if row.get("provenance") == "synthetic_demo" or row.get("test_fixture") is True
    ]
    if (
        bundle.get("status") != "loaded_demo_profile"
        or bundle.get("demo_records_loaded", 0) < 1
        or not any(
            row.get("inn") == "retatrutide"
            and row.get("indication") == "ожирение"
            and row.get("kind") == "chain"
            for row in demo_records
        )
    ):
        raise Problem("Синтетическое досье Retatrutide/ожирение не прошло проверку")
    return bundle


def _verify_trial_cache(home, manifest):
    source = DEMO_DIR / "cache" / "clinicaltrials"
    target = home / "cache" / "clinicaltrials"
    target.mkdir(parents=True, exist_ok=True)
    for relative, expected in manifest.get("files", {}).items():
        if not relative.startswith("cache/clinicaltrials/"):
            continue
        packaged = DEMO_DIR / relative
        installed = home / relative
        if not installed.exists():
            installed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(packaged, installed)
        if (
            not installed.is_file()
            or installed.stat().st_size != expected.get("bytes")
            or digest(installed) != expected.get("sha256")
        ):
            raise Problem("Локальный демокэш изменён или повреждён: " + relative)
    if not source.is_dir():
        raise Problem("В дистрибутиве отсутствует синтетический офлайн-кэш")


def _verify_therapy_rows(store):
    rows = list(connections.records(store, "us_guidelines", "therapy"))
    by_code = {row.get("details", {}).get("icd10"): row for row in rows}
    if not {"L20", "E11"}.issubset(by_code):
        raise Problem("Демонстрационные строки карты терапии L20/E11 не импортированы")
    for code, row in by_code.items():
        details = row["details"]
        if (
            details.get("country") != "US"
            or "DEMO ONLY" not in details.get("statement", "")
            or not str(details.get("url", "")).startswith("https://example.invalid/")
        ):
            raise Problem("Строка карты терапии содержит неожиданные или непомеченные данные: " + code)


def prepare_demo():
    """Create or validate the isolated demo profile, then select it for this process."""
    normal_home = _normal_home()
    home = _demo_home()
    if home == normal_home:
        raise Problem("Демопрофиль не может совпадать с обычным PHARMARADAR_HOME")
    if "demo" not in home.name.casefold():
        raise Problem("Имя каталога демопрофиля должно содержать demo")

    manifest = _manifest()
    _verify_assets(manifest)
    marker_path = home / PROFILE_MARKER
    fixture_path = DEMO_DIR / "cohort_evidence.json"

    if marker_path.is_file():
        _marker(home)
        _verify_cohort_bundle(home)
    else:
        if home.exists() and any(home.iterdir()):
            raise Problem(
                "Каталог демопрофиля уже содержит данные без штатного маркера; "
                "автоматическая перезапись запрещена"
            )
        from radar.commercial.cohort_evidence import import_demo_profile

        import_demo_profile(home, fixture_path=fixture_path, live_home=normal_home)
        _marker(home)
        _verify_cohort_bundle(home)

    # Environment selection happens only after the importer has created the marker.
    os.environ["PHARMARADAR_HOME"] = str(home)
    bundle_path = DEMO_DIR / "packages"
    os.environ["PHARMARADAR_PACKAGES"] = str(bundle_path)
    store = Store(home, bundle_path)
    if not store.demo_enabled:
        raise Problem("Store не распознал штатный маркер демопрофиля")

    pin = store.pin(DEMO_VERSION)
    package = manifest["package"]
    if pin.get("sha256") != package.get("sha256") or pin.get("bytes") != package.get("bytes"):
        raise Problem("Рейтинговый пакет не совпадает с опубликованным манифестом")

    installed = store.installed()
    if DEMO_VERSION not in installed:
        store.install(DEMO_VERSION, Job())
    else:
        store.validate(store.path(DEMO_VERSION), pin, lambda _message: None)
    active = store.active()
    if active is None or active.name != DEMO_VERSION:
        store.activate(DEMO_VERSION, Job())

    rows = list(connections.records(store, "us_guidelines", "therapy"))
    if not {"L20", "E11"}.issubset({row.get("details", {}).get("icd10") for row in rows}):
        ingest.upload(
            store,
            "us_guidelines",
            DEMO_DIR / "us_guidelines_l20.csv",
            Job(),
            date=manifest["snapshot_date"],
        )
    _verify_therapy_rows(store)
    _verify_trial_cache(home, manifest)
    _verify_cohort_bundle(home)
    return home, bundle_path


def profile_marker(home):
    path = Path(home) / PROFILE_MARKER
    if not path.is_file():
        return None
    return _marker(Path(home))


def demo_manifest():
    manifest = _manifest()
    _verify_assets(manifest)
    return manifest

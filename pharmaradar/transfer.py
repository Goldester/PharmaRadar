"""Personal transfer only. The expected hash must come from the user's original device."""

import json
import re
import stat
from tempfile import TemporaryDirectory
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from . import catalog
from .packages import Problem, digest
from .training import load, TITLES

CORE = {
    "catalog.sqlite",
    "studies.parquet",
    "links.parquet",
    "maximum.parquet",
    "categories.parquet",
    "vocabulary.parquet",
}
FILES = CORE.copy()
FILES.update(key + suffix for key in TITLES for suffix in (".parquet", ".cbm"))


def safe(meta):
    if (
        meta["schema"] != catalog.SCHEMA
        or not set(meta["files"]) <= FILES
        or "catalog.sqlite" not in meta["files"]
        or not re.fullmatch(r"(?:ct|v2)-[0-9]{8}-[a-f0-9]{8,32}", meta["version"])
    ):
        raise Problem("Поддерживаются только личные базы, созданные приложением.")
    if sum(item["bytes"] for item in meta["files"].values()) != meta["installed_bytes"]:
        raise Problem("Неверная квитанция размера.")
    if meta["version"].startswith("v2-"):
        if meta.get("normalizer_version") != 2 or not CORE <= meta["files"].keys():
            raise Problem("Неполный набор данных для пересчёта V2.")
    elif meta.get("models") or set(meta["files"]) != {"catalog.sqlite"}:
        raise Problem("В выборке ClinicalTrials.gov не должно быть весов моделей.")


def backup(store, version, job):
    folder = store.path(version)
    meta = load(folder / "installed.json")
    safe(meta)
    store.validate(folder, meta, job.progress)
    store.space(meta["installed_bytes"])
    with TemporaryDirectory(dir=store.home) as work:
        archive = Path(work) / "copy.zip"
        with ZipFile(archive, "x", compression=ZIP_DEFLATED, compresslevel=3) as z:
            for name in [*meta["files"], "installed.json"]:
                job.progress("Сохраняю " + name)
                z.write(folder / name, name)
        spec = dict(sha256=digest(archive), bytes=archive.stat().st_size)
        job.commit(lambda: archive.replace(folder.with_suffix(".zip")))
        return spec


def restore(store, path, expected, job):
    if digest(path) != expected:
        raise Problem("SHA-256 отличается от сохранённой квитанции.")
    with ZipFile(path) as z, TemporaryDirectory(dir=store.home) as work:
        if z.getinfo("installed.json").file_size > 1024**2:
            raise Problem("Слишком большая квитанция.")
        meta = json.loads(z.read("installed.json"))
        safe(meta)
        if sorted(z.namelist()) != sorted([*meta["files"], "installed.json"]):
            raise Problem("Недопустимый состав архива.")
        if meta["installed_bytes"] > 8 * 1024**3:
            raise Problem("Слишком большой архив.")
        store.space(meta["installed_bytes"])
        folder = Path(work) / "data"
        folder.mkdir()
        for name, item in meta["files"].items():
            entry = z.getinfo(name)
            if stat.S_ISLNK(entry.external_attr >> 16) or entry.file_size != item["bytes"]:
                raise Problem("Недопустимый файл.")
            with z.open(entry) as src, (folder / name).open("xb") as dst:
                while data := src.read(1 << 20):
                    job.progress(f"Перенос · {name} · {dst.tell() // 1048576} МБ")
                    dst.write(data)
        reference = catalog.create(":memory:")
        try:
            query = "SELECT sql FROM sqlite_master ORDER BY name"
            expected_schema = [r[0] for r in reference.execute(query)]
            with catalog.read(folder) as db:
                if [r[0] for r in db.execute(query)] != expected_schema:
                    raise Problem("Схема базы отличается от схемы приложения.")
                required = set(CORE) if meta.get("normalizer_version") == 2 else {"catalog.sqlite"}
                for m in catalog.models(db):
                    if m["artifact"] not in TITLES or m["normalizer_version"] != 2:
                        raise Problem("Неизвестная версия модели.")
                    require_pairs = {
                        m["artifact"] + ".cbm": m["model_sha256"],
                        m["artifact"] + ".parquet": m["sha256"]["features"],
                    }
                    required.update(require_pairs)
                    if (
                        m["features"] != meta["features"]
                        or m["score_date"] != meta["score_date"]
                        or m["source_sha256"]["cohort"] != meta["cohort"]
                        or any(meta["files"].get(k, {}).get("sha256") != v for k, v in require_pairs.items())
                    ):
                        raise Problem("Веса, признаки или дата не совпадают с паспортом.")
                if required != set(meta["files"]):
                    raise Problem("Неполный или избыточный набор файлов.")
        finally:
            reference.close()
        if store.path(meta["version"]).exists():
            if store.installed().get(meta["version"]) != meta:
                raise Problem("Существующая база отличается от резервной копии.")
            return store.activate(meta["version"], job)
        return store.finish(folder, meta, job)

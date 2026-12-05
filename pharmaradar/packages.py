"""Install only pinned archives. User-generated snapshots stay outside the code tree."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sqlite3
from contextlib import closing
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from . import catalog

ROOT = Path(__file__).parent
NAME = re.compile(r"[a-z0-9][a-z0-9-]{2,63}")


class Problem(ValueError):
    """Static, user-safe message."""


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(path, expected):
    if path.stat().st_size != expected["bytes"] or digest(path) != expected["sha256"]:
        raise Problem("Размер или SHA-256 не совпал. Рабочая база сохранена.")


class Store:
    def __init__(self, home=None, bundle=None):
        from platformdirs import user_data_path

        self.home = Path(
            home or os.getenv("PHARMARADAR_HOME") or user_data_path("PharmaRadar", appauthor=False)
        ).resolve()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.bundle = Path(bundle or os.getenv("PHARMARADAR_PACKAGES") or self.home / "downloads")
        self.pointer = self.home / "active"
        self.pins = {p["version"]: p for p in json.loads((ROOT / "packages.json").read_bytes())}

    @property
    def demo_enabled(self):
        marker = self.home / ".pharmaradar-demo-profile"
        try:
            value = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return False
        return (
            isinstance(value, dict)
            and value.get("schema") == "pharmaradar.demo_profile.v1"
            and value.get("demo_only") is True
            and isinstance(value.get("created_at"), str)
            and bool(value["created_at"].strip())
        )

    def path(self, version):
        if not NAME.fullmatch(version):
            raise Problem("Неизвестная версия пакета.")
        return self.home / version

    def active(self):
        if self.pointer.exists():
            version = self.pointer.read_text("ascii")
            meta = self.installed().get(version) or self.pins.get(version)
            if meta and meta.get("distribution") == "synthetic_demo" and not self.demo_enabled:
                raise Problem("Обычный профиль не может открыть демонстрационный пакет.")
            return self.path(version)
        return None

    def installed(self):
        result = {}
        for p in self.home.glob("*/installed.json"):
            if NAME.fullmatch(p.parent.name):
                result[p.parent.name] = json.loads(p.read_bytes())
        return result

    def packages(self):
        installed = self.installed()
        return [
            dict(
                meta,
                installed=v in installed,
                available=v in self.pins and (self.bundle / (v + ".zip")).is_file(),
            )
            for v, meta in (installed | self.pins).items()
            if self.demo_enabled or meta.get("distribution") != "synthetic_demo"
        ]

    def pin(self, version):
        if version not in self.pins:
            raise Problem("Нет доверенной квитанции для этого архива.")
        meta = self.pins[version]
        if meta.get("distribution") == "synthetic_demo" and not self.demo_enabled:
            raise Problem("Демонстрационный пакет доступен только при запуске отдельного демопрофиля.")
        return meta

    def space(self, size):
        if shutil.disk_usage(self.home).free < size + 64 * 1024**2:
            raise Problem("Не хватает свободного места для безопасного обновления.")

    def validate(self, folder, meta, progress):
        if meta["schema"] != catalog.SCHEMA or set(meta["dependencies"]) - self.installed().keys():
            raise Problem("Несовместимая схема или отсутствующая зависимость.")
        for name, spec in meta["files"].items():
            if not re.fullmatch(r"catalog\.sqlite|[a-z0-9_]+\.(cbm|parquet)", name):
                raise Problem("Недопустимый файл в пакете.")
            progress("Проверяю содержимое пакета")
            check(folder / name, spec)
        with catalog.read(folder) as db:
            ids = [m["model_id"] for m in catalog.models(db)]
            progress("Проверяю структуру SQLite")
            if 32 * 1024**2 < meta["files"]["catalog.sqlite"]["bytes"] < 900 * 1024**2:
                # Sequential reads avoid random HDD seeks during the full B-tree check.
                with closing(sqlite3.connect(":memory:")) as copy:
                    copy.execute("PRAGMA trusted_schema=OFF")
                    db.backup(
                        copy,
                        pages=4096,
                        progress=lambda _, left, total: progress(
                            f"Проверяю SQLite · {total - left:,} из {total:,} страниц"
                        ),
                    )
                    valid = copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            else:
                valid = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            if ids != meta["models"] or db.execute("PRAGMA user_version").fetchone()[0] != 1 or not valid:
                raise Problem("База повреждена или не совместима с моделями.")

    def activate(self, version, job):
        folder = self.path(version)
        meta = self.pins.get(version) or self.installed()[version]
        if meta.get("distribution") == "synthetic_demo" and not self.demo_enabled:
            raise Problem("Демонстрационный пакет доступен только в отдельном профиле.")
        self.validate(folder, meta, job.progress)
        return self.switch(meta, job)

    def switch(self, meta, job):
        if meta.get("distribution") == "synthetic_demo" and not self.demo_enabled:
            raise Problem("Демонстрационный пакет доступен только в отдельном профиле.")
        tmp = self.home / ("active-" + uuid4().hex)
        try:
            tmp.write_text(meta["version"], encoding="ascii")
            job.commit(lambda: tmp.replace(self.pointer))
        finally:
            tmp.unlink(missing_ok=True)
        return meta

    def finish(self, folder, meta, job):
        self.validate(folder, meta, job.progress)
        (folder / "installed.json").write_text(catalog.dump(meta), encoding="utf8")
        folder.rename(self.path(meta["version"]))
        return self.switch(meta, job)

    def install(self, version, job, uploaded=None):
        meta = self.pin(version)
        archive = uploaded or self.bundle / (version + ".zip")
        self.space(meta["installed_bytes"])
        job.progress("Сверяю SHA-256 архива")
        check(archive, meta)
        if self.path(version).exists():
            return self.activate(version, job)
        with TemporaryDirectory(dir=self.home) as work, ZipFile(archive) as z:
            folder = Path(work) / "data"
            folder.mkdir()
            if sorted(z.namelist()) != sorted(meta["files"]):
                raise Problem("Состав архива не совпал с квитанцией.")
            for entry in z.infolist():
                name = entry.filename
                if (
                    not re.fullmatch(r"catalog\.sqlite|[a-z0-9_]+\.(cbm|parquet)", name)
                    or stat.S_ISLNK(entry.external_attr >> 16)
                    or entry.file_size != meta["files"][name]["bytes"]
                ):
                    raise Problem("Недопустимая запись в архиве.")
                with z.open(entry) as src, (folder / name).open("xb") as dst:
                    while chunk := src.read(1 << 20):
                        job.progress(f"Распаковываю {name} · {dst.tell() // 1048576} МБ")
                        dst.write(chunk)
            return self.finish(folder, meta, job)

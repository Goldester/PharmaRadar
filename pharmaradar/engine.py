"""Local, versioned V2 jobs. Child workers never modify the active version."""

from datetime import datetime, timezone
import multiprocessing as mp
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from .analysis import shap_available
from . import catalog, modelpack
from .packages import Problem, digest
from .training import TITLES, load


def root(store):
    return Path(os.getenv("PHARMARADAR_ENGINE") or store.home / "engine").resolve()


def paths(base):
    # Paths are local administrator settings, never read from uploads or API parameters.
    conf = base / "inputs.json"
    local = load(conf) if conf.is_file() else {}
    return {
        k: (base / Path(local.get(k, default))).absolute()
        for k, default in dict(
            assets="assets",
            catalog="catalog/molecule_catalog.sqlite",
            historical="historical",
            cache="cache",
            archives="archives",
            vocab=".",
            mira_python="mira-env/bin/python",
        ).items()
    }


def archive_paths(store, base):
    dirs = [paths(base)["archives"], store.home / "aact"]
    return {
        p.stem[:8]: p
        for folder in dirs
        for p in folder.glob("*_flat.zip")
        if re.fullmatch(r"\d{8}_flat", p.stem) and p.stem[:8] >= "20260901"
    }


def weights(base):
    mapping = load(base / "weights.json") if (base / "weights.json").exists() else {}
    return {key: base / mapping.get(key, "models") / key for key in TITLES}


def history_root(base):
    return next(
        (
            v.parent.parent
            for v in weights(base).values()
            if (v.parent.parent / "panel/cohort.json").is_file()
        ),
        base,
    )


def state(store):
    from . import normalizer
    base = root(store)
    p = paths(base)
    folder = store.active()
    active = load(folder / "installed.json") if folder else {}
    auto = store.home / "auto-score"
    capable = shap_available()
    dates = sorted(archive_paths(store, base))
    available = [k for k, v in weights(base).items() if (v / "validated.json").is_file()]
    try:
        bundled = modelpack.manifest()
        pack_error = ""
    except (Problem, OSError) as exc:
        bundled = {}
        pack_error = str(exc) if isinstance(exc, Problem) else "Пакет весов недоступен."
    if bundled and active.get("cohort", bundled["cohort"]) == bundled["cohort"]:
        available = list(TITLES)
    has_archive = bool(dates)
    has_history = (history_root(base) / "panel/cohort.json").is_file()
    assets = (
        p["catalog"].is_file()
        and (p["historical"] / "historical_mira.json").is_file()
        and (p["assets"] / "Mira/release-state/CURRENT_VALIDATED").is_file()
    )
    has_input = active.get("normalizer_version") == 2
    can_train = (
        capable
        and assets
        and (
            (p["cache"] / "raw/20201201").exists()
            or (p["archives"] / "20201201_flat.zip").exists()
            or (store.home / "aact/20201201_flat.zip").exists()
        )
    )
    missing = []
    if not capable:
        missing.append("Нужно дополнение explain для CatBoost.")
    if pack_error:
        missing.append(pack_error)
    if not available and not active.get("models"):
        missing.append("Нет проверенных весов V2.")
    return dict(
        root=str(base),
        targets=[
            dict(key=k, title=v + (" · 24 мес." if k.endswith("24m") else " · 12 мес."))
            for k, v in TITLES.items()
        ],
        ready=capable and has_input and bool(available or active.get("models")),
        can_update=capable and assets and has_archive and (has_history or has_input),
        can_direct=capable and bool(bundled),
        can_extend=capable and bool(bundled) and assets and p["mira_python"].is_file(),
        extended=active.get("overlay", {}).get("extended", False),
        bundled_date=bundled.get("score_date"),
        data_series=active.get("data_series"),
        pending=active.get("overlay", {}).get("pending", 0),
        pending_studies=active.get("overlay", {}).get("pending_studies",0),
        normalizer=normalizer.state(store),
        runtime=active.get("overlay", {}).get("runtime"),
        identity_audit=active.get("overlay", {}).get("identity_audit",{}),
        can_train=can_train,
        reason=" ".join(missing),
        available=available,
        auto_score=auto.read_text() == "1" if auto.exists() else not assets,
        data_date=active.get("score_date"),
        latest_archive=dates[-1] if dates else None,
    )


def validation(store, model_id):
    with catalog.read(store.active()) as db:
        model = next((m for m in catalog.models(db) if m["model_id"] == model_id), None)
    if not model:
        raise LookupError
    key = model["artifact"]
    base = root(store)
    candidates = [
        weights(base)[key],
        base / "models" / key,
        *base.glob(f"fit-*/models/{key}"),
        modelpack.ROOT / key,
    ]
    for folder in candidates:
        if (folder / "validated.json").is_file():
            valid = load(folder / "validated.json")
            if (
                valid.get("metrics") == model.get("validation_sha256")
                and digest(folder / "metrics.json") == valid["metrics"]
                and digest(folder / "model.json") == valid["passport"]
                and load(folder / "model.json")["model_sha256"] == model["model_sha256"]
            ):
                break
    else:
        return dict(
            available=False, reason="Локальной проверки именно этих весов нет.", folds=[], comparison=None
        )
    result = (modelpack.ROOT if folder.parent == modelpack.ROOT else base) / "results.json"
    old = load(result).get("models", {}).get(key, {}) if result.exists() else {}
    comparison = None
    if (
        old.get("model_sha256") == model["model_sha256"]
        and old.get("validation", {}).get("metrics") == valid["metrics"]
    ):
        comparison = {
            k: old[k] for k in ("mean", "v1", "v2", "removed", "added", "features_changed", "outcome_changed")
        }
    folds = []
    for f in load(folder / "metrics.json")["folds"]:
        m = f["methods"]["catboost"]
        if f["train_labels_through"] > f["as_of"]:
            raise Problem("Нарушена граница временной проверки.")
        folds.append(
            dict(
                date=f["as_of"],
                train_rows=f.get("train_rows", f.get("train_n")),
                train_labels_through=f["train_labels_through"],
                rows=m["n"],
                positive=m["positive"],
                ap=m["ap"],
                hits100=m["hits100"],
                brier=m.get("brier"),
            )
        )
    return dict(available=True, folds=folds, comparison=comparison)


def history(store, ident, model_id):
    folder = store.active()
    if not folder:
        return []
    with catalog.read(folder) as db:
        selected = next((m for m in catalog.models(db) if m["model_id"] == model_id), None)
    if not selected or not selected.get("series"):
        return []
    current = load(folder / "installed.json")
    ancestors = set(current.get("ancestors", []))
    items = {}
    for version, meta in sorted(store.installed().items(), key=lambda x: x[1].get("created", "")):
        if model_id not in meta["models"] or meta["score_date"] > selected["score_date"]:
            continue
        if "ancestors" in current and version != folder.name and version not in ancestors:
            continue
        if meta.get("created", "") > current.get("created", ""):
            continue
        with catalog.read(store.path(version)) as db:
            m = next((m for m in catalog.models(db) if m.get("series") == selected["series"]), None)
            if m:
                score = db.execute(
                    "SELECT rank,score FROM score WHERE model=? AND molecule=?", (model_id, ident)
                ).fetchone()
                if score:
                    day = m["score_date"]
                    items[day] = dict(date=day, version=version, rank=score[0], score=score[1])
    return [items[d] for d in sorted(items)]


def worker(pipe, kind, base, home, previous, stage, keys, auto, use_ct):
    try:
        if os.name == "posix":
            os.setsid()
        from . import pipeline
        from .packages import Store

        data = pipeline.execute(
            Store(home),
            base,
            previous,
            stage,
            kind,
            keys,
            auto,
            lambda msg: pipe.send(("progress", msg)),
            use_ct,
        )
        pipe.send(("done", data))
    except Exception as exc:
        pipe.send(
            (
                "failed",
                str(exc)
                if isinstance(exc, Problem)
                else "Несовместимый или неполный локальный корпус. Проверь квитанции, даты и версии зависимостей.",
            )
        )
    finally:
        pipe.close()


def stop_worker(process):
    """Cancel only this job and its descendants (including a supplementary Spark runtime)."""
    if not process.is_alive():
        return
    if os.name == "nt":
        import subprocess

        command = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        subprocess.run(
            [str(command), "/PID", str(process.pid), "/T", "/F"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        import signal

        try:
            if os.getpgid(process.pid) == process.pid:
                os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    if process.is_alive():
        process.terminate()
    process.join(10)
    if process.is_alive():
        process.kill()
        process.join()


def run(store, op, job):
    kind = op.kind
    direct = op.source in {"ctgov-direct", "ctgov-mira", "ctgov-local"}
    if op.use_ct and direct:
        raise Problem("Выбери один источник обновления.")
    if (direct or op.use_ct) and (kind != "update" or not op.consent):
        raise Problem("Подтверди условия ClinicalTrials.gov для сетевого обновления.")
    cfg = state(store)
    if op.source=="ctgov-local" and cfg["data_series"]!="ctgov-direct-v2":
        raise Problem("Нужен прямой локальный срез ClinicalTrials.gov.")
    if op.source == "ctgov-mira" and not cfg["can_extend"]:
        raise Problem("Сначала подключи проверенную локальную среду MIRA.")
    if not cfg[
        {"update": "can_direct" if direct else "can_update", "score": "ready", "train": "can_train"}[kind]
    ]:
        raise Problem(cfg["reason"] or "Нужен полный исторический корпус.")
    keys = op.targets or list(TITLES)
    if not set(keys) <= TITLES.keys() or len(set(keys)) != len(keys):
        raise Problem("Неверный набор моделей.")
    base = root(store)
    store.space((4 if kind == "train" else 2) * 1024**3)
    if kind == "train":
        base.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=base if kind == "train" else store.home) as work:
        stage = Path(work)
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe(duplex=False)
        process = ctx.Process(
            target=worker,
            args=(
                child,
                kind,
                base,
                store.home,
                store.active(),
                stage,
                keys,
                cfg["auto_score"],
                op.source if direct else op.use_ct,
            ),
        )
        process.start()
        child.close()
        label = "Проверяю локальные данные"
        try:
            while True:
                job.progress(label)
                if parent.poll(0.4):
                    event, data = parent.recv()
                    if event == "done":
                        break
                    if event == "failed":
                        raise Problem(data)
                    label = data
                elif not process.is_alive():
                    raise Problem("Рабочий процесс завершился до проверки результата.")
            process.join(15)
            if process.exitcode != 0:
                raise Problem("Не удалось завершить расчёт.")
        finally:
            stop_worker(process)
            parent.close()
        if kind == "train":
            name = "fit-" + uuid4().hex
            (stage / "training").rename(base / name)
            mapping = {k: str(v.parent.relative_to(base)) for k, v in weights(base).items()}
            mapping.update({k: name + "/models" for k in keys})
            tmp = stage / "weights"
            tmp.write_text(catalog.dump(mapping), encoding="utf8")
            job.commit(lambda: tmp.replace(base / "weights.json"))
            return dict(generation=name, models=data)
        if "unchanged" in data:
            return {"version": data["unchanged"], "message": "Реестр не изменился. Текущая версия сохранена."}
        folder = stage / "workspace"
        now = datetime.now(timezone.utc)
        files = {p.name: dict(sha256=digest(p), bytes=p.stat().st_size) for p in folder.iterdir()}
        meta = dict(
            version="v2-" + data["score_date"].replace("-", "") + "-" + uuid4().hex[:10],
            schema=catalog.SCHEMA,
            normalizer_version=2,
            created=now.isoformat(),
            sources=[
                "ClinicalTrials.gov"
                if data.get("data_series") == "ctgov-direct-v2"
                else "ClinicalTrials.gov / AACT",
                "MIRA 26.09 + V2",
            ],
            license="Личные исследовательские данные. Действуют условия первоисточников.",
            bytes=0,
            files=files,
            installed_bytes=sum(v["bytes"] for v in files.values()),
            sha256=files["catalog.sqlite"]["sha256"],
            dependencies=[],
            **data,
        )
        return store.finish(folder, meta, job)

"""Rebuild, update and score use the same normalization and feature code."""

from datetime import date
from pathlib import Path
import shutil
import sqlite3
from contextlib import closing
from zipfile import ZipFile

import polars as pl
from phase_rank import panel, extract
from phase_rank.identity import Identities, molecular_programs
from phase_rank.features import ID, phase_value, prepare_trials
from . import engine, training, scoring
from .packages import Problem, digest, check
from .training import load

NCT = extract.NCT
HISTORY = load(extract.PACKAGE / "archives.json")


def pipeline_id():
    from radar.catalog import intervention_kind, registry_synonyms, molecule_normalization
    from phase_rank import identity, features
    from phase_rank.multitarget import registry_targets, targets

    return scoring.fingerprint(
        [
            Path(m.__file__).read_text(encoding="utf8")
            for m in (
                extract,
                features,
                identity,
                intervention_kind,
                molecule_normalization,
                registry_synonyms,
                registry_targets,
                targets,
                scoring,
            )
        ]
    )


def verify_input(folder, meta):
    if meta.get("normalizer_version") != 2 or meta.get("pipeline") != pipeline_id():
        raise Problem("Требуется повторная сборка с текущей версией V2 и схемы признаков.")
    for name, spec in meta["files"].items():
        from .transfer import FILES

        if name not in FILES:
            raise Problem("Неизвестный входной файл.")
        check(folder / name, spec)


def snapshot(archive, cache, spec):
    stamp = spec["date"].replace("-", "")
    raw = cache / "raw" / stamp
    aliases = cache / "aliases" / (stamp + ".parquet")
    # A newer file on the same date must never inherit another archive's aliases.
    if spec["date"] > HISTORY[-1]["date"]:
        cache = cache / "updates" / spec["sha256"]
        raw = cache / "raw" / stamp
        aliases = cache / "aliases" / (stamp + ".parquet")
    extract.extract(archive, raw, spec)
    manifest = aliases.with_suffix(".sha256")
    if aliases.exists() and spec["date"] > HISTORY[-1]["date"]:
        if not manifest.is_file() or manifest.read_text("ascii") != digest(aliases):
            raise Problem("Контрольная сумма синонимов отличается от сохранённой.")
    if not aliases.exists():
        aliases.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(archive) as z:
            meds = (
                extract.table(z, "interventions", "id intervention_type name")
                .filter(extract.tag("intervention_type").is_in(extract.TYPED))
                .rename({"id": "intervention_id"})
            )
            names = (
                extract.table(z, "intervention_other_names", "intervention_id name")
                .drop_nulls("name")
                .join(meds.select(NCT, "intervention_id"), on=[NCT, "intervention_id"], how="semi")
            )
            names = (
                names.filter(pl.col("name").str.strip_chars() != "")
                .unique()
                .sort(NCT, "intervention_id", "name")
            )
            tmp = aliases.with_suffix(".tmp")
            names.write_parquet(tmp)
            manifest.write_text(digest(tmp), encoding="ascii")
            tmp.replace(aliases)
    return raw, aliases


def bind_cohort(current, previous, partial):
    if not previous.is_file():
        return
    # Order of Polars count maps and platform line endings can differ.
    # Both embedded Parquet hashes must match before reusing the old receipt.
    if load(current) == load(previous):
        shutil.copyfile(previous, current)
    elif partial:
        raise Problem("Панель изменилась. Переобучи все модели вместе, чтобы не смешать версии каталога.")


def rebuild(store, base, dest, keys, emit):
    p = engine.paths(base)
    for spec in HISTORY:
        stamp = spec["date"].replace("-", "")
        emit("Проверяю архив и кэш " + spec["date"])
        if (p["cache"] / "raw" / stamp / "receipt.json").exists() and (
            p["cache"] / "aliases" / (stamp + ".parquet")
        ).exists():
            continue  # panel.build verifies every receipt and alias hash
        filename = stamp + "_flat.zip"
        archive = store.home / "aact" / filename
        if not archive.exists():
            archive = p["archives"] / filename
        if not archive.is_file():
            raise Problem("Для обучения не хватает среза " + spec["date"])
        snapshot(archive, p["cache"], spec)
    vocab = p["vocab"]
    if not (vocab / "condition_vocabulary.json").exists():
        from phase_rank.multitarget.condition_vocabulary import build

        name = HISTORY[0]["date"].replace("-", "") + "_flat.zip"
        archive = store.home / "aact" / name
        build(archive if archive.is_file() else p["archives"] / name, dest)
        vocab = dest
    panel.build(
        p["cache"],
        dest / "panel",
        state=p["assets"] / "Mira/release-state",
        catalog=p["catalog"],
        historical=p["historical"],
        normalizer_version=2,
        dated=dest / "dated",
        assets=p["assets"],
    )
    bind_cohort(
        dest / "panel/cohort.json",
        engine.history_root(base) / "panel/cohort.json",
        set(keys) != set(training.TITLES),
    )
    training.labels(dest, p["cache"], vocab)
    summary = {}
    for key in keys:
        training.fit(dest, key, dest / "models")
        metrics = load(dest / "models" / key / "metrics.json")
        summary[key] = dict(
            validation=load(dest / "models" / key / "validated.json"),
            folds=[dict(date=f["as_of"], metrics=f["methods"]["catboost"]) for f in metrics["folds"]],
        )
    return summary


def prior(history, folder, day, emit):
    cohort = load(history / "panel/cohort.json")
    proof = load(history / "dated/sources.json")
    if proof["cohort_sha256"] != digest(history / "panel/cohort.json"):
        raise Problem("История относится к другой версии панели.")
    voc = history / "condition_vocabulary.parquet"
    if digest(voc) != load(history / "condition_vocabulary.json")["terms_sha256"]:
        raise Problem("Не совпал словарь заболеваний.")
    shutil.copyfile(voc, folder / "vocabulary.parquet")
    vocabulary = pl.read_parquet(voc)
    maxima, kinds = [], []
    for spec in HISTORY:
        stamp = spec["date"]
        if stamp > str(day):
            break
        emit("Исторический максимум фазы и ранее известные категории · " + stamp)
        file = history / "dated" / (stamp.replace("-", "") + ".parquet")
        if digest(file) != proof["snapshots"][stamp]["sha256"]:
            raise Problem("Повреждён исторический срез.")
        pairs = pl.read_parquet(file)
        maxima.append(pairs.group_by(ID).agg(phase_value().max().alias("baseline_phase")))
        _, known = scoring.classify(pairs, vocabulary)
        kinds.extend(f.with_columns(pl.lit(k).alias("kind")) for k, f in known.items())
    return pl.concat(maxima), pl.concat(kinds), cohort


def normalize(p, cache, raw, alias, day, emit, quoted=None):
    # Do the expensive supplementary mapping before opening the identity DB.
    # A Spark heap, CUDA and the historical dictionaries need not coexist.
    from .supplement import decisions

    reference = load(p["historical"] / "historical_mira.json")
    known_names = p["historical"] / "mira_spellings.parquet"
    if digest(known_names) != reference["spellings_sha256"]:
        raise Problem("Квитанция исторических написаний не совпала.")
    known = pl.read_parquet(known_names, columns=["raw", "label"])
    names = set()
    if quoted:
        names.update(quoted.values())
    for file in (raw / "arms.parquet", alias):
        names.update(pl.read_parquet(file, columns=["name"])["name"].drop_nulls().unique().to_list())
    missing = {s: s.lower() for s in names - set(known["raw"]) if s and s.strip()}
    unknown = set(missing.values()) - set(known["label"])
    del names, known
    typed = decisions(p, cache, sorted(unknown), reference["engine"], emit) if unknown else {}
    emit("Сверяю словари и датированные связи MIRA + V2")
    ids = Identities(
        p["assets"] / "Mira/release-state",
        p["catalog"],
        p["historical"],
        assets=p["assets"],
        normalizer_version=2,
    )
    ids.prepare_registry_dates([day])
    ids.use_registry_date(day)
    studies = pl.read_parquet(raw / "studies.parquet")
    arms = pl.read_parquet(raw / "arms.parquet")
    if quoted:
        arms = arms.with_columns(pl.col("name").replace(quoted))
    aliases = pl.read_parquet(alias)
    if ids.provenance["receipt"]["engine"] != reference["engine"]:
        raise Problem("Разные поколения MIRA.")
    for label, vals in typed.items():
        owners = frozenset(ids.parent[i] for i in vals)
        ids.typed[label] = owners
        if len(owners) > 1:
            ids.ambiguous.add(label)
        elif owners:
            ids.mira[label] = next(iter(owners))
    ids.raw_labels.update(missing)
    emit(f"MIRA + V2 · {len(arms):,} строк вмешательств")
    links, _ = ids.links(arms, prepare_trials(studies, day), aliases)
    return links, ids.provenance


def parameters(meta):
    return {
        k: meta[k]
        for k in (
            "models",
            "features",
            "score_date",
            "cohort",
            "identity",
            "pipeline",
            "archive",
            "data_series",
            "overlay",
            "ancestors",
            "catalog_scope",
        )
        if k in meta
    }


def update(store, base, previous, folder, emit, use_ct=False):
    from .projection import project

    p = engine.paths(base)
    paths = engine.archive_paths(store, base)
    stamp = max(paths)
    archive = paths[stamp]
    spec = HISTORY[-1] if stamp == "20260901" else load(archive.with_suffix(".zip.json"))
    day = date.fromisoformat(spec["date"])
    if day > date.today() or stamp != day.strftime("%Y%m%d") or digest(archive) != spec["sha256"]:
        raise Problem("Дата или контрольная сумма исходного архива неверна.")
    emit("Проверяю исходный реестр · " + str(day))
    old = load(previous / "installed.json") if previous else {}
    history = engine.history_root(base)
    current = history / "panel/cohort.json"
    if current.is_file() and old.get("cohort") != digest(current):
        old = {}
    if not use_ct and old.get("normalizer_version") == 2 and old["score_date"] > str(day):
        raise Problem("Нельзя обновить базу более ранним архивом.")
    if (
        not use_ct
        and old.get("catalog_scope") == "all_roles"
        and old.get("pipeline") == pipeline_id()
        and old.get("archive") == spec["sha256"]
    ):
        verify_input(previous, old)
        shutil.copytree(previous, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("installed.json"))
        return parameters(old)
    raw, aliases = snapshot(archive, p["cache"], spec)
    extra = {}
    if use_ct:
        from . import ct_delta
        from re import fullmatch

        prior_overlay = old.get("overlay") or {}
        name = prior_overlay.get("cache_name", "")
        if (
            prior_overlay.get("anchor") == spec["sha256"]
            and fullmatch("[a-f0-9]{64}", name)
            and prior_overlay.get("adapter_sha256") == digest(Path(ct_delta.__file__))
        ):
            cached = store.home / "ct-delta" / name
            if cached.is_dir():
                if load(cached / "receipt.json")["sha256"] != old["archive"]:
                    raise Problem("Сохранённый снимок ClinicalTrials.gov отличается от активного выпуска.")
                raw, aliases, day = cached, cached / "aliases.parquet", date.fromisoformat(old["score_date"])
        raw, aliases, overlay = ct_delta.update(store, raw, aliases, str(day), emit)
        if overlay["anchor"] != spec["sha256"] or not str(day) <= overlay["date"] <= str(date.today()):
            raise Problem("Обновление относится к другому архиву или дате.")
        day = date.fromisoformat(overlay["date"])
        extra = dict(
            data_series=overlay["series"],
            overlay={
                k: overlay[k]
                for k in (
                    "anchor",
                    "series",
                    "adapter_sha256",
                    "date",
                    "source_timestamp",
                    "changed",
                    "warning",
                )
            },
        )
        extra["overlay"]["cache_name"] = raw.name
        for k in ("silent_changes", "records", "new", "removed", "requested"):
            if isinstance(overlay.get(k), int):
                extra["overlay"][k] = overlay[k]
        spec = {**spec, "sha256": overlay["sha256"]}
        if old.get("archive") == overlay["sha256"] and old.get("pipeline") == pipeline_id():
            verify_input(previous, old)
            shutil.copytree(
                previous, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("installed.json")
            )
            return parameters(old)
    studies = pl.read_parquet(raw / "studies.parquet")
    compatible_series = not old.get("overlay") or (
        use_ct and old["overlay"]["adapter_sha256"] == extra["overlay"]["adapter_sha256"]
    )
    ancestors = []
    if compatible_series and old.get("pipeline") == pipeline_id() and old.get("score_date", "") <= str(day):
        verify_input(previous, old)
        maxima = pl.read_parquet(previous / "maximum.parquet")
        kinds = pl.read_parquet(previous / "categories.parquet")
        shutil.copyfile(previous / "vocabulary.parquet", folder / "vocabulary.parquet")
        info = {k: old[k] for k in ("features", "cohort", "identity")}
        ancestors = [*old.get("ancestors", []), old["version"]]
    else:
        maxima, kinds, cohort = prior(history, folder, day, emit)
        info = dict(
            features=cohort["features"],
            cohort=digest(history / "panel/cohort.json"),
            identity=scoring.fingerprint(cohort["identity"]),
        )
    if not use_ct and stamp == "20260901" and (history / "panel/latest_links.parquet").is_file():
        # The panel pass already normalized this exact AACT extract. Verify the entire pair set.
        links = pl.read_parquet(history / "panel/latest_links.parquet").with_columns(
            pl.lit("investigational").alias("role")
        )
        pairs = pl.read_parquet(history / "dated" / (stamp + ".parquet"), columns=[ID, NCT])
        if not links.select(ID, NCT).sort(ID, NCT).equals(pairs.sort(ID, NCT)):
            raise Problem("Связи расходятся с проверенной панелью.")
        from .september import complete

        selected = links
        links = complete(p, raw, aliases, selected, emit)
        if links is None:
            links, identity = normalize(p, store.home / "mira-cache", raw, aliases, day, emit)
            if scoring.fingerprint(identity) != info["identity"] or not molecular_programs(links).select(
                selected.columns
            ).sort(ID, NCT).equals(selected.sort(ID, NCT)):
                raise Problem("Локальные связи расходятся с исторической панелью V2.")
    else:
        links, identity = normalize(p, store.home / "mira-cache", raw, aliases, day, emit)
        if scoring.fingerprint(identity) != info["identity"]:
            raise Problem("Версия MIRA или каталога отличается от обучающей панели.")
    chosen = molecular_programs(links)
    joined = chosen.select(ID, NCT).join(studies, on=NCT, validate="m:1")
    maximum = pl.concat([maxima, joined.group_by(ID).agg(phase_value().max().alias("baseline_phase"))])
    maximum = maximum.group_by(ID).agg(pl.col("baseline_phase").max())
    _, known = scoring.classify(joined, pl.read_parquet(folder / "vocabulary.parquet"))
    kinds = pl.concat([kinds, *[f.with_columns(pl.lit(k).alias("kind")) for k, f in known.items()]]).unique()
    maximum.sort(ID).write_parquet(folder / "maximum.parquet")
    kinds.sort(ID, "kind").write_parquet(folder / "categories.parquet")
    chosen.write_parquet(folder / "links.parquet")
    shutil.copyfile(raw / "studies.parquet", folder / "studies.parquet")
    project(folder, raw, archive, links, maximum, day, p, emit)
    return dict(
        models=[],
        pipeline=pipeline_id(),
        archive=spec["sha256"],
        score_date=str(day),
        ancestors=ancestors,
        catalog_scope="all_roles",
        **info,
        **extra,
    )


def execute(store, base, previous, stage, kind, keys, auto, emit, use_ct=False):
    if kind == "train":
        from contextlib import redirect_stdout

        class Progress:
            def write(self, text):
                if text.strip():
                    emit(text.strip()[:220])

            def flush(self):
                pass

        with redirect_stdout(Progress()):
            return rebuild(store, base, stage / "training", keys, emit)
    folder = stage / "workspace"
    if kind == "update":
        folder.mkdir()
        if use_ct in ("ctgov-direct", "ctgov-mira","ctgov-local"):
            from .portable import build

            info = build(store, base, previous, folder, emit, auto, extend=use_ct == "ctgov-mira",local=use_ct=="ctgov-local")
            if "unchanged" in info:
                return info
        else:
            info = update(store, base, previous, folder, emit, use_ct)
    else:
        old = load(previous / "installed.json")
        verify_input(previous, old)
        info = parameters(old)
        shutil.copytree(previous, folder, ignore=shutil.ignore_patterns("installed.json"))
    if kind == "score" or auto:
        bound = info.copy()
        if info.get("overlay"):
            bound["pipeline"] = scoring.fingerprint(
                [info["pipeline"], info["data_series"], info["overlay"]["adapter_sha256"]]
            )
        from .modelpack import inference_weights

        runtime = inference_weights(base, stage, folder, info, keys)
        if info.get("overlay", {}).get("encoder"):
            bound["pipeline"] = scoring.fingerprint([bound["pipeline"], info["overlay"]["encoder"]])
        info["models"] = scoring.score(runtime, folder, bound, keys, emit)
        if info.get("overlay"):
            from .catalog import models, dump

            with closing(sqlite3.connect(folder / "catalog.sqlite")) as db, db:
                for meta in models(db):
                    meta.update(data_series=info["data_series"], overlay=info["overlay"])
                    db.execute("UPDATE model SET data=? WHERE id=?", (dump(meta), meta["model_id"]))
    return info

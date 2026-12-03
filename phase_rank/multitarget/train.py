"""Fit independent registry-event models with nested chronological selection and replay their rankings."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import date
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from tempfile import gettempdir, TemporaryDirectory

os.environ.setdefault("POLARS_MAX_THREADS", "3")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")
import numpy as np
import polars as pl
from catboost import CatBoostClassifier
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss

from phase_rank.extract import PACKAGE, sha, write_json
from phase_rank.train import baselines, matrix, metrics
from phase_rank.verify import compare_rankings
from .train_population import select_population, POPULATION_RULE
from .train_selection import selected_files, UNVERIFIED_TARGETS

KEY = ["as_of", "molecule_id"]
BASE = PACKAGE / "artifacts"
OUT = Path(__file__).resolve().parent / "artifacts"
# Order breaks ties, and the first candidate is a fixed fallback before inner folds mature.
CANDIDATES = {
    "shallow": dict(depth=4, iterations=140, learning_rate=0.075, l2_leaf_reg=7),
    "regular": dict(depth=6, iterations=220, learning_rate=0.055, l2_leaf_reg=10),
}
FIXED = dict(loss_function="Logloss", random_seed=4281, task_type="CPU", border_count=64,
             thread_count=4, verbose=False, allow_writing_files=False)
MIN_CLASS = 15
MIN_OUTER_DATES = 2
METHODS = ["catboost", "phase_recency", "registry_opportunity", "recency", "activity", "constant"]
PAYLOAD = ("model.cbm", "features.parquet", "ranking.csv", "oof.parquet", "metrics.json", "population.json")


def validated_rows(panel_path, cohort_path, labels_path):
    cohort = json.loads(cohort_path.read_bytes())
    if sha(panel_path) != cohort["panel_sha256"]:
        raise ValueError("Panel checksum differs from its feature registry")
    features = cohort["features"]
    # Only the explicitly registered date-visible numeric columns reach CatBoost.
    if len(features) != len(set(features)) or set(features) & {
        *KEY, "display", "y", "eligible", "mature", "label_available_on", "horizon_end",
        "event_nct", "event_posted", "event_phase", "original_version_hit", "observed_on",
        "observed_through", "event_date"
    }:
        raise ValueError("Invalid feature allowlist")
    panel = pl.read_parquet(panel_path, columns=[*KEY, "display", *features])
    labels = pl.read_parquet(labels_path, columns=[*KEY, "eligible", "y", "horizon_end",
                                                  "label_available_on", "event_nct", "event_date"])
    if any(not panel.schema[c].is_numeric() for c in features):
        raise ValueError("Non-numeric feature")
    if panel.select(KEY).is_duplicated().any() or labels.select(KEY).is_duplicated().any():
        raise ValueError("Duplicate molecule/date")
    if labels["eligible"].null_count() or labels.join(panel.select(KEY), on=KEY, how="anti").height:
        raise ValueError("Label outside feature panel or missing eligibility")
    if panel.join(labels.select(KEY), on=KEY, how="anti").height:
        raise ValueError("Missing eligibility decision for a panel molecule/date")
    known = labels.filter(pl.col("y").is_not_null())
    if known.height and (not set(known["y"].unique()) <= {0, 1}
        or known["label_available_on"].null_count() or known["horizon_end"].null_count()
        or known.filter((pl.col("horizon_end") <= pl.col("as_of")) |
                        (pl.col("label_available_on") < pl.col("horizon_end")) |
                        ~pl.col("eligible")).height):
        raise ValueError("Invalid target maturity/eligibility")
    frame = panel.join(labels.filter(pl.col("eligible")), on=KEY, validate="1:1").sort(KEY)
    frame, population = select_population(frame)
    return frame, features, population


def nonoverlap(frame, cutoff):
    """Prefer the most recent completed window per ID, retaining older disjoint windows."""
    eligible = frame.filter((pl.col("label_available_on") <= cutoff) & (pl.col("as_of") < cutoff)
                            & pl.col("y").is_not_null())
    if eligible.is_empty():
        return eligible
    # Walk the small number of quarterly blocks, not individual rows. Equality is safe:
    # the target interval is (as_of, horizon_end], open at the left edge.
    retained = []
    next_start = pl.DataFrame(schema={"molecule_id": pl.String, "next_start": pl.Date})
    for block in reversed(eligible.sort("as_of").partition_by("as_of", maintain_order=True)):
        kept = block.join(next_start, on="molecule_id", how="left").filter(
            pl.col("next_start").is_null() | (pl.col("horizon_end") <= pl.col("next_start"))
        ).drop("next_start")
        if kept.height:
            retained.append(kept)
            starts = kept.select("molecule_id", pl.col("as_of").alias("next_start"))
            next_start = pl.concat([next_start.join(starts, on="molecule_id", how="anti"), starts])
    return pl.concat(retained).sort(KEY)


def selected(history, cutoff):
    mature = [record for record in history if record["labels_available_on"] <= cutoff.isoformat()]
    if len(mature) < 2:
        return next(iter(CANDIDATES)), [r["as_of"] for r in mature], {}
    scores = {name: float(np.mean([r["candidate_ap"][name] for r in mature])) for name in CANDIDATES}
    return max(scores, key=scores.get), [r["as_of"] for r in mature], scores


def opportunity_cells(frame):
    # Baseline also sees obvious registry signals for a results posting or stop event.
    active = sum(frame[c].to_numpy() for c in ("recruiting", "not_yet_recruiting", "active_not_recruiting"))
    pending = frame["trials"].to_numpy().astype(float) - frame["results_posted"].to_numpy()
    return zip(frame["baseline_phase"].to_numpy(),
               np.searchsorted([180, 730, 1825], frame["days_since_update"].to_numpy()),
               np.minimum(active, 2), np.minimum(pending, 2))


def opportunity(train, test):
    y = train["y"].to_numpy()
    prior = float(y.mean())
    counts = defaultdict(lambda: [0, 0])
    for cell, outcome in zip(opportunity_cells(train), y):
        counts[cell][0] += int(outcome)
        counts[cell][1] += 1
    return np.asarray([(counts[c][0] + 25 * prior) / (counts[c][1] + 25) for c in opportunity_cells(test)])


def evaluation(y, scores, probability):
    stats = metrics(y, scores)
    if probability:
        stats.update(mean_score=float(scores.mean()), brier=float(brier_score_loss(y, scores)),
                     logloss=float(log_loss(y, scores, labels=[0, 1])))
    return stats


def fit_candidate(x, y, features, name):
    model = CatBoostClassifier(**FIXED, **CANDIDATES[name])
    model.fit(x, y)
    model.set_feature_names(features)
    return model


def score_values(model, x):
    return model.predict_proba(x, thread_count=FIXED["thread_count"])[:, 1]


def ranks(model, rows, features, model_id, target, months):
    values = score_values(model, matrix(rows, features))
    ranked = rows.select(*KEY, pl.col("display").alias("molecule_name")).with_columns(
        pl.Series("score", values), pl.lit(model_id).alias("model_id"), pl.lit(target).alias("target"),
        pl.lit(months).alias("horizon_months")
    ).sort(["score", "molecule_id"], descending=[True, False]).with_row_index("rank", offset=1)
    return ranked.select("rank", "molecule_id", "molecule_name", "score", "as_of", "model_id",
                         "target", "horizon_months")


def replay(directory, output):
    meta = json.loads((directory / "model.json").read_bytes())
    if set(meta["sha256"]) != set(PAYLOAD):
        raise ValueError("Incomplete release receipt")
    if output.resolve() in {(directory / name).resolve() for name in (*PAYLOAD, "model.json")}:
        raise ValueError("Replay must write outside the release files")
    for name in PAYLOAD:
        if sha(directory / name) != meta["sha256"][name]:
            raise ValueError(f"Checksum mismatch for {name}")
    model = CatBoostClassifier()
    model.load_model(str(directory / "model.cbm"))
    features = meta["features"]
    rows = pl.read_parquet(directory / "features.parquet")
    if (model.feature_names_ != features or rows.select(KEY).is_duplicated().any()
        or len(rows) != meta["scored_rows"] or rows["as_of"].unique().to_list() != [date.fromisoformat(meta["as_of"])]):
        raise ValueError("Scoring rows/schema differ from the release")
    ranks(model, rows, features, meta["model_id"], meta["target"], meta["horizon_months"]).write_csv(output)
    exact = sha(output) == meta["sha256"]["ranking.csv"]
    delta = 0.0 if exact else compare_rankings(directory / "ranking.csv", output)
    return dict(byte_exact=exact, maximum_score_delta=delta)


def paired_interval(frame, baseline):
    # One holdout date = one row per molecule. All methods get identical bootstrap draws.
    y, cat, base = (frame[k].to_numpy() for k in ("y", "catboost", baseline))
    rng = np.random.default_rng(6061)
    values = []
    for _ in range(300):
        indices = rng.integers(0, len(y), len(y))
        sample = y[indices]
        if sample.any() and not sample.all():
            values.append(average_precision_score(sample, cat[indices]) -
                          average_precision_score(sample, base[indices]))
    return np.quantile(values, [0.025, 0.975]).tolist() if values else None


def build_files(labels_path, panel_path, cohort_path, output, score_day):
    parsed = re.fullmatch(r"([a-z0-9_]+)_(\d+)m", labels_path.stem)
    if not parsed:
        raise ValueError("Expected {target}_{horizon}m.parquet")
    target, months = parsed.group(1), int(parsed.group(2))
    if target in UNVERIFIED_TARGETS:
        raise ValueError(UNVERIFIED_TARGETS[target])
    labels_hash = sha(labels_path)
    definition = json.loads(labels_path.with_suffix(".json").read_bytes())
    if (definition["target"] != target or definition["horizon_months"] != months or
        definition.get("labels_sha256", labels_hash) != labels_hash):
        raise ValueError("Target label receipt differs from the data")
    frame, features, population = validated_rows(panel_path, cohort_path, labels_path)
    latest = frame.filter(pl.col("as_of") == score_day)
    if latest.is_empty():
        raise ValueError(f"No eligible molecules on {score_day}")
    known = frame.filter(pl.col("y").is_not_null() & (pl.col("label_available_on") <= score_day))
    folds, preds = [], []
    for day in sorted(known["as_of"].unique().to_list()):
        held = known.filter(pl.col("as_of") == day)
        train_rows = nonoverlap(known, day)
        p = int(train_rows["y"].sum())
        y = held["y"].to_numpy()
        if min(p, len(train_rows) - p) < MIN_CLASS:
            continue
        if min(int(y.sum()), len(y) - int(y.sum())) < 3:
            raise ValueError(f"{target} has inadequate outer class support at {day}")
        name, inner, inner_scores = selected(folds, day)
        x, test_x = matrix(train_rows, features), matrix(held, features)
        scores = baselines(train_rows, held)
        scores["registry_opportunity"] = opportunity(train_rows, held)
        candidate_ap = {}
        for candidate in CANDIDATES:
            model = fit_candidate(x, train_rows["y"].to_numpy(), features, candidate)
            candidate_scores = score_values(model, test_x)
            candidate_ap[candidate] = float(average_precision_score(y, candidate_scores))
            if candidate == name:
                scores["catboost"] = candidate_scores
        rows = held.select(*KEY, "y", "label_available_on", "horizon_end", "event_nct", "event_date").with_columns(
            *[pl.Series(k, v) for k, v in scores.items()],
            pl.col("molecule_id").is_in(train_rows["molecule_id"].unique().implode()).alias("seen_in_training"),
            pl.lit(name).alias("parameters"))
        preds.append(rows)
        folds.append(dict(as_of=day.isoformat(), labels_available_on=held["label_available_on"].max().isoformat(),
                          train_labels_through=train_rows["label_available_on"].max().isoformat(),
                          train_rows=len(train_rows), train_molecules=train_rows["molecule_id"].n_unique(),
                          train_positive=p, parameters=name, selection_dates=inner, selection_ap=inner_scores,
                          candidate_ap=candidate_ap,
                          methods={k: evaluation(y, v, k not in ("recency", "activity")) for k, v in scores.items()}))
        print(f"{labels_path.stem} {day} {name}: train={len(train_rows)} holdout={len(y)} positives={y.sum()} "
              f"AP={candidate_ap[name]:.4f}", flush=True)
    if len(folds) < MIN_OUTER_DATES or len(folds[-1]["selection_dates"]) < 2:
        raise ValueError(f"Insufficient prior nested selection history at the locked date for {target}")
    train_rows = nonoverlap(known, score_day)
    # The last outer date stays locked even during parameter selection for the release refit.
    name, inner, inner_scores = selected(folds[:-1], score_day)
    final = fit_candidate(matrix(train_rows, features), train_rows["y"].to_numpy(), features, name)
    identity = json.loads(cohort_path.read_bytes()).get("identity", {})
    norm_version = 2 if isinstance(identity, dict) and identity.get("normalizer_version") == 2 else 1
    model_id = f"catboost_{target}_{months}m_{score_day:%Y%m%d}_v{norm_version}"
    if sha(labels_path) != labels_hash:
        raise ValueError("The target file changed during training")
    folder = output / labels_path.stem
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "population.json", population)
    latest = latest.select(*KEY, "display", *features)
    latest.write_parquet(folder / "features.parquet")
    final.save_model(str(folder / "model.cbm"))
    ranks(final, latest, features, model_id, target, months).write_csv(folder / "ranking.csv")
    oof = pl.concat(preds)
    oof.write_parquet(folder / "oof.parquet")
    macro = {method: {k: float(np.mean([f["methods"][method][k] for f in folds]))
                       for k in folds[0]["methods"][method] if k not in ("n", "positive")}
             for method in METHODS}
    last = preds[-1]
    intervals = {b: paired_interval(last, b) for b in ("registry_opportunity", "phase_recency")}
    slices = {}
    for seen in (True, False):
        block = last.filter(pl.col("seen_in_training") == seen)
        if block.height:
            slices["seen" if seen else "unseen"] = evaluation(block["y"].to_numpy(), block["catboost"].to_numpy(), True)
    cal = (last.with_columns((pl.col("catboost") * 10).floor().clip(0, 9).alias("decile"))
           .group_by("decile").agg(pl.len().alias("n"), pl.col("catboost").mean().alias("mean_prediction"),
                                   pl.col("y").mean().alias("observed_fraction")).sort("decile"))
    write_json(folder / "metrics.json", dict(folds=folds, macro=macro, locked_date=folds[-1]["as_of"],
               locked_paired_ap_delta_ci95=intervals, locked_seen_unseen=slices, locked_calibration=cal.to_dicts(),
               inner_criterion="Mean date-level AP on prior walk-forward predictions mature at the selection date",
               default_before_two_mature_inner_dates=next(iter(CANDIDATES))))
    meta = dict(model_id=model_id, target=target, horizon_months=months, as_of=score_day.isoformat(),
                score_date=score_day.isoformat(), target_definition=definition["target_definition"],
                risk_set=definition["risk_set"] + " " + POPULATION_RULE, identity_namespace="published-phase-rank-catalog",
                score_kind="uncalibrated_ranking_score",
                score_interpretation="Чем выше score, тем выше приоритет проверки этого исхода на указанном горизонте. Индивидуальная вероятность не калибрована.",
                ranking_rows=len(latest), model_sha256=sha(folder / "model.cbm"), ranking_sha256=sha(folder / "ranking.csv"),
                features=features, feature_source="Registered as-of columns in phase_rank/artifacts/cohort.json",
                parameters={**FIXED, **CANDIDATES[name]}, parameter_grid=CANDIDATES, selected=name,
                final_selection_dates=inner, final_selection_ap=inner_scores, scored_rows=len(latest),
                training_rows=len(train_rows), training_molecules=train_rows["molecule_id"].n_unique(),
                training_positive=int(train_rows["y"].sum()), train_labels_through=train_rows["label_available_on"].max().isoformat(),
                source_sha256=dict(panel=sha(panel_path), cohort=sha(cohort_path), labels=labels_hash),
                sha256={f: sha(folder / f) for f in PAYLOAD},
                packages={p: version(p) for p in ["catboost", "numpy", "polars", "scikit-learn", "pyarrow"]})
    if norm_version == 2:
        meta.update(normalizer_version=2, identity_namespace="pharmaradar.mira.v2",
                    feature_source="Dated V2 panel bound by source_sha256")
    write_json(folder / "model.json", meta)
    with TemporaryDirectory() as scratch:
        replay(folder, Path(scratch) / "ranking.csv")
    return meta


@contextmanager
def publish_lock(folder):
    """Serialize installation of the same target across processes; OS releases the lock on exit."""
    import sys
    key = hashlib.sha256(str(folder.resolve()).casefold().encode()).hexdigest()
    path = Path(gettempdir()) / f"pharmaradar-publish-{key}.lock"
    with path.open("a+b") as lock:
        if lock.seek(0, os.SEEK_END) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def train(labels_path, panel_path, cohort_path, output, score_day):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".build-", dir=output) as tmp:
        staging = Path(tmp)
        meta = build_files(labels_path, panel_path, cohort_path, staging, score_day)
        ready = staging / labels_path.stem
        folder = output / labels_path.stem
        with publish_lock(folder):
            if not folder.exists():
                ready.replace(folder)
            else:
                # Individual renames are atomic. The receipt is the commit marker: a reader
                # checking all hashes will reject a mixed generation after an interruption.
                for name in (*PAYLOAD, "model.json"):
                    (ready / name).replace(folder / name)
        return meta


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    fit = sub.add_parser("fit")
    fit.add_argument("--labels", type=Path, nargs="+", required=True)
    batch = sub.add_parser("fit-selected")
    batch.add_argument("--design", type=Path, required=True)
    batch.add_argument("--labels-dir", type=Path, required=True)
    for command in (fit, batch):
        command.add_argument("--panel", type=Path, default=BASE / "panel.parquet")
        command.add_argument("--cohort", type=Path, default=BASE / "cohort.json")
        command.add_argument("--out", type=Path, default=OUT)
        command.add_argument("--date", type=date.fromisoformat, required=True)
    check = sub.add_parser("replay")
    check.add_argument("--model", type=Path, required=True)
    check.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if args.action == "replay":
        print(json.dumps(replay(args.model, args.out)))
    else:
        paths = selected_files(args.design, args.labels_dir, args.panel, args.date) if args.action == "fit-selected" else args.labels
        for labels_path in paths:
            train(labels_path, args.panel, args.cohort, args.out, args.date)


if __name__ == "__main__":
    main()

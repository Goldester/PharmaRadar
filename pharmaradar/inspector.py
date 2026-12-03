"""Exact inspection of numeric, binary, symmetric CatBoost classifiers."""

from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
import math

from . import catalog
from .analysis import shap_available
from .packages import Problem, check
from .training import TITLES, load

TOLERANCE = 1e-8
SCORE_TOLERANCE = 1e-12


def sigmoid(x):
    return 1 / (1 + math.exp(-x)) if x >= 0 else math.exp(x) / (1 + math.exp(x))


def finite(v):
    return float(v) if math.isfinite(v) else None


def require(condition):
    if not condition:
        raise Problem("Структура, путь или численный результат не совпали с CatBoost. Объяснение недоступно.")


def inspect_model(model, vector, source_values, score):
    import numpy as np
    from catboost import Pool

    names = model.feature_names_
    vector = np.asarray(vector, dtype=np.float32)
    pool = Pool(vector.reshape(1, -1), feature_names=names)
    scale, bias = model.get_scale_and_bias()
    require(isinstance(bias, (float, int)) and len(names) == len(source_values) == len(vector))
    with TemporaryDirectory() as work:
        file = Path(work) / "trees.json"
        model.save_model(str(file), format="json")
        doc = load(file)
    require("oblivious_trees" in doc and len(doc["oblivious_trees"]) == model.tree_count_)
    cols = {f["feature_index"]: f for f in doc["features_info"]["float_features"]}
    indexes = model.calc_leaf_indexes(pool, thread_count=2)[0]
    counts = model.get_tree_leaf_counts()
    all_values = model.get_leaf_values()
    staged = model.staged_predict(pool, prediction_type="RawFormulaVal", eval_period=1, thread_count=2)
    target = float(model.predict(pool, prediction_type="RawFormulaVal", thread_count=2)[0])
    probability = float(model.predict_proba(pool, thread_count=2)[0, 1])

    # CatBoost's SHAP backend may reject a non-unit scale. Affine transformation
    # preserves additivity: scale every attribution and transform the expected value.
    shap_model = model.copy()
    shap_model.set_scale_and_bias(1.0, 0.0)
    shap = shap_model.get_feature_importance(pool, type="ShapValues", thread_count=2)[0] * scale
    shap[-1] += bias
    shap_error = abs(math.fsum(shap) - target)
    overview, details = [], []
    running = 0.0
    offset = 0
    stage_error = 0.0
    for i, (tree, leaf, stage, count) in enumerate(
        zip(doc["oblivious_trees"], indexes, staged, counts, strict=True)
    ):
        leaf, count = int(leaf), int(count)
        split_list = tree["splits"] or []
        depth = len(split_list)
        require(count == 1 << depth and len(tree["leaf_values"]) == count and 0 <= leaf < count)
        values = all_values[offset : offset + count].tolist()
        offset += count
        require(values == tree["leaf_values"])
        path = []
        actual = 0
        for bit, s in enumerate(split_list):
            require(s["split_type"] == "FloatFeature")
            f = cols[s["float_feature_index"]]
            j = f["flat_feature_index"]
            x = float(vector[j])
            border = float(np.float32(s["border"]))
            missing = f["nan_value_treatment"]
            right = (missing == "AsTrue") if math.isnan(x) else x > border
            actual |= int(right) << bit
            path.append(
                dict(
                    bit=bit,
                    feature=names[j],
                    threshold=border,
                    value=finite(x),
                    go_right=right,
                    missing_route=missing,
                )
            )
        require(actual == leaf)
        value = values[leaf]
        running += value
        raw = bias + scale * running
        stage_error = max(stage_error, abs(raw - float(stage[0])))
        overview.append(
            dict(
                index=i,
                depth=depth,
                leaf=leaf,
                leaf_value=value,
                contribution=scale * value,
                raw=raw,
                score=sigmoid(raw),
                features=sorted({p["feature"] for p in path}),
            )
        )
        details.append(dict(index=i, leaf=leaf, scale=scale, splits=path[::-1], leaves=values))
    require(offset == len(all_values) and len(overview) > 0)
    tree_error = abs(target - (bias + math.fsum(t["contribution"] for t in overview)))
    score_error = max(abs(sigmoid(target) - probability), abs(sigmoid(raw) - score), abs(probability - score))
    max_error = max(tree_error, shap_error, stage_error, score_error)
    require(math.isfinite(max_error) and max_error <= TOLERANCE and score_error <= SCORE_TOLERANCE)
    features = [
        dict(
            index=i,
            name=name,
            value=finite(v),
            source_value=finite(s) if s is not None else None,
            contribution=float(c),
        )
        for i, (name, v, s, c) in enumerate(zip(names, vector, source_values, shap[:-1], strict=True))
    ]
    summary = dict(
        schema="pharmaradar.catboost_inspector.v1",
        base=float(shap[-1]),
        raw=target,
        score=probability,
        bias=bias,
        scale=scale,
        transform="sigmoid",
        features=features,
        trees=overview,
        max_error=max_error,
        errors=dict(leaves=tree_error, shap=shap_error, staged=stage_error, score=score_error),
        tolerance=TOLERANCE,
        score_tolerance=SCORE_TOLERANCE,
    )
    return summary, details


def inspect(folder, mid, model_id):
    if not shap_available():
        raise Problem("Установи дополнение explain для просмотра модели.")
    with catalog.read(folder) as db:
        meta = next((m for m in catalog.models(db) if m["model_id"] == model_id), None)
        row = db.execute(
            "SELECT score,rank FROM score WHERE model=? AND molecule=?", (model_id, mid)
        ).fetchone()
    if not meta or not row or meta.get("normalizer_version") != 2 or meta["artifact"] not in TITLES:
        raise Problem("Нет применимой модели V2 и рассчитанной оценки.")
    key = meta["artifact"]
    files = [folder / (key + suffix) for suffix in (".cbm", ".parquet")]
    rev = tuple((x.stat().st_mtime_ns, x.stat().st_size) for x in files)
    return read_model(folder, mid, model_id, row[0], row[1], catalog.dump(meta), rev)


@lru_cache(maxsize=4)
def read_model(folder, mid, model_id, score, rank, metadata, revision):
    import json
    import polars as pl
    from catboost import CatBoostClassifier

    meta = json.loads(metadata)
    key = meta["artifact"]
    manifest = load(folder / "installed.json")
    cbm, parquet = [folder / (key + suffix) for suffix in (".cbm", ".parquet")]
    for file, name in ((cbm, "model"), (parquet, "features")):
        spec = manifest["files"][file.name]
        require(spec["sha256"] == meta["sha256"][name])
        check(file, spec)
    model = CatBoostClassifier().load_model(str(cbm))
    require(model.feature_names_ == meta["features"] == manifest["features"])
    frame = pl.scan_parquet(parquet).filter(pl.col("molecule_id") == mid).collect()
    require(frame.height == 1 and str(frame["as_of"][0]) == meta["score_date"])
    values = frame.select(model.feature_names_)
    summary, trees = inspect_model(model, values.to_numpy()[0], values.row(0), score)
    summary.update(
        molecule_id=mid,
        model=meta,
        version=manifest["version"],
        rank=rank,
        input_sha256={
            k: spec["sha256"]
            for k, spec in manifest["files"].items()
            if k
            in {
                "links.parquet",
                "studies.parquet",
                "maximum.parquet",
                "categories.parquet",
                "vocabulary.parquet",
            }
        },
        pipeline=manifest["pipeline"],
        archive_sha256=manifest["archive"],
    )
    return summary, trees

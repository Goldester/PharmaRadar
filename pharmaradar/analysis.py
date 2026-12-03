"""Thin bindings to the existing analyst engines. Never create an approval."""

from importlib.util import find_spec
import json
import math
import re

from . import catalog, credentials
from .packages import Problem


SENSITIVE = re.compile(
    r"(?i)\b(?:password|passwd|passcode|пароль|x-amz-signature|access_token|api[_-]?key)\b"
    r"|https?://[^\s/]+:[^\s/]+@|-----BEGIN [A-Z ]*PRIVATE KEY"
)


def public_record(item):
    """Withhold entire free-text fields with credential markers. Keep other modules."""
    if isinstance(item, dict):
        return {k: public_record(v) if not SENSITIVE.search(k) else "[скрыто]" for k, v in item.items()}
    if isinstance(item, list):
        return [public_record(v) for v in item]
    if isinstance(item, str) and SENSITIVE.search(item):
        return "[Поле скрыто из-за возможных учётных данных в тексте первоисточника.]"
    return item


def shap_available():
    return all(find_spec(name) for name in ("catboost", "polars", "numpy", "pyarrow", "sklearn"))


def explain(folder, mid, model_id):
    if not shap_available():
        raise Problem("Для локального расчёта SHAP установи дополнение explain.")
    import polars as pl
    import numpy as np
    from catboost import CatBoostClassifier, Pool

    with catalog.read(folder) as db:
        meta = next((m for m in catalog.models(db) if m["model_id"] == model_id), None)
        row = db.execute("SELECT score FROM score WHERE molecule=? AND model=?", (mid, model_id)).fetchone()
    if not row or not meta or not re.fullmatch(r"[a-z0-9_]+", meta["artifact"]):
        raise Problem("Нет опубликованной оценки для этого ID.")
    key = meta["artifact"]
    model = CatBoostClassifier().load_model(str(folder / (key + ".cbm")))
    values = (
        pl.scan_parquet(folder / (key + ".parquet"))
        .filter(pl.col("molecule_id") == mid)
        .select(model.feature_names_)
        .collect()
    )
    if values.height != 1:
        raise Problem("Нет однозначного вектора признаков.")
    x = values.to_numpy().astype(np.float32)
    pool = Pool(x, feature_names=model.feature_names_)
    raw = float(model.predict(pool, prediction_type="RawFormulaVal", thread_count=2)[0])
    shap = model.get_feature_importance(pool, type="ShapValues", thread_count=2)[0]
    if abs(float(shap.sum()) - raw) > 1e-7 or abs(1 / (1 + math.exp(-raw)) - row[0]) > 1e-12:
        raise Problem("Объяснение не воспроизводит опубликованный балл.")
    features = [
        dict(name=n, value=float(v) if math.isfinite(v) else None, contribution=float(c))
        for n, v, c in zip(model.feature_names_, x[0], shap[:-1])
    ]
    return dict(
        base=float(shap[-1]),
        raw=raw,
        score=row[0],
        features=sorted(features, key=lambda r: -abs(r["contribution"])),
    )


def task(store, request, job):
    from radar.commercial.sources import SourceClient

    kind, query = request.kind, request.query.strip()
    cache = store.home / "cache"
    client = SourceClient(cache / "clinicaltrials", offline=not request.live)
    if kind == "backup":
        from .transfer import backup

        return backup(store, query, job)
    if kind == "refresh":
        from .refresh import refresh

        return refresh(store, query, job, incremental=request.incremental, resume=request.resume)
    if kind == "source":
        from .ingest import run

        return run(store, request, job)
    if kind in {"literature", "protocol"}:
        from datetime import date
        from tempfile import TemporaryDirectory

        job.progress("Получаю первичную запись")
        if kind == "protocol":
            with TemporaryDirectory(dir=store.home) as work:
                snap = SourceClient(work).trial(query)
        else:
            snap = SourceClient(cache / "references" / date.today().isoformat()).literature(query)
        record = public_record(snap.payload)
        return dict(source=snap.reference(), redacted=record != snap.payload, record=record)
    if kind == "therapy":
        from radar import therapy_map, icd_reference

        icd_reference.CACHE = cache / "icd-reference"
        job.progress("Проверяю нозологию и документы")
        index = (
            None if therapy_map.DATA.is_file() else dict(diseases=[], ambiguities={}, documents=[], rows=[])
        )

        def loader(url):
            job.progress("Проверяю документы США")
            return credentials.discovery_loader(url)

        return therapy_map.build(
            query,
            index=index,
            live=request.live,
            selection=request.selection,
            discover_missing=request.live and request.icd_consent,
            discovery_loader=loader,
        )
    if kind == "commercial":
        from radar.commercial.molecule_dossier import auto_collect_molecule

        stages = {
            "identity": "Проверяю идентификаторы",
            "registry": "Ищу исследования",
            "alternatives": "Проверяю альтернативы",
            "market": "Проверяю цены",
            "indication": "Проверяю показание",
        }
        return auto_collect_molecule(
            client,
            query,
            cache=cache,
            offline=not request.live,
            indication=request.indication or None,
            nct=request.nct or None,
            progress=lambda e: job.progress(stages.get(e.get("stage"), "Собираю досье")),
        )
    packet = json.loads(request.payload) if isinstance(request.payload, str) else request.payload
    if kind == "review":
        from radar.commercial.direct_review import prepare_direct_review

        client.offline = True
        job.progress("Сверяю доказательства с локальными снимками")
        try:
            return prepare_direct_review(packet, client, request.indication, request.nct)
        except ValueError:
            raise Problem(
                "Не удалось подтвердить исходное досье. Проверь NCT, точное показание и сохранённые ответы источников."
            ) from None
    if kind == "finance":
        from radar.commercial.dossier import build_dossier

        job.progress("Проверяю подтверждения и финансовые предпосылки")
        try:
            return build_dossier(packet)
        except (KeyError, ValueError):
            raise Problem(
                "Расчёт отклонён. Проверь полноту исходных данных, согласованность сценария и оба экспертных подтверждения с актуальными SHA-256."
            ) from None
    raise Problem("Неизвестная операция.")

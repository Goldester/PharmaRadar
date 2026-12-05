"""Thin bindings to the existing analyst engines. Never create an approval."""

from importlib.util import find_spec
import json
import math
import re

from . import catalog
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


def is_demo_profile(home):
    """Trust only the marker written by the isolated demo-profile importer."""
    if home is None:
        return False
    try:
        marker = home / ".pharmaradar-demo-profile"
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (AttributeError, OSError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    return (
        isinstance(value, dict)
        and value.get("schema") == "pharmaradar.demo_profile.v1"
        and value.get("demo_only") is True
        and isinstance(value.get("created_at"), str)
        and bool(value["created_at"].strip())
    )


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
    from .network import Client, Network

    kind, query = request.kind, request.query.strip()
    if kind == "normalizer-install":
        from . import engine, normalizer
        if not request.consent:
            raise Problem("Подтверди установку зависимостей и условия поставщиков.")
        receipt = normalizer.install(store,job)
        cfg = engine.state(store)
        if cfg["data_series"]=="ctgov-direct-v2" and not cfg["extended"]:
            receipt["update"]=engine.run(store,request.model_copy(update={"kind":"update","source":"ctgov-local"}),job)
        return receipt
    if kind == "normalizer-query":
        from .full_identity import inspect
        return inspect(store,query,job)
    if kind in ("coverage","related"):
        from . import connections
        return connections.coverage(store,job) if kind=="coverage" else connections.related(store,query,job.progress)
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
        client=Client(store,Network(store,True,job))
        snap=client.trial(query) if kind=="protocol" else client.literature(query)
        record=public_record(snap.payload)
        return dict(source=snap.reference(), redacted=record != snap.payload, record=record)
    if kind == "therapy":
        from . import therapy
        return therapy.build(store,request,job)
    if kind in ("commercial","review"):
        from . import commerce
        return commerce.run(store,request,job)
    if kind == "finance":
        from radar.commercial.dossier import build_dossier, build_scenarios, build_route_comparison

        demo_home = getattr(store, "home", None)
        active_demo_profile = is_demo_profile(demo_home)
        if request.demo_profile and not active_demo_profile:
            raise Problem("Демо-подтверждения доступны только в изолированном профиле с маркером .pharmaradar-demo-profile.")
        if request.operation == "demo-package":
            if not request.demo_profile or not active_demo_profile:
                raise Problem("Демонстрационный пакет доступен только в изолированном демопрофиле.")
            from radar.commercial.demo_finance import build_demo_package
            return build_demo_package()

        try:
            packet = json.loads(request.payload) if isinstance(request.payload, str) else request.payload
        except (TypeError, json.JSONDecodeError) as exc:
            detail = getattr(exc, "msg", str(exc))
            line = getattr(exc, "lineno", None)
            column = getattr(exc, "colno", None)
            location = f" (строка {line}, столбец {column})" if line is not None else ""
            raise Problem("JSON не прошёл серверный разбор" + location + ": " + detail) from None

        if isinstance(packet, dict) and packet.get("demo_profile") is True and not (request.demo_profile and active_demo_profile):
            raise Problem("Демо-подтверждения недействительны вне изолированного демопрофиля. Загрузи рабочий пакет с двумя экспертными проверками.")
        if request.demo_profile and (not active_demo_profile or not isinstance(packet, dict) or packet.get("demo_profile") is not True):
            raise Problem("В демопрофиле ожидается пакет с явной меткой demo_profile=true и активным маркером профиля.")

        job.progress("Проверяю подтверждения и финансовые предпосылки")
        try:
            if request.operation == "scenarios":
                return build_scenarios(packet, allow_demo=(request.demo_profile and active_demo_profile))
            if request.operation == "route-comparison":
                return build_route_comparison(packet, allow_demo=request.demo_profile)
            return build_dossier(packet, allow_demo=request.demo_profile)
        except (KeyError, ValueError) as exc:
            detail = str(exc).strip() or "неизвестная ошибка проверки"
            action = (
                "проверь указанный маршрут и сценарий, заполни отмеченные входы, пересчитай SHA-256 и получи оба подтверждения заново"
                if request.operation == "route-comparison" else
                "исправь указанный параметр, пересчитай SHA-256 и получи оба подтверждения заново"
            )
            raise Problem("Расчёт отклонён: " + detail + ". Действие: " + action + ".") from None
    packet = json.loads(request.payload) if isinstance(request.payload, str) else request.payload
    raise Problem("Неизвестная операция.")

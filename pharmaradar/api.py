"""Loopback API for a single local OS user."""

from contextlib import asynccontextmanager
from datetime import date as Day
import json
import os
from pathlib import Path
import re
import shutil
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from platformdirs import user_config_path
from pydantic import BaseModel, Field, SecretStr

from . import __version__, analysis, catalog, credentials, jobs
from .packages import Store, Problem, ROOT


class Filters(BaseModel):
    q: str = Field("", max_length=200)
    phase: float | None = Field(None, ge=0, le=4)
    sponsor: str = Field("", max_length=200)
    condition: str = Field("", max_length=200)
    top: int | None = Field(None, ge=1)
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0, le=10_000_000)
    sort: Literal["rank", "display", "phase", "trials", "score"] = "rank"
    order: Literal["asc", "desc"] = "asc"
    model_id: str = Field("", max_length=150)
    molecule_id: str = Field("", max_length=200)
    as_of: Day | None = None
    known_by: Day | None = None


class Operation(BaseModel):
    kind: Literal[
        "normalizer-install",
        "normalizer-query",
        "coverage",
        "related",
        "therapy",
        "commercial",
        "finance",
        "review",
        "protocol",
        "literature",
        "refresh",
        "source",
        "backup",
        "update",
        "score",
        "train",
    ]
    query: str = Field("", max_length=200)
    indication: str | None = Field(None, max_length=400)
    nct: str | None = Field(None, max_length=16)
    max_indications: int = Field(3, ge=1, le=10)
    selection: str | None = Field(None, max_length=200)
    live: bool = False
    icd_consent: bool = False
    full_text: bool = False
    payload: dict | str | None = None
    source: str = Field("", max_length=64)
    operation: str = Field("", max_length=64)
    start: str | None = None
    end: str | None = None
    consent: bool = False
    incremental: bool = False
    use_ct: bool = False
    resume: bool = True
    demo_profile: bool = False
    targets: list[str] = Field(default_factory=list, max_length=11)


class CommercialBatchRequest(BaseModel):
    filters: Filters
    score_date: str = Field(max_length=32)
    model_sha256: str | None = Field(None, max_length=64)
    live: bool = False


class Key(BaseModel):
    value: SecretStr


class Options(BaseModel):
    auto_score: bool


CONFIG = user_config_path("PharmaRadar", appauthor=False) / "directory.txt"
API = "/api/v1"


def create_app(home=None, bundle=None):
    selected = home or os.getenv("PHARMARADAR_HOME")
    if selected is None and CONFIG.is_file():
        selected = CONFIG.read_text("utf8")
    store = Store(selected, bundle)
    queue = jobs.Queue()

    @asynccontextmanager
    async def lifecycle(app):
        yield
        queue.close()

    app = FastAPI(
        title="PharmaRadar Local API",
        version=__version__,
        lifespan=lifecycle,
        docs_url=None,
        redoc_url=None,
        description="Single local user. Mutations require the X-PharmaRadar header with value 1.",
    )

    @app.middleware("http")
    async def guard(request, call_next):
        host = request.headers.get("host", "")
        if not re.fullmatch(r"(?:localhost|127\.0\.0\.1)(?::[0-9]{1,5})?", host):
            return Response(status_code=403)
        if request.headers.get("origin", "http://" + host) != "http://" + host or request.headers.get(
            "sec-fetch-site", "none"
        ) not in ("none", "same-origin"):
            return Response(status_code=403)
        if request.method not in ("GET", "HEAD"):
            if request.headers.get("x-pharmaradar") != "1":
                return Response(status_code=403)
            limit = 32 * 1024**2
            if request.url.path in (API + "/source-import", API + "/restore"):
                limit = 6 * 1024**3
            if request.url.path.startswith(API + "/credentials"):
                limit = 2048
            length = request.headers.get("content-length", "0")
            if "transfer-encoding" in request.headers or not length.isdecimal() or int(length) > limit:
                return Response(status_code=413)
        try:
            response = await call_next(request)
        except Exception:
            response = JSONResponse({"detail": "Не удалось обработать локальные данные."}, status_code=500)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Проверь формат и допустимые значения полей."}, status_code=422)

    @app.exception_handler(Problem)
    async def failed(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(LookupError)
    async def absent(request, exc):
        return JSONResponse({"detail": "Запись не найдена."}, status_code=404)

    def active():
        folder = store.active()
        if not folder:
            raise Problem("Сначала собери локальную базу в настройках.")
        return folder

    @app.get(API + "/status")
    def status():
        from radar.therapy_map import DATA

        folder = store.active()
        counts = [0, 0]
        if folder:
            with catalog.read(folder) as db:
                counts = [
                    db.execute("SELECT count(*) FROM " + k).fetchone()[0] for k in ("molecule", "study")
                ]
        return dict(
            path=str(store.home),
            demo_profile=analysis.is_demo_profile(store.home),
            version=__version__,
            active=folder.name if folder else None,
            packages=store.packages(),
            free_bytes=shutil.disk_usage(store.home).free,
            reviewed_index=DATA.is_file() or (store.home/'therapy_map_index.json').exists(),
            molecules=counts[0],
            studies=counts[1],
            shap=analysis.shap_available(),
        )

    @app.post(API + "/directory")
    async def directory():
        nonlocal store
        if home or os.getenv("PHARMARADAR_HOME"):
            raise Problem("Путь задан при запуске. Измени PHARMARADAR_HOME перед следующим запуском.")
        if any(not f.done() for j, f in queue.jobs.values()):
            raise Problem("Сначала дождись завершения заданий.")
        try:
            import tkinter as tk
            from tkinter.filedialog import askdirectory

            window = tk.Tk()
            window.withdraw()
            window.attributes("-topmost", True)
            try:
                chosen = askdirectory(parent=window, title="Папка для данных PharmaRadar")
            finally:
                window.destroy()
        except Exception:
            raise Problem("Диалог ОС недоступен. Укажи путь через PHARMARADAR_HOME.") from None
        if chosen:
            path = Path(chosen)
            dest = Store(path if path.name == "PharmaRadar" else path / "PharmaRadar")
            CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            CONFIG.write_text(str(dest.home), encoding="utf8")
            store = dest
        return {"path": str(store.home)}

    @app.get(API + "/models")
    def models():
        if not store.active():
            return []
        with catalog.read(active()) as db:
            return catalog.models(db)

    @app.get(API + "/ranking")
    @app.get(API + "/ranking.csv")
    def ranking(request: Request, f: Filters = Query()):
        export = request.url.path.endswith(".csv")
        with catalog.read(active()) as db:
            meta = next((m for m in catalog.models(db) if m["model_id"] == f.model_id), None)
            if not meta:
                raise LookupError
            if (f.as_of and f.as_of.isoformat() < meta["score_date"]) or (
                f.known_by and f.known_by.isoformat() < meta["issued_on"]
            ):
                raise Problem("Этот выпуск ещё не был доступен на выбранную дату.")
            result = catalog.listing(db, f, f.model_id, export)
            if export:
                return Response(
                    result,
                    media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="ranking.csv"'},
                )
            return dict(model=meta, **result)

    @app.get(API + "/molecules")
    def molecules(f: Filters = Query()):
        with catalog.read(active()) as db:
            return catalog.listing(db, f)

    @app.get(API + "/molecule")
    def molecule(id: str):
        with catalog.read(active()) as db:
            return catalog.molecule(db, id)

    @app.get(API + "/studies")
    def studies(f: Filters = Query()):
        with catalog.read(active()) as db:
            return catalog.studies(db, f, f.molecule_id)

    @app.get(API + "/study")
    def study(id: str):
        with catalog.read(active()) as db:
            return catalog.study(db, id)

    @app.get(API + "/explanation")
    def explanation(id: str, model_id: str):
        return analysis.explain(active(), id, model_id)

    @app.get(API + "/inspector")
    def inspection(id: str, model_id: str):
        from .inspector import inspect

        return inspect(active(), id, model_id)[0]

    @app.get(API + "/inspector/tree")
    def tree(id: str, model_id: str, index: int = Query(ge=0)):
        from .inspector import inspect

        return inspect(active(), id, model_id)[1][index]

    @app.get(API + "/inspector/feature")
    def trace(
        id: str,
        model_id: str,
        feature: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(30, ge=1, le=200),
    ):
        from . import inspector, lineage, engine

        folder = active()
        summary = inspector.inspect(folder, id, model_id)[0]
        return lineage.feature(engine.root(store), folder, summary, feature, offset, limit)

    @app.get(API + "/inspector/report")
    def full_report(id: str, model_id: str):
        from . import inspector, lineage, engine

        folder = active()
        report = lineage.report(engine.root(store), folder, *inspector.inspect(folder, id, model_id))
        return Response(
            catalog.dump(report),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="catboost-inspection.json"'},
        )

    @app.get(API + "/validation")
    def validation(model_id: str):
        from . import engine

        active()
        return engine.validation(store, model_id)

    @app.get(API + "/history")
    def history(id: str, model_id: str):
        from .engine import history

        return history(store, id, model_id)

    @app.get(API + "/engine")
    def engine_state():
        from .engine import state

        return state(store)

    @app.get(API + "/engine/pending")
    def pending_mira():
        from fastapi.responses import JSONResponse

        with catalog.read(active()) as db:
            rows = db.execute(
                "SELECT id, json_extract(data,'$.record.awaiting_mira') AS names "
                "FROM study WHERE names IS NOT NULL ORDER BY id"
            )
            import json

            items = [{"nct_id": r[0], "names": json.loads(r[1])} for r in rows]
        return JSONResponse(
            items, headers={"Content-Disposition": 'attachment; filename="awaiting-mira.json"'}
        )

    @app.post(API + "/engine/setup")
    async def connect():
        from .setup import connect

        if any(not f.done() for j, f in queue.jobs.values()):
            raise Problem("Дождись окончания текущих операций.")
        return connect(store)

    @app.put(API + "/engine")
    def engine_options(options: Options):
        (store.home / "auto-score").write_text(str(int(options.auto_score)), encoding="ascii")
        return engine_state()

    @app.get(API + "/credentials")
    def keys():
        return credentials.settings()

    @app.put(API + "/credentials/{ident}")
    def save(ident: str, body: Key):
        credentials.change(ident, body.value.get_secret_value())
        return keys()

    @app.delete(API + "/credentials/{ident}")
    def remove(ident: str):
        credentials.change(ident, None)
        return keys()

    @app.get(API + "/sources")
    def sources():
        from .ingest import sources

        return sources(store)

    @app.get(API + "/library")
    def library(
        q: str = "", source: str = "", offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200)
    ):
        from .ingest import library

        return library(store, q, source, offset, limit)

    @app.post(API + "/digests")
    def digests(packet: dict):
        from radar.commercial.dossier import candidate_approval_digest, identity_approval_digest

        try:
            return dict(
                candidate_sha256=candidate_approval_digest(packet),
                identity_sha256=identity_approval_digest(packet),
            )
        except ValueError:
            raise Problem("Нужен полный документ с кандидатом.") from None

    @app.post(API + "/finance-route-draft")
    def finance_route_draft(packet: dict):
        from radar.commercial.auto_route_draft import build_route_draft
        try:
            return build_route_draft(packet)
        except (KeyError, TypeError, ValueError) as exc:
            raise Problem(str(exc)) from None

    @app.post(API + "/review-approval")
    def approval(body: dict):
        from .review_approval import record_approval
        try:
            return record_approval(body.get("packet"), body.get("gate"), body.get("record"))
        except (ValueError, TypeError) as exc:
            raise Problem(str(exc)) from None

    @app.post(API + "/jobs")
    def submit(op: Operation):
        if op.kind in ("score", "update", "train"):
            from .engine import run

            return queue.submit(lambda job: run(store, op, job))
        return queue.submit(lambda job: analysis.task(store, op, job))

    @app.post(API + "/commercial-batch")
    def commercial_batch(body: CommercialBatchRequest):
        from .commercial_batch import ranked_selection, run_batch

        folder = active()
        with catalog.read(folder) as db:
            try:
                snapshot, rows = ranked_selection(catalog, db, body.filters, body.score_date, body.model_sha256)
            except ValueError as exc:
                raise Problem(str(exc)) from None
        def action(job):
            if active() != folder:
                raise Problem("Активный выпуск изменился. Повтори выбор Top-N.")
            def collect(ident, item_job):
                if active() != folder:
                    raise Problem("Активный выпуск изменился.")
                return analysis.task(store, Operation(kind="commercial", query=ident, live=body.live), item_job)
            return run_batch(rows, snapshot, collect, job, live=body.live,
                             selection=body.filters.model_dump(mode="json", exclude={"offset","limit","sort","order"}))
        return queue.submit(action)

    @app.get(API + "/jobs/{ident}")
    def job_info(ident: str):
        return queue.get(ident).snapshot()

    @app.get(API + "/jobs/{ident}/result")
    def result(ident: str):
        row = queue.get(ident).snapshot()
        if row["status"] != "done":
            raise Problem("Задание ещё не завершено.")
        return Response(
            json.dumps(row["result"], ensure_ascii=False, indent=2, allow_nan=False),
            media_type="application/json",
        )

    def batch_item(ident: str, item: int):
        row = queue.get(ident).snapshot()
        if row["status"] != "done":
            raise Problem("Задание ещё не завершено.")
        data = row["result"] or {}
        entries = data.get("items") or []
        if data.get("schema") != "pharmaradar.commercial.batch.v1" or not 0 <= item < len(entries):
            raise LookupError
        result = entries[item].get("result")
        if not isinstance(result, dict):
            raise Problem("По этой молекуле нет досье.")
        return result

    @app.get(API + "/jobs/{ident}/batch/{item}/result")
    def batch_item_result(ident: str, item: int):
        return batch_item(ident, item)

    def preliminary_card(ident: str, item: int | None = None):
        from .card_projection import project

        row = queue.get(ident).snapshot()
        if row["status"] != "done":
            raise Problem("Задание ещё не завершено.")
        try:
            if item is None:
                return project(row["result"] or {})
            dossier = batch_item(ident, item)
            batch = row["result"]
            entry = batch["items"][item]
            context = {**batch["ranking"], **{k:entry.get(k) for k in ("molecule_id","display","rank","score")}}
            return project(dossier, ranking_context=context)
        except ValueError as exc:
            raise Problem(str(exc)) from None

    @app.get(API + "/jobs/{ident}/card")
    def card_json(ident: str, item: int | None = Query(None, ge=0)):
        return preliminary_card(ident, item)

    @app.get(API + "/jobs/{ident}/card.xlsx")
    def card_xlsx(ident: str, item: int | None = Query(None, ge=0)):
        from .card_projection import workbook
        try:
            data = workbook(preliminary_card(ident, item))
        except ValueError as exc:
            raise Problem(str(exc)) from None
        return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="preliminary-card.xlsx"'})

    @app.get(API + "/jobs/{ident}/result.xlsx")
    def result_xlsx(ident: str):
        row = queue.get(ident).snapshot()
        if row["status"] != "done":
            raise Problem("Задание ещё не завершено.")
        result = row["result"]
        if not isinstance(result, dict) or not any(k in result for k in (
                "indication_dossiers", "label_indication_dossiers", "candidate", "cashflow", "cases", "calculations")):
            raise Problem("XLSX доступен только для коммерческого досье или финансового расчёта.")
        from radar.commercial.xlsx_export import render
        try:
            content = render(result)
        except (ValueError, TypeError, KeyError) as exc:
            raise Problem("Не удалось подготовить XLSX: " + str(exc)) from None
        return Response(
            content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="pharmaradar-commercial.xlsx"'},
        )

    @app.delete(API + "/jobs/{ident}")
    def cancel(ident: str):
        return queue.get(ident).cancel()

    @app.post(API + "/activate")
    def activate(version: str):
        return queue.submit(lambda job: store.activate(version, job))

    @app.get(API + "/backup")
    def download(version: str):
        path = store.path(version).with_suffix(".zip")
        if not path.is_file() or version not in store.installed():
            raise LookupError
        return FileResponse(path, filename=path.name)

    async def upload(request, limit, action):
        size = int(request.headers.get("content-length", 0))
        if not 0 < size <= limit:
            raise HTTPException(413, "Недопустимый размер файла.")
        store.space(size)
        file = store.home / ("upload-" + uuid4().hex)
        try:
            with file.open("xb") as out:
                async for data in request.stream():
                    if out.tell() + len(data) > size:
                        raise HTTPException(413)
                    out.write(data)
            return queue.submit(lambda job: action(file, job), file.unlink)
        except BaseException:
            file.unlink(missing_ok=True)
            raise

    @app.post(API + "/restore")
    async def restore(request: Request, sha256: str = Query(pattern="^[a-fA-F0-9]{64}$")):
        from .transfer import restore

        return await upload(request, 6 * 1024**3, lambda file, job: restore(store, file, sha256.lower(), job))

    @app.post(API + "/source-import")
    async def source_import(request: Request, source: str, consent: bool = False, date: Day | None = None, document: str = Query("",max_length=32)):
        from . import ingest

        if not consent or not any(s["id"] == source and "import" in s["operations"] for s in sources()):
            raise Problem("Проверь источник и подтверди право на использование файла.")
        return await upload(
            request,
            (6 if source == "aact" else 2) * 1024**3,
            lambda file, job: ingest.upload(
                store, source, file, job, date=date.isoformat() if date else None,document=document
            ),
        )

    static = ROOT / "static"
    if not static.exists():
        static = ROOT.parent / "web/dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True))
    return app

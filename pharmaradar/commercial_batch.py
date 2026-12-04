"""Bounded batch of preliminary commercial dossiers from one actual ranking."""
import json
from .jobs import Cancelled

MAX_BATCH = 100


def ranked_selection(catalog, db, filters, score_date, model_sha256=None):
    if not filters.top or not 1 <= filters.top <= MAX_BATCH:
        raise ValueError(f"Выбери Top-N от 1 до {MAX_BATCH}.")
    model = next((m for m in catalog.models(db) if m["model_id"] == filters.model_id), None)
    if not model or model.get("score_date") != score_date or (model_sha256 and model.get("model_sha256") != model_sha256):
        raise ValueError("Версия рейтинга изменилась. Обнови рейтинг и повтори выбор.")
    # Always use all matching ranks, not just the visible page or its sort.
    f = filters.model_copy(update={"offset":0, "limit":MAX_BATCH, "sort":"rank", "order":"asc"})
    if (f.as_of and f.as_of.isoformat() < model["score_date"]) or (
        f.known_by and (not model.get("issued_on") or f.known_by.isoformat() < model["issued_on"])
    ):
        raise ValueError("Выпуск ещё не был доступен на выбранную дату.")
    result = catalog.listing(db, f, f.model_id)
    items = result["items"]
    if not items:
        raise ValueError("В выбранном рейтинге нет молекул.")
    if result["total"] != len(items) or len(items) > MAX_BATCH:
        raise ValueError("Выборка превышает лимит пакета.")
    if len({r["molecule_id"] for r in items}) != len(items):
        raise ValueError("В рейтинге обнаружены повторяющиеся идентификаторы.")
    snapshot = {k:model.get(k) for k in ("model_id","target","horizon_months","score_date","issued_on","model_sha256","data_series","normalizer")}
    rows = [{k:r.get(k) for k in ("molecule_id","display","rank","score")} for r in items]
    return snapshot, rows


class ItemJob:
    def __init__(self, parent, prefix):
        self.parent, self.prefix = parent, prefix

    def progress(self, text):
        self.parent.progress(self.prefix + " · " + text)

    def preview(self, title, value):
        # Keep the batch polling response bounded. Each full report is retained
        # in the completed batch result, not duplicated into progress previews.
        self.parent.progress(self.prefix + " · " + title)


def run_batch(rows, snapshot, collect, job, *, live=False, selection=None):
    if not 1 <= len(rows) <= MAX_BATCH:
        raise ValueError("Недопустимый размер пакета.")
    entries = [{**row,"status":"queued","result":None,"error":None} for row in rows]

    def preview():
        job.preview("Коммерческий анализ Top-N", [
            {k:v for k,v in entry.items() if k != "result"} for entry in entries
        ])

    for i, entry in enumerate(entries):
        prefix = f"{i+1}/{len(entries)} · {entry['display']}"
        job.progress(prefix)
        entry["status"] = "running"
        preview()
        try:
            result = collect(entry["molecule_id"], ItemJob(job,prefix))
            if not isinstance(result, dict):
                raise ValueError("Несовместимый результат досье.")
            json.dumps(result, allow_nan=False)
            if result.get("status") == "identity_resolution_required":
                state = "identity_resolution_required"
            elif result.get("schema") != "pharmaradar.commercial.molecule_dossier.v1":
                raise ValueError("Несовместимый контракт досье.")
            elif not result.get("indication_dossiers"):
                state = "no_indications"
            elif (any(r.get("error") for r in result["indication_dossiers"])
                  or any(s.get("error") for s in result.get("sources",[]) if isinstance(s,dict))):
                state = "partial"
            else:
                state = "preliminary"
            entry.update(status=state,result=result)
        except Cancelled:
            raise
        except Exception as exc:
            # Do not expose private paths, credentials or untrusted raw errors.
            entry.update(status="failed",error=type(exc).__name__ + " · Не удалось собрать досье; проверь источники.")
        preview()
    return {"schema":"pharmaradar.commercial.batch.v1","status":"preliminary_not_approved",
            "usable_in_financial_model":False,"ranking":snapshot,"selection":selection,
            "live":live,"items":entries}

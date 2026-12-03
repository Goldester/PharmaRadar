"""One complete current ClinicalTrials.gov inventory, then incremental refreshes."""

import gzip
from datetime import date
import hashlib
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from http.client import HTTPException
from urllib.error import HTTPError

import polars as pl

from . import ct_delta as ct
from .packages import Problem, digest
from .training import load

SERIES = "ctgov-direct-v2"
TABLES = ("studies", "arms", "aliases", "titles")
LIMIT = 40 * 1024**2


class Pages(ct.Pages):
    """Bounded compressed responses, atomically cached per registry timestamp.

    Inherit exactly the same selection, pagination and membership checks as
    the AACT delta reader. Only the transport changes for the larger pages.
    """

    def __init__(self, home, stamp, emit):
        self.cache = Path(home) / "ct-pages" / ct.key(stamp)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.emit, self.bytes, self.digests = emit, 0, []

    def get(self, **params):
        uri = ct.API + "studies?" + urlencode(params)
        file = self.cache / ct.key(uri)
        if file.is_file():
            with file.open("rb") as f:
                checksum, raw = f.read(32), f.read(LIMIT + 1)
            if checksum != hashlib.sha256(uri.encode() + raw).digest():
                file.unlink()
                raise Problem("Повреждена страница реестра. Повтори загрузку.")
        else:
            request = Request(
                uri,
                headers={
                    "Accept-Encoding": "gzip",
                    "Accept": "application/json",
                    "User-Agent": "PharmaRadar/0.1",
                },
            )
            time.sleep(0.4)
            for attempt in range(4):
                try:
                    with urlopen(request, timeout=90) as response:
                        dest = urlparse(response.geturl())
                        if dest.scheme != "https" or dest.hostname != "clinicaltrials.gov":
                            raise Problem("Неожиданный адрес источника.")
                        raw = response.read(LIMIT + 1)
                    break
                except (OSError, HTTPException) as exc:
                    code = exc.code if isinstance(exc, HTTPError) else None
                    if attempt == 3 or (code and code < 500 and code != 429):
                        raise Problem(
                            f"Ошибка ClinicalTrials.gov ({code or 'сеть'}). Операцию можно повторить."
                        ) from exc
                    self.emit(f"Повтор запроса к ClinicalTrials.gov · {attempt + 1}/3")
                    time.sleep((15 if code == 429 else 2) * (attempt + 1))
            checksum = hashlib.sha256(uri.encode() + raw).digest()
        self.bytes += len(raw)
        if len(raw) > LIMIT or self.bytes > 2 * 1024**3:
            raise Problem("Превышен допустимый размер ответа ClinicalTrials.gov.")
        data = raw
        if raw.startswith(b"\x1f\x8b"):
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
                data = f.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise Problem("Слишком большая страница ClinicalTrials.gov.")
        result = json.loads(data)
        if not isinstance(result.get("studies"), list):
            raise Problem("Неожиданный формат ответа ClinicalTrials.gov.")
        if not file.exists():
            tmp = file.with_suffix(".part")
            tmp.write_bytes(checksum + raw)
            tmp.replace(file)
        self.digests.append(checksum.hex())
        return result


def strings(columns):
    return dict.fromkeys(columns.split(), pl.String)


STUDIES = strings(
    "nct_id study_type study_first_posted_date last_update_posted_date results_first_posted_date "
    "phase overall_status enrollment enrollment_type number_of_arms primary_completion_date "
    "primary_completion_date_type why_stopped has_dmc is_fda_regulated_drug start_date start_date_type "
    "allocation masking primary_purpose intervention_model number_of_facilities "
    "number_of_primary_outcomes_to_measure number_of_secondary_outcomes_to_measure number_of_sae_subjects "
    "minimum_age_num minimum_age_unit maximum_age_num maximum_age_unit"
)
STUDIES.update(
    dict.fromkeys("leads collaborators lead_classes countries conditions".split(), pl.List(pl.String))
)
STUDIES.update(dict.fromkeys("n_analyses n_p_values reported_primary".split(), pl.UInt32))
SCHEMAS = [
    STUDIES,
    dict(strings("nct_id intervention_id name design_group_id group_type"), background=pl.Boolean),
    strings("nct_id intervention_id name"),
    strings("nct_id brief_title"),
]


def initial(out, day, pages):
    groups = [[] for _ in TABLES]
    batches = [[] for _ in TABLES]

    def flush():
        for rows, frames, schema in zip(groups, batches, SCHEMAS):
            frames.append(pl.DataFrame(rows, schema=schema))
            rows.clear()

    excluded, count = [], 0
    for item in pages.listing(ct.SCOPE, ct.FIELDS, "Лекарственные исследования"):
        count += 1
        ident = ct.nct(item)
        converted = ct.adapt(item, day)
        if not converted:
            excluded.append(ident)
            continue
        study, arms, aliases, title = converted
        if study.keys() != STUDIES.keys():
            raise Problem("Изменилась схема адаптера ClinicalTrials.gov.")
        groups[0].append(study)
        groups[1].extend(arms)
        groups[2].extend(aliases)
        groups[3].append(dict(nct_id=ident, brief_title=title))
        if len(groups[0]) >= 2000:
            flush()
    if not count or len(excluded) > count // 100:
        raise Problem("В выдаче реестра слишком мало подходящих исследований.")
    flush()
    for name, frames in zip(TABLES, batches):
        pages.emit("Сборка таблицы · " + name)
        keys = [k for k in ("nct_id", "intervention_id", "design_group_id", "name") if k in frames[0].columns]
        pl.concat(frames).sort(keys).write_parquet(out / (name + ".parquet"))
        frames.clear()
    return dict(
        scope=count,
        records=count - len(excluded),
        excluded=len(excluded),
        excluded_ids=sorted(excluded),
        new=count,
        requested=count,
        changed=count,
        removed=0,
        silent_changes=0,
    )


def verified(raw, adapter):
    meta = load(raw / "receipt.json")
    if (
        meta["series"] != SERIES
        or meta["adapter_sha256"] != adapter
        or ct.key({k: v for k, v in meta.items() if k != "sha256"}) != meta["sha256"]
        or any(digest(raw / (k + ".parquet")) != meta["outputs"][k + ".parquet"] for k in TABLES)
    ):
        raise Problem("Нарушена целостность среза ClinicalTrials.gov.")
    return meta


def sync(store, previous, emit):
    emit("Проверяю дату обновления ClinicalTrials.gov")
    stamp = ct.version()
    adapter = ct.key([digest(Path(__file__)), digest(Path(ct.__file__))])
    root = store.home / "ct-live"
    root.mkdir(exist_ok=True)
    baseline = None
    old = previous.get("overlay") or {}
    if previous.get("data_series") == SERIES and old.get("source_timestamp",previous["score_date"])[:10] > stamp[:10]:
        raise Problem("Дата ClinicalTrials.gov раньше даты текущего среза.")
    if old.get("series") == SERIES and old.get("adapter_sha256") == adapter:
        raw = root / ct.key([adapter, old["source_timestamp"], old["previous"]])
        if raw.is_dir():
            baseline = verified(raw, adapter)
            if baseline["sha256"] != previous["archive"]:
                raise Problem("Исходный снимок не соответствует выбранной базе.")
            if baseline["source_timestamp"] == stamp:
                return raw, baseline
    parent = baseline["sha256"] if baseline else None
    dest = root / ct.key([adapter, stamp, parent])
    if dest.is_dir():
        result = verified(dest, adapter)
        if result["source_timestamp"] != stamp or result["previous"] != parent:
            raise Problem("Не совпадает версия кеша ClinicalTrials.gov.")
        return dest, result
    store.space(3 * 1024**3)
    pages = Pages(store.home, stamp, emit)
    day = stamp[:10]
    with TemporaryDirectory(dir=root) as tmp:
        out = Path(tmp) / "snapshot"
        out.mkdir()
        # A periodic complete reread catches silent edits to fields outside
        # the daily inventory and bounds the size of a long-delayed delta.
        full_date = baseline.get("full_date", baseline["date"]) if baseline else day
        overdue = (date.fromisoformat(day) - date.fromisoformat(full_date)).days >= 90
        if baseline and not overdue:
            stats = ct.merge(raw, raw / "aliases.parquet", out, day, pages, baseline)
        else:
            if overdue:
                emit("Плановая полная сверка протоколов ClinicalTrials.gov")
            stats = initial(out, day, pages)
            full_date = day
            if baseline:
                prev_ids = set(pl.read_parquet(raw / "studies.parquet", columns=["nct_id"])["nct_id"])
                ids = set(pl.read_parquet(out / "studies.parquet", columns=["nct_id"])["nct_id"])
                if len(prev_ids - ids) > max(5, len(prev_ids) // 20):
                    raise Problem("При полной сверке потеряно слишком много протоколов. База сохранена.")
                stats.update(new=len(ids - prev_ids), removed=len(prev_ids - ids))
        if ct.version() != stamp:
            raise Problem("Версия реестра сменилась в ходе загрузки. Повтори обновление.")
        result = dict(
            stats,
            previous=parent,
            full_date=full_date,
            series=SERIES,
            source="ClinicalTrials.gov",
            adapter_sha256=adapter,
            source_timestamp=stamp,
            date=day,
            fields=ct.FIELDS,
            scope_filter=ct.SCOPE,
            bytes=pages.bytes,
            page_hashes=pages.digests,
            outputs={p.name: digest(p) for p in sorted(out.glob("*.parquet"))},
        )
        result["sha256"] = ct.key(result)
        (out / "receipt.json").write_text(json.dumps(result), encoding="utf8")
        out.rename(dest)
    return dest, result

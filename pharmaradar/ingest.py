"""Consent-based local source manager. No automatic model/catalog replacement."""

from contextlib import closing
from datetime import date as Day, datetime, timezone
from itertools import chain, islice
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from radar.catalog import unii_dictionary
from radar import ru_guideline_discovery as guidelines, ru_registration as grls
from radar.evidence import source_library as evidence
from radar.registries import pmda_library, regulatory_refresh
from radar.registries.regulatory_refresh_fetch import FDA, JP
from .packages import ROOT, Problem
from . import ingest_files as files
from .ingest_files import GIB, MIB

REGISTRY = {x["id"]: x for x in json.loads((ROOT / "sources.json").read_bytes())}
UMIN = "https://upload.umin.ac.jp/ctr_csv/ctr_data_j.csv.gz"
NCIT = "https://evs.nci.nih.gov/ftp1/NCI_Thesaurus/Thesaurus.FLAT.zip"
UNII = "https://precision.fda.gov/uniisearch/archive"
UNII_RELEASE = "2026-08-04"
UNII_PINS = {
    "UNIIs": "c63082f452eed6a172bc90a9a09ef54e298373edfca790c82237997b5edf874e",
    "UNII_Data": "e768525350d17e0eedfa179e62563226e9da0a3d5bda006d27b7b94600a76ee9",
}
PLAN = {
    "open_targets": (
        "probe dictionary",
        94127965,
        "Выпуск Open Targets 26.09 для MIRA. Четыре исходные таблицы Parquet с проверкой SHA-256. Не включает обученные модели или словарь локальных связей.",
    ),
    "guideline_metadata": (
        "probe sync import",
        MIB,
        "Индекс С. Сошникова от 04.08.2026. Проверка контрольной суммы оригинального CSV. Без текстов рекомендаций.",
    ),
    "grls": (
        "probe import",
        None,
        "XLSX с листом «Действующий» или официальный ZIP из четырёх статусных XLSX. Укажи дату выгрузки.",
    ),
    "clinicaltrials": (
        "probe",
        None,
        "Загрузку протоколов и построение каталога запускай отдельно в настройках.",
    ),
    "aact": (
        "probe import",
        2500 * MIB,
        "Через аккаунт CTTI скачай один YYYYMMDD_flat.zip. Дата обязательна для неизвестного SHA-256. Архив сохраняется для отдельного запуска расчёта.",
    ),
    "europe_pmc": (
        "probe sync import",
        None,
        "Мировой поиск по ранним фазам до 366 дней за запрос. Только метаданные и рефераты. Импорт cohort_publications.json или cohort_evidence.json для коммерческого анализа.",
    ),
    "pmda": (
        "probe sync",
        10 * MIB,
        "Решения и индекс обзоров PMDA за период до 366 дней, без загрузок PDF.",
    ),
    "fda": (
        "probe sync import",
        15 * MIB,
        "Drugs@FDA ZIP. Исходные подачи NDA/BLA со статусом AP или TA. Не содержит Orange Book или Purple Book.",
    ),
    "umin": (
        "probe sync import",
        240 * MIB,
        "Официальный двуязычный CSV или CSV.gz с двумя строками заголовка. Только некоммерческие исследования.",
    ),
    "who": (
        "probe import",
        None,
        "Скачай XML или XML.gz на портале ICTRP. Реестр внутри записи не меняет источник. Коммерческое применение запрещено.",
    ),
    "cde": ("probe import", None, "CSV UTF-8 с полями 登记号, 试验通俗题目, 适应症, 药物名称, 试验状态."),
    "ncit": (
        "probe dictionary import",
        20 * MIB,
        "Thesaurus.FLAT.zip, отдельный справочник с поиском. Модель не меняется.",
    ),
    "unii": (
        "probe dictionary import",
        52 * MIB,
        "Автозагрузка выпуска FDA от 04.08.2026. Для ручной сборки импортируй UNIIs и UNII_Data ZIP по очереди, указав дату выпуска. Словарь модели не меняется.",
    ),
}
DEFAULT = (
    "probe import",
    None,
    "Нет автоматического импорта оригинала. Личный индекс CSV UTF-8 с полями id,title,date и необязательным note. Для копий ICTRP выбирай WHO.",
)
for _source in ("ru_guidelines","us_guidelines","minds","cma"):
    PLAN[_source]=("probe import",None,
        "Разделы рекомендаций в CSV UTF-8. Поля id,icd10,title,url,edition,section,statement,inn,polarity. "
        "Данные требуют проверки. Обычный CSV заметок тоже доступен."
        + (" Можно импортировать PDF Минздрава после индекса РФ или исходный therapy_map_index.json для четырёх стран." if _source=="ru_guidelines" else ""))
PLAN.update(
    openfda=("probe import",None,"Ответ drug/label.json с массивом results. Показания отображаются на карте отдельно от рекомендаций."),
    dailymed=("probe import",None,"Инструкция в формате SPL XML. Сверяется раздел показаний 34067-9."),
    prices=("probe import",None,"Импорт сохранённой HTML-страницы реестра цен. Онлайн-проверка в коммерческом досье."),
    krug_dobra=("probe sync import",None,"Публичные перечни 1 и 2, или исходный ru_access_index.json. Финансирование пациента не подразумевается."),
    eis=("probe import",None,"Выгрузка контрактов gosplan в JSON либо CSV ссылочных заметок."),
    icd10=("probe import",None,"Оригинал ICD-10 2019 ClaML XML.zip. При сетевом поиске загружается автоматически."),
    esnsi=("probe import",None,"НСИ 2.27 в формате CSV с проверкой контрольной суммы."))
RESERVE = {
    "umin": 4 * GIB,
    "ncit": GIB,
    "unii": 2 * GIB,
    "pmda": 100 * MIB,
    "fda": 512 * MIB,
    "grls": 512 * MIB,
    "guideline_metadata": 64 * MIB,
    "europe_pmc": 512 * MIB,
    "open_targets": 256 * MIB,
}
PROBES = {
    "clinicaltrials": "https://clinicaltrials.gov/api/v2/version",
    "europe_pmc": evidence.EPMC + "?query=phase&format=json&pageSize=1",
    "pmda": JP,
    "umin": UMIN,
    "unii": UNII,
    "ncit": NCIT,
    "fda": FDA,
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False)


def folder(store):
    return store.home / "source-library"


def operation(source, op):
    if source not in REGISTRY or op not in PLAN.get(source, DEFAULT)[0].split():
        raise Problem("Для этого источника нет такой операции.")


def sources(store):
    status = {}
    index = folder(store) / "index.sqlite"
    if index.exists():
        with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='workspace_status'").fetchone():
                status = {k: json.loads(v) for k, v in db.execute("SELECT source,body FROM workspace_status")}
    archives = sorted((store.home / "aact").glob("*_flat.zip.json"))
    if archives:
        data = json.loads(archives[-1].read_bytes())
        status["aact"] = dict(
            data, bytes=data["size_bytes"], records=data.get("studies"), archives=len(archives)
        )
    result = []
    for key, definition in REGISTRY.items():
        ops, estimate, hint = PLAN.get(key, DEFAULT)
        result.append(
            dict(
                definition,
                operations=ops.split(),
                estimate_bytes=estimate,
                required_bytes=RESERVE.get(key),
                hint=hint,
                last=status.get(key),
            )
        )
    return result


def library(store, q="", source="", offset=0, limit=50):
    rows, total = evidence.search(folder(store), q or "", source or "", offset=offset, limit=limit)
    receipts = {}
    for key in {r["receipt"] for r in rows}:
        if not re.fullmatch("[0-9a-f]{64}", key):
            raise Problem("В локальном индексе повреждён идентификатор первоисточника.")
        raw = (folder(store) / "blobs" / key[:2] / (key + ".json")).read_bytes()
        if evidence.digest(raw) != key:
            raise Problem("Не совпала контрольная сумма квитанции первоисточника.")
        meta = json.loads(raw)
        receipts[key] = {
            k: meta[k] for k in ("origin", "checked_at", "date", "sha256", "terms_url") if meta.get(k)
        }
    return dict(
        total=total,
        items=[
            dict(
                id=r["id"],
                source=r["source"],
                title=r["title"],
                date=r["since"],
                url=r["url"],
                record=dict(
                    kind=r["kind"],
                    body=r["body"],
                    details=r["details"],
                    receipt=r["receipt"],
                    provenance=receipts[r["receipt"]],
                ),
            )
            for r in rows
        ],
    )


def publish(store, source, rows, job, meta, *, mode="merge"):
    """Make a complete update visible only at commit. Keep other windows/sources."""
    dest = folder(store)
    dest.mkdir(exist_ok=True)
    meta.update(source=source, checked_at=now(), terms_url=REGISTRY[source]["terms_url"])
    start, end = meta.get("start", ""), meta.get("end", "")
    key = evidence.write_blob(dest, encode(meta).encode(), ".json")
    with closing(sqlite3.connect(dest / "index.sqlite")) as db, db:
        db.executescript(
            evidence.SCHEMA
            + """
          CREATE TABLE IF NOT EXISTS workspace_status(source TEXT PRIMARY KEY,body TEXT);
          CREATE TEMP TABLE seen(id TEXT PRIMARY KEY);
        """
        )
        db.execute("BEGIN IMMEDIATE")
        if mode == "window":
            db.execute("DELETE FROM evidence WHERE source=? AND since<=? AND until>=?", (source, end, start))
        if mode == "replace":
            db.execute("DELETE FROM evidence WHERE source=?", (source,))
        count = 0
        for count, item in enumerate(rows, 1):
            since = item.get("since", meta.get("date") or "")
            details = encode(item["details"])
            if len(details) > 4 * MIB or count > 3_000_000:
                raise Problem("Слишком большой объём данных для одной операции.")
            try:
                db.execute("INSERT INTO seen VALUES (?)", (item["id"],))
            except sqlite3.IntegrityError:
                raise Problem("Повторяющиеся ID в одном файле. Прежняя версия сохранена.") from None
            db.execute(
                "INSERT OR REPLACE INTO evidence VALUES (?,?,?,?,?,?,?,?,?,?)",
                (
                    source,
                    item.get("kind", "dictionary"),
                    item["id"],
                    since,
                    item.get("until", since),
                    item["title"],
                    item.get("body", ""),
                    item.get("url") or REGISTRY[source]["url"],
                    details,
                    key,
                ),
            )
            if count % 1000 == 0:
                job.progress(f"Индексация · {count} записей")
        if not count and mode != "window":
            raise Problem("В источнике нет подходящих записей.")
        summary = {
            k: meta.get(k)
            for k in ("source", "checked_at", "date", "bytes", "start", "end", "sha256", "origin", "artifact")
        }
        summary.update(
            records=count,
            total=db.execute("SELECT count(*) FROM evidence WHERE source=?", (source,)).fetchone()[0],
            receipt=key,
        )
        db.execute(
            "INSERT OR REPLACE INTO imports VALUES (?,?,?,?,?,?)",
            (source, start, end, key, meta["checked_at"], count),
        )
        db.execute("INSERT OR REPLACE INTO workspace_status VALUES (?,?)", (source, encode(summary)))
        job.progress(f"Сохранение · {count} записей")
        job.commit(db.commit)
    return summary


def retain(path, target, sha, job):
    """Publish an immutable file in the same home. Never replace an existing release."""
    target.parent.mkdir(exist_ok=True)
    if target.exists():
        if files.hash_file(target, job) != sha:
            raise Problem("По этому имени уже сохранён другой файл. Проверь архив.")
        return
    with TemporaryDirectory(dir=target.parent) as temp:
        staged = Path(temp) / "staged"
        with path.open("rb") as src, staged.open("xb") as out:
            files.copy(src, out, path.stat().st_size, job, "Сохранение")
        if files.hash_file(staged, job) != sha:
            raise Problem("Файл изменился во время копирования.")
        staged.rename(target)


def fda_rows(path, job):
    with ZipFile(path) as z:
        files.zipcheck(z, 512 * MIB, job)
    for row in regulatory_refresh.fda(path.read_bytes(), {"url": FDA}):
        yield dict(
            id=row["event_id"],
            title=row["product"] or row["object_id"],
            kind="decision",
            url=row["source_url"],
            since=row["decision_date"],
            details=row,
        )


def grls_rows(path, job):
    with ZipFile(path) as z:
        parts = z.infolist()
        if len(parts) > 200 or sum(i.file_size for i in parts) > 256 * MIB:
            raise Problem("Слишком большой XLSX.")
        for i in parts:
            if ".." in i.filename or i.flag_bits & 1 or i.file_size > max(1, i.compress_size) * 300:
                raise Problem("Недопустимая структура XLSX.")
    sheet = "Действующий"
    with (
        path.open("rb") as inp,
        closing(grls.load_workbook(inp, read_only=True, data_only=True, keep_links=False)) as wb,
    ):
        if sheet not in wb:
            raise Problem("Не найден лист ГРЛС «Действующий».")
        ws = wb[sheet]
        if (ws.max_column or 0) > 256 or (ws.max_row or 0) > 1_000_000:
            raise Problem("Недопустимые размеры листа ГРЛС.")
        rows = enumerate(ws.values, 1)
        first = list(islice(rows, 20))
        for n, row in first:
            cols = grls.find_columns([(n, row)])
            if cols:
                break
        else:
            if files.hash_file(path,job) != "eb38a34fda499636a1c40c24ee74e406743be6e9203358e4ba352378aa1ccc65":
                raise Problem("Не распознаны обязательные колонки ГРЛС.")
            cols=grls.PINNED_COLUMNS
            n=3
        for index, row in chain(first[n:], rows):
            fields = {k: grls.value_at(row, i) for k, i in cols.items()}
            if not fields.get("certificate") or not fields.get("trade_name"):
                continue
            yield dict(
                id=f"{sheet}:{index}",
                title=fields["trade_name"],
                kind="registration",
                url=grls.PORTAL,
                details=dict(sheet=sheet, row=index, **fields),
            )


def guideline_index(store, job, path=None):
    job.progress("Проверка закреплённого индекса рекомендаций РФ")
    from .network import Network
    raw = path.read_bytes() if path else Network(store,True,job).read(
        guidelines.CSV,lambda b,m:guidelines.parse(b),ttl=365*86400)[0]
    data, cols, sha, _ = guidelines.parse(raw)

    def rows():
        for record in data:
            ident = record[cols["identity"]]
            url = record.get(cols["source_url"]) or ""
            yield dict(
                id=ident,
                title=record[cols["title"]] or ident,
                kind="guideline_metadata",
                url=url if guidelines.official(url) else guidelines.DATASET,
                details=record,
            )

    return publish(
        store,
        "guideline_metadata",
        rows(),
        job,
        dict(date=guidelines.SNAPSHOT, origin=guidelines.CSV, bytes=len(raw), sha256=sha, documents=[]),
        mode="replace",
    )


def ingest_file(store, source, path, job, stamp, origin):
    size = path.stat().st_size
    limit = {
        "aact": 6 * GIB,
        "ncit": 128 * MIB,
        "fda": 64 * MIB,
        "unii": 128 * MIB,
        "guideline_metadata": 5 * MIB,
        "grls": 64 * MIB,
    }.get(source, 2 * GIB)
    if size > limit:
        raise Problem("Превышен размер файла для выбранного источника.")
    store.space(max(size, RESERVE.get(source, 64 * MIB)))
    sha = files.hash_file(path, job)
    if source == "aact":
        meta = files.aact(path, sha, stamp, job)
        name = meta["date"].replace("-", "") + "_flat.zip"
        target = store.home / "aact" / name
        retain(path, target, sha, job)
        meta.update(checked_at=now(), origin=origin)
        job.commit(lambda: regulatory_refresh.atomic(target.with_suffix(".zip.json"), meta))
        return dict(meta, bytes=size, records=meta.get("studies"))
    meta = dict(sha256=sha, bytes=size, date=stamp, origin=origin, documents=[])
    if source == "unii":
        if not stamp:
            raise Problem("Укажи дату выпуска на сайте FDA.")
        with ZipFile(path) as z:
            files.zipcheck(z, 512 * MIB, job)
            members = [i for i in z.namelist() if re.fullmatch("UNII_(Names|Records)_.*[.]txt", i)]
            if len(members) != 1:
                raise Problem("Нужны два отдельных архива FDA, UNIIs и UNII_Data.")
            prefix = "UNIIs" if members[0].startswith("UNII_Names") else "UNII_Data"
            if stamp == UNII_RELEASE and sha != UNII_PINS[prefix]:
                raise Problem("Не совпала контрольная сумма архива FDA.")
            marker = members[0].split("_")[-1].split(".")[0]
            dt = Day.fromisoformat(stamp)
            month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()[dt.month - 1]
            if marker.lstrip("0").lower() != f"{dt.day}{month}{dt.year}".lower():
                raise Problem("Дата внутренней таблицы FDA не совпала с указанной.")
            if z.testzip():
                raise Problem("Повреждённый ZIP.")
        cache = store.home / "ingest-cache"
        name = prefix + "_" + stamp.replace("-", "") + ".zip"
        retain(path, cache / name, sha, job)
        if all(
            (cache / (k + "_" + stamp.replace("-", "") + ".zip")).exists() for k in ("UNIIs", "UNII_Data")
        ):
            return unii(store, job, manual=stamp)
        return dict(
            source=source,
            bytes=size,
            sha256=sha,
            message="Файл в кеше. Для сборки нужен второй архив FDA того же выпуска.",
        )
    if source == "grls":
        if not stamp:
            raise Problem("Укажи дату выгрузки ГРЛС.")
        if Day.fromisoformat(stamp) > Day.today():
            raise Problem("Дата выгрузки ГРЛС не может быть в будущем.")
        if sha=="eb38a34fda499636a1c40c24ee74e406743be6e9203358e4ba352378aa1ccc65" and stamp!="2026-11-26":
            raise Problem("Эта выгрузка ГРЛС датирована 26.11.2026.")
        from .grls_archive import archive_rows, STATUS
        with ZipFile(path) as z:
            is_workbook = "[Content_Types].xml" in z.namelist()
        if is_workbook:
            meta["grls_scope"] = "active_sheet_only"
            return publish(store, source, grls_rows(path, job), job, meta, mode="replace")
        meta["grls_scope"] = "four_status_archive"
        meta["grls_statuses"] = list(STATUS.values())
        return publish(store, source, archive_rows(path, stamp), job, meta, mode="replace")
    if source == "guideline_metadata":
        return guideline_index(store, job, path)
    if source == "ncit":
        name = f"ncit-{sha}.zip"
        retain(path, store.home / "dictionaries" / name, sha, job)
        meta["artifact"] = name
        return publish(store, source, files.ncit_rows(path, job), job, meta, mode="replace")
    if source == "fda":
        return publish(store, source, fda_rows(path, job), job, meta, mode="replace")
    with TemporaryDirectory(dir=store.home) as temp:
        raw = files.unpack(path, Path(temp), job)
        if source in {"who", "umin", "cde"}:
            rows = files.registry_rows(source, raw, stamp)
        else:
            rows = files.metadata_rows(raw, stamp)
        return publish(store, source, rows, job, meta, mode="replace" if origin == UMIN else "merge")


def upload(store, source, path, job, date=None, document=None):
    """Caller must check user's consent before receiving the raw upload."""
    operation(source, "import")
    from .library_files import import_data
    extra=import_data(store,source,Path(path),date,document,job)
    if extra is not None:
        return extra
    return ingest_file(
        store, source, Path(path), job, files.day(date) if date else None, "user_supplied_unverified"
    )


def unii(store, job, manual=None):
    store.space(RESERVE["unii"])
    stamp = manual or UNII_RELEASE
    with TemporaryDirectory(dir=store.home) as temp:
        paths, refs = [], []
        for prefix in ("UNIIs", "UNII_Data"):
            name = prefix + "_" + stamp.replace("-", "") + ".zip"
            url = f"{UNII}/{stamp}/{name}"
            if manual:
                path = store.home / "ingest-cache" / name
            else:
                file = files.download(store, url, job, 128 * MIB)
                path = Path(temp) / name
                file.replace(path)
            with ZipFile(path) as z:
                files.zipcheck(z, 512 * MIB, job)
            paths.append(path)
            refs.append(dict(url=url, sha256=files.hash_file(path, job), bytes=path.stat().st_size))
            if stamp == UNII_RELEASE and refs[-1]["sha256"] != UNII_PINS[prefix]:
                raise Problem("Не совпала контрольная сумма выпуска FDA.")
        job.progress("UNII · построение отдельного словаря и индекса синонимов")
        dbfile = Path(temp) / "unii.sqlite"
        unii_dictionary.build(*paths, None, dbfile)
        sha = files.hash_file(dbfile, job)
        name = f"unii-{sha}.sqlite"
        target = store.home / "dictionaries" / name
        retain(dbfile, target, sha, job)
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            rows = (
                dict(id=r["unii"], title=r["display_name"] or r["unii"], details=dict(r))
                for r in db.execute("SELECT unii, display_name, ncit, pubchem, rxcui, rn FROM substance")
            )
            origin = "user_supplied_unverified" if manual else UNII
            return publish(
                store,
                "unii",
                rows,
                job,
                dict(
                    origin=origin,
                    date=stamp,
                    sha256=sha,
                    artifact=name,
                    inputs=refs,
                    documents=[],
                    bytes=sum(x["bytes"] for x in refs),
                ),
                mode="replace",
            )


# SHA-256 from the release manifest used by the historical MIRA panel.
TARGETS = {
    "clinical_report": "ba0ea48b129182de119f5d676bb1483e6225ba65857a31b7319b65c0e6b8fa25",
    "clinical_indication": "e10ced7ce09495cd3fa6e7cb94e81e083aed78ee399424730d567243b49a38d8",
    "drug_molecule": "be65749aa1dbcc68d0930f8ac18126cec5c2bc2c0f232f11e8530dad4ba0585c",
    "disease": "a89b8b8b89bad168016e6ff8302d2bcc8d9b7f9cbb35c459ef847c36a4f17aed",
}


def open_targets(store, job):
    store.space(RESERVE["open_targets"])
    dest = store.home / "dictionaries" / "open-targets-26.09"
    base = "https://open-targets-public-data-releases.s3.amazonaws.com/platform/26.09/output/"
    rows = []
    for key, sha in TARGETS.items():
        name = key + "/00000000.parquet"
        out = dest / name
        job.progress("Open Targets 26.09 · " + key)
        if not out.exists():
            out.parent.mkdir(parents=True, exist_ok=True)
            src = files.download(store, base + name, job, 100 * MIB)
            if files.hash_file(src, job) != sha:
                raise Problem("Не совпала контрольная сумма выпуска Open Targets.")
            src.rename(out)
        elif files.hash_file(out, job) != sha:
            raise Problem("Локальный файл Open Targets повреждён.")
        rows.append(
            dict(
                id=name,
                title=key,
                kind="source_file",
                url=base + name,
                details=dict(path=name, sha256=sha, size=out.stat().st_size),
            )
        )
    meta = dict(
        artifact=dest.name,
        bytes=sum(r["details"]["size"] for r in rows),
        documents=[],
        origin=base,
        release="26.09",
        datasets={r["title"]: [r["details"]] for r in rows},
    )
    regulatory_refresh.atomic(dest / "manifest.json", meta)
    return publish(store, "open_targets", rows, job, meta, mode="replace")


def window(store, source, start, end, job):
    from .network import retry
    start, end = files.day(start), files.day(end)
    if not 0 <= (Day.fromisoformat(end) - Day.fromisoformat(start)).days < 366:
        raise Problem("Выбери период от 1 до 366 дней.")
    dest = folder(store)
    dest.mkdir(exist_ok=True)
    store.space(RESERVE.get(source, 512 * MIB))
    job.progress(f"{REGISTRY[source]['name']} · загрузка метаданных")
    if source == "pmda":
        rows, meta = retry(lambda:pmda_library.collect_pmda(dest,start,end,attachments_enabled=False),job.progress,"PMDA · метаданные")
    else:
        rows, meta = [], dict(documents=[], query=evidence.PHASE_QUERY)
        for a, b in evidence.periods(start, end):
            job.progress(f"Europe PMC · {a} – {b} · обработано {len(rows)} публикаций")
            items, pages = retry(lambda:evidence.article_pages(dest,a,b),job.progress,"Europe PMC · "+str(a))
            rows.extend(items)
            meta["documents"].extend(pages)
    size = sum(
        (dest / "blobs" / d["sha256"][:2] / (d["sha256"] + "." + d["format"])).stat().st_size
        for d in meta["documents"]
    )
    meta.update(origin=REGISTRY[source]["url"], start=start, end=end, bytes=size)
    return publish(store, source, rows, job, meta, mode="window")


def run(store, request, job):
    source, op = request.source, request.operation
    operation(source, op)
    if not request.consent:
        raise Problem("Сначала ознакомься с условиями поставщика и подтверди согласие.")
    if op == "probe":
        job.progress("Проверка доступности официального адреса")
        url = PROBES.get(source, REGISTRY[source]["url"])
        with files.connect(url) as r:
            if r.status != 200 or not r.read(1):
                raise Problem("Источник не вернул доступную страницу.")
        return dict(
            source=source,
            checked_at=now(),
            url=url,
            message="Адрес доступен. Это не проверка прав доступа, полноты данных или наличия выгрузки.",
        )
    if op == "import":
        raise Problem("Для импорта выбери файл.")
    if source == "krug_dobra":
        from .library_files import access_sync
        return access_sync(store,job)
    if source in ("pmda", "europe_pmc"):
        return window(store, source, request.start, request.end, job)
    if source == "unii":
        return unii(store, job)
    if source == "open_targets":
        return open_targets(store, job)
    if source == "guideline_metadata":
        return guideline_index(store, job)
    url, limit = {"umin": (UMIN, 512 * MIB), "ncit": (NCIT, 128 * MIB), "fda": (FDA, 64 * MIB)}[source]
    store.space(RESERVE[source])
    path = files.download(store, url, job, limit)
    return ingest_file(store, source, path, job, None, url)

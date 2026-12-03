"""Bounded file transport, dated snapshot checks and native registry adapters."""

from datetime import date
import csv
import gzip
import hashlib
import io
import json
import re
import stat
from urllib.parse import urlsplit, quote
from urllib.request import build_opener, Request, HTTPRedirectHandler
from zipfile import ZipFile

from lxml import etree
from radar.editions import registry_cards as cards
from radar.registries.regulatory_refresh import atomic
from .packages import Problem, ROOT

MIB = 1024**2
GIB = 1024**3
AACT_TABLES = set(
    (
        "studies interventions sponsors design_groups design_group_interventions "
        "intervention_other_names conditions countries designs calculated_values "
        "outcomes outcome_analyses browse_conditions"
    ).split()
)


class SameOrigin(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        umin = (
            req.full_url == "https://upload.umin.ac.jp/ctr_csv/ctr_data_j.csv.gz"
            and newurl == "https://center6.umin.ac.jp/ctr_csv/ctr_data_j.csv.gz"
        )
        # Exact redirect chain used by FDA for its public archives.
        fda = (
            req.full_url.startswith("https://precision.fda.gov/uniisearch/archive/")
            and newurl.startswith("https://kg6boqcpfj.execute-api.us-east-1.amazonaws.com/")
            or req.full_url.startswith("https://kg6boqcpfj.execute-api.us-east-1.amazonaws.com/")
            and newurl.startswith("https://unii-search-archive-production.s3.amazonaws.com/")
        )
        if not (umin or fda) and urlsplit(newurl)[:2] != urlsplit(req.full_url)[:2]:
            raise Problem("Источник перенаправил запрос на другой сервер. Проверь официальный сайт.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def connect(url, **headers):
    return build_opener(SameOrigin()).open(Request(url, headers=headers), timeout=40)


def copy(source, target, limit, job, stage, offset=0):
    total = offset
    while data := source.read(MIB):
        total += len(data)
        if total > limit:
            raise Problem("Файл превышает лимит безопасной обработки.")
        target.write(data)
        job.progress(f"{stage} · {total / MIB:.1f} МиБ")
    return total


def download(store, url, job, limit):
    from .network import retry, reason
    from http.client import HTTPException
    try:
        return retry(lambda: download_once(store,url,job,limit),job.progress,urlsplit(url).hostname)
    except (OSError,HTTPException) as exc:
        raise Problem(urlsplit(url).hostname+" · "+reason(exc)) from None


def download_once(store, url, job, limit):
    """Resume only with a strong validator. Never splice two different releases."""
    cache = store.home / "ingest-cache"
    cache.mkdir(exist_ok=True)
    file = cache / hashlib.sha256(url.encode()).hexdigest()
    receipt = file.with_suffix(".json")
    headers = {}
    if receipt.exists() and file.exists():
        meta = json.loads(receipt.read_bytes())
        offset = file.stat().st_size
        etag = meta.get("etag")
        if 0 < offset < (meta.get("size") or 0) and etag and not etag.startswith("W/"):
            headers = {"If-Range": etag, "Range": f"bytes={offset}-"}
    with connect(url, **headers) as src:
        tag = src.headers.get("ETag")
        if src.status == 206 and headers:
            size = meta["size"]
            if tag != etag or src.headers.get("Content-Range") != f"bytes {offset}-{size - 1}/{size}":
                receipt.unlink()
                raise Problem("Версия загрузки изменилась. Повтори запрос.")
        elif src.status == 200:
            offset = 0
            size = int(src.headers.get("Content-Length") or 0)
        else:
            raise Problem("Неожиданный ответ сервера.")
        if size > limit:
            raise Problem("Файл превышает лимит загрузки.")
        store.space((size or limit) - offset)
        with file.open("ab" if offset else "wb") as out:
            atomic(receipt, dict(url=url, etag=tag, size=size))
            total = copy(src, out, size or limit, job, "Загрузка", offset)
        if not total or size and total != size:
            raise Problem("Не удалось скачать весь файл. Повтори запрос.")
    return file


def hash_file(path, job):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 * MIB):
            h.update(chunk)
            job.progress(f"Проверка SHA-256 · {f.tell() // MIB} МиБ")
    return h.hexdigest()


def day(value):
    try:
        parsed = date.fromisoformat(str(value))
        if parsed.isoformat() != str(value) or parsed > date.today():
            raise ValueError
        return parsed.isoformat()
    except ValueError:
        raise Problem(
            "Укажи настоящую дату снимка в формате ГГГГ-ММ-ДД, не позже сегодняшнего дня."
        ) from None


def zipcheck(z, limit, job):
    items = z.infolist()
    if not 1 <= len(items) <= 128 or sum(i.file_size for i in items) > limit:
        raise Problem("Превышен размер или число файлов ZIP.")
    seen = set()
    for i in items:
        if (
            not re.fullmatch(r"[\w. -]+", i.filename)
            or i.filename in (".", "..")
            or i.filename.lower() in seen
            or i.flag_bits & 1
            or stat.S_ISLNK(i.external_attr >> 16)
            or i.file_size > max(1, i.compress_size) * 300
        ):
            raise Problem("Недопустимый файл или дублирующееся имя в ZIP.")
        seen.add(i.filename.lower())
        job.progress("Проверка структуры ZIP")


def aact(path, sha, supplied, job):
    pins = json.loads((ROOT.parent / "phase_rank" / "archives.json").read_bytes())
    size = path.stat().st_size
    for pin in pins:
        if pin["sha256"] == sha:
            if size != pin["size_bytes"] or supplied and supplied != pin["date"]:
                raise Problem("Имя или дата не соответствуют закреплённому файлу AACT.")
            return dict(pin, verified=True)
    stamp = day(supplied)
    if any(p["date"] == stamp for p in pins):
        raise Problem("SHA-256 отличается от закреплённого архива на эту дату.")
    with ZipFile(path) as z:
        zipcheck(z, 48 * GIB, job)
        if {s + ".txt" for s in AACT_TABLES} - set(z.namelist()):
            raise Problem("Нужна полная выгрузка AACT flat files.")
        verified_bytes = 0
        for member in z.namelist():
            if not re.fullmatch("[a-z_0-9]+[.]txt", member):
                raise Problem("Неизвестный формат AACT.")
            with z.open(member) as stream:
                if member[:-4] in AACT_TABLES and b"nct_id" not in stream.readline(64000).strip().split(b"|"):
                    raise Problem("В таблице AACT отсутствует NCT.")
                while data := stream.read(4 * MIB):
                    verified_bytes += len(data)
                    job.progress(f"Проверка CRC · {verified_bytes // MIB} МиБ")
        with z.open("studies.txt") as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as f:
            dates = ("study_first_posted_date", "last_update_posted_date", "results_first_posted_date")
            rows = csv.DictReader(f, delimiter="|", strict=True)
            if not set(dates).issubset(rows.fieldnames or []):
                raise Problem("Неизвестная схема таблицы исследований AACT.")
            count = 0
            for count, row in enumerate(rows, 1):
                if not re.fullmatch(r"NCT\d{8}", row["nct_id"]) or any(
                    row[k] and day(row[k]) > stamp for k in dates
                ):
                    raise Problem(
                        "В исследованиях AACT есть некорректный NCT или сведения позже даты снимка."
                    )
                if count % 5000 == 0:
                    job.progress(f"Проверка дат · {count} протоколов")
            if not count:
                raise Problem("Пустой архив AACT.")
    return dict(sha256=sha, date=stamp, id=None, size_bytes=size, verified=False, studies=count)


def unpack(path, work, job):
    with path.open("rb") as f:
        packed = f.read(2) == b"\x1f\x8b"
    if not packed:
        return path
    target = work / "raw"
    with gzip.open(path) as src, target.open("xb") as out:
        copy(src, out, 2 * GIB, job, "Распаковка")
    return target


def who(path, snapshot):
    with path.open("rb") as stream:
        yield from who_stream(stream, snapshot)


def who_stream(stream, snapshot):
    for _, el in etree.iterparse(stream, events=("end",), resolve_entities=False, no_network=True):
        if el.getroottree().docinfo.doctype:
            raise Problem("В XML не допускаются определения DTD.")
        if el.tag == "Trial":
            identifier = (el.findtext("TrialID") or "").strip()
            if not identifier:
                raise Problem("Пустой TrialID в XML WHO.")
            fields = [
                cards.who_fields(el, group)
                for group in (cards.WHO_PROTOCOL, cards.WHO_RESULTS, cards.WHO_STRUCTURED)
            ]
            yield cards.card("who", identifier, snapshot, *fields)
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]


def registry_rows(source, path, snapshot):
    iterator = {
        "who": lambda: who(path, snapshot),
        "umin": lambda: cards.umin_samples(path, None, snapshot),
        "cde": lambda: cards.cde_samples(path, None, snapshot),
    }[source]()
    for row in iterator:
        ident = row["study_id"]
        title = next(iter(row["protocol_text"].values()), "")
        # Older UMIN entries can start with C and some contain a numeric suffix.
        if (
            not ident
            or not title
            or source == "umin"
            and not re.fullmatch(r"(UMIN|C)[0-9_]+", ident)
            or source == "cde"
            and not re.fullmatch(r"CTR\d+", ident)
        ):
            raise Problem("В файле реестра отсутствует название или корректный ID.")
        if source == "who":
            url = "https://trialsearch.who.int/Trial2.aspx?TrialID=" + quote(ident, safe="")
        else:
            url = ""
        yield dict(
            id=ident,
            title=title,
            url=url,
            kind="registry",
            since=snapshot or "",
            until=snapshot or "",
            body="",
            details=row,
        )


def ncit_rows(file, job):
    with ZipFile(file) as z:
        zipcheck(z, 512 * MIB, job)
        with z.open("Thesaurus.txt") as raw, io.TextIOWrapper(raw, encoding="utf-8-sig") as f:
            for line in f:
                code, _, _, names, _, _, state, semantic, *_ = line.rstrip("\r\n").split("\t")
                if not re.fullmatch(r"C\d+", code) or not names:
                    raise Problem("Некорректный термин NCIt.")
                yield dict(
                    id=code,
                    title=names.split("|")[0],
                    details=dict(state=state, semantic=semantic, aliases=names.split("|")),
                )


def metadata_rows(path, snapshot):
    """Small portable format for references personally retrieved by the user."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        required = {"id", "title", "date"}
        if set(reader.fieldnames or ()) not in (required, required | {"note"}):
            raise Problem("CSV должен содержать id,title,date и при необходимости note.")
        for row in reader:
            if None in row or not row["title"] or not row["id"]:
                raise Problem("Неверная строка CSV.")
            stamp = day(row["date"]) if row["date"] else snapshot
            yield dict(
                id=row["id"],
                title=row["title"],
                since=stamp or "",
                details=row,
                kind="user_reference",
                body="Личная запись. Не проверена по первоисточнику.",
            )

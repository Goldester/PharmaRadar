"""Personal analytical files. Only the pinned reviewed index carries reviewed status."""

import csv
import hashlib
import io
import json
import re
from urllib.parse import urlsplit

from radar import ru_access, ru_guideline_discovery as ru
from radar.commercial import cohort_evidence
from . import ingest, connections
from .packages import Problem, digest
from .network import Network

COUNTRY = {"ru_guidelines": "RU", "us_guidelines": "US", "minds": "JP", "cma": "CN"}
PINS = {
    "therapy": "bec160bf6b727a93c70bba2d9d9ec2b6c8fe74e03534fdce1743f35de19e111d",
    "cohorts": "afef99f2c8a7804862cc9e3142467e32561a7fc6165fc6c91ac7ca5f513fb485",
}


# Git text line endings can differ between personal checkouts.
def pinned(raw, kind):
    return any(
        hashlib.sha256(x).hexdigest() == PINS[kind]
        for x in (raw, raw.replace(b"\r\n", b"\n"), raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    )


def file(store, row):
    sha = row["details"]["sha"]
    if not re.fullmatch("[a-f0-9]{64}", sha):
        raise Problem("Неверная квитанция файла.")
    path = store.home / "analytical-inputs" / sha
    if digest(path) != sha:
        raise Problem("Повреждён сохранённый аналитический файл.")
    return path


def team_index(store):
    rows = list(connections.records(store, "ru_guidelines", "reviewed_map"))
    if rows:
        raw = file(store, rows[-1]).read_bytes()
        if pinned(raw, "therapy"):
            return json.loads(raw)
    from radar.therapy_map import DATA

    if DATA.is_file() and pinned(DATA.read_bytes(), "therapy"):
        return json.loads(DATA.read_bytes())
    return dict(diseases=[], ambiguities={}, documents=[], rows=[])


def url_ok(url):
    u = urlsplit(url)
    return u.scheme == "https" and u.netloc and not u.username and not u.password


def guideline_rows(raw, country):
    """User transcription with mandatory locator. Never auto-approve."""
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    for r in reader:
        if (
            not all(r.get(x) for x in ("id", "icd10", "title", "url", "edition", "section", "statement"))
            or not re.fullmatch(r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?", r["icd10"])
            or not url_ok(r["url"])
            or r.get("polarity", "") not in ("", "positive", "negative")
            or len(r["id"]) > 180
            or None in r
        ):
            raise Problem("Проверь код МКБ-10, ссылку HTTPS, редакцию, раздел и содержание строки.")
        yield dict(
            id="user:" + r["id"],
            kind="therapy",
            title=r["title"],
            url=r["url"],
            body=r["statement"],
            details={**r, "country": country},
        )


def import_data(store, source, path, stamp, doc, job):
    if source not in {
        *COUNTRY,
        "europe_pmc",
        "eis",
        "krug_dobra",
        "prices",
        "icd10",
        "esnsi",
        "openfda",
        "dailymed",
    }:
        return None
    if path.stat().st_size > 32 * 1024**2:
        # Unrelated bulk formats keep their original ingestion limits.
        if doc:
            raise Problem("Максимальный размер PDF — 32 МиБ.")
        return None
    raw = path.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    meta = dict(sha256=sha, bytes=len(raw), date=stamp, origin="user_supplied", documents=[])
    if source in ("openfda", "dailymed") and raw.lstrip().startswith((b"{", b"<")):
        from .labels import spl, UUID

        data = [spl(raw)] if source == "dailymed" else json.loads(raw)["results"]

        def labels():
            for r in data:
                if not UUID.fullmatch(r.get("set_id", "")) or not r.get("indications_and_usage"):
                    raise Problem("Ожидается инструкция с идентификатором и разделом показаний.")
                yield dict(
                    id=r["id"],
                    title=" / ".join(r["openfda"].get("generic_name") or [r["id"]]),
                    kind="spl",
                    details=r,
                    url="https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + r["set_id"],
                )

        return ingest.publish(store, source, labels(), job, meta)

    def save(kind, title, ident, **fields):
        ingest.retain(path, store.home / "analytical-inputs" / sha, sha, job)
        return ingest.publish(
            store, source, [dict(kind=kind, title=title, id=ident, details=dict(sha=sha, **fields))], job, meta
        )

    if source == "ru_guidelines" and raw.startswith(b"%PDF-"):
        if not re.fullmatch(r"\d+_\d+", doc or ""):
            raise Problem("Для PDF нужен код редакции из индекса рекомендаций, например 290_2.")
        item = next((r for r in connections.records(store, "guideline_metadata") if r["id"] == doc), None)
        if not item:
            raise Problem("Сначала загрузи индекс рекомендаций РФ и проверь код редакции.")
        from .guidelines import read_pages

        pages, cover = read_pages(
            raw,
            dict(
                title=item["title"],
                locator={"code_version": doc},
                matched_codes=ru.ICD.findall(item["details"].get("mkb", "")),
            ),
        )
        if cover["status"] != "found":
            raise Problem("Заголовок PDF не совпал с редакцией. Для сканов нужен OCR титульного листа.")
        return save("guideline_pdf", item["title"], "pdf:" + doc, document=doc, pages=len(pages))
    if source in COUNTRY and b"icd10" in raw.split(b"\n", 1)[0].lower():
        return ingest.publish(store, source, guideline_rows(raw, COUNTRY[source]), job, meta)
    if source == "ru_guidelines" and pinned(raw, "therapy"):
        return save("reviewed_map", "Исходная карта терапии · 4 страны", "reviewed-therapy")
    if source == "krug_dobra" and raw.lstrip().startswith(b"{"):
        data, _ = ru_access.read_index(path)
        if data.get("source_url") != ru_access.URL:
            raise Problem("Неизвестный источник перечня.")
        if stamp and stamp != data["observed_on"]:
            raise Problem("Дата импорта не совпала с датой снимка перечней.")
        meta["date"] = data["observed_on"]
        return save("access_index", "Круг добра · перечни " + data["observed_on"], "access")
    if source == "europe_pmc" and raw.lstrip().startswith(b"{"):
        data = json.loads(raw)
        from radar.commercial import cohort_reference
        if isinstance(data, dict) and data.get("schema") == cohort_reference.SCHEMA:
            try:
                rows, _ = cohort_reference.parse(raw)
            except (ValueError, TypeError, KeyError) as exc:
                raise Problem("Некорректные справочные наблюдения когорт: " + str(exc)) from None
            return save("cohort_reference", "Справочные наблюдения когорт", "cohort-reference",
                        reference_count=len(rows))
        reviewed = pinned(raw, "cohorts")
        if not reviewed and (
            data.get("schema") != cohort_evidence.SCHEMA or not isinstance(data.get("records"), list)
        ):
            raise Problem("Не распознан индекс когорт.")
        return save(
            "published_cohorts" if reviewed else "cohort_input",
            "Индекс когорт",
            "published-cohorts" if reviewed else "cohort-input:" + sha,
        )
    if source == "eis" and raw.lstrip().startswith((b"{", b"[")):
        from radar.commercial.competitors import parse_procurement_snapshot

        parse_procurement_snapshot(path, "проверка")
        return save("procurement", "Выгрузка контрактов · " + (stamp or sha[:8]), sha)
    if source == "prices" and raw.lstrip().startswith(b"<"):
        from .market import import_prices

        return import_prices(store, path, stamp, job)
    if (source == "icd10" and raw.startswith(b"PK")) or (source == "esnsi" and b";" in raw[:400]):
        from radar import icd_reference as icd

        (icd.parse_who if source == "icd10" else icd.parse_ru)(raw)
        return save("icd_reference", "Справочник МКБ-10", source)
    return None


def access_sync(store, job):
    raw, ref = Network(store, True, job).read(ru_access.URL, limit=8_000_000)
    from radar.source_profile import rebuild_access
    data = rebuild_access(raw, ref["retrieved_at"][:10], {"1": 42, "2": 47},
                          parser=ru_access.parse_tables, source_url=ru_access.URL)
    data.update(provenance="public_html", source=ref)
    from tempfile import TemporaryDirectory
    from pathlib import Path

    with TemporaryDirectory(dir=store.home) as tmp:
        file = Path(tmp) / "access.json"
        file.write_text(json.dumps(data), "utf8")
        return import_data(store, "krug_dobra", file, data["observed_on"], "", job)


def catalog_loader(store, net):
    records = list(connections.records(store, "guideline_metadata", "guideline_metadata"))
    if records:
        # Read even legacy installs that retained only the parsed rows.
        info = connections.status(store, "guideline_metadata")
        if info.get("sha256") != ru.SHA or len(records) != 1233:
            raise ValueError("Неверная версия индекса рекомендаций.")
        entries = [r["details"] for r in records]
        columns = list(entries[0])
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=columns)
        writer.writeheader()
        writer.writerows(entries)
        _, mapping, _, keys = ru.parse(buf.getvalue().encode(), verify=False)
        net.note(
            "ru_index",
            dict(url=ru.CSV, status="library", receipt=info["receipt"], sha256=ru.SHA, records=len(entries)),
        )
        return (entries, mapping, ru.SHA, keys), ru.CSV
    raw, _ = net.read(ru.CSV, lambda b, m: ru.parse(b), ttl=365 * 86400)
    return ru.parse(raw), ru.CSV

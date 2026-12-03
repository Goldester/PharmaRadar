"""Collect and search dated PMDA and worldwide Europe PMC evidence in the local workspace."""
import argparse
import calendar
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timezone
import gzip
import hashlib
from http.client import IncompleteRead
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from radar.registries.regulatory_refresh import atomic

ROOT = Path(__file__).resolve().parents[2]
DEFAULT = ROOT / ".radar" / "source-library"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
PHASE_QUERY = ('(PUB_TYPE:"Clinical Trial, Phase I" OR PUB_TYPE:"Clinical Trial, Phase II" '
               'OR TITLE_ABS:"first-in-human" OR ' +
               " OR ".join(f'TITLE:"phase {phase}"' for phase in
                           ("1", "2", "I", "II", "Ia", "Ib", "IIa", "IIb")) + ")")
SCHEMA = """
CREATE TABLE IF NOT EXISTS evidence(
 source TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, since TEXT NOT NULL,
 until TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL,
 details TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY(source,id));
CREATE INDEX IF NOT EXISTS evidence_dates ON evidence(source,since,until);
CREATE TABLE IF NOT EXISTS imports(
 source TEXT NOT NULL, since TEXT NOT NULL, until TEXT NOT NULL, receipt TEXT NOT NULL,
 observed TEXT NOT NULL, records INTEGER NOT NULL, PRIMARY KEY(source,since,until));
"""


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def write_blob(folder, raw, suffix):
    key = digest(raw)
    path = folder / "blobs" / key[:2] / (key + suffix)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and digest(path.read_bytes()) == key:
        return key
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(raw)
        except BaseException:
            f.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return key


def get(url, *, headers=None):
    request = Request(url, headers={"User-Agent": "ATMG-PharmaRadar/1.0", "Accept-Encoding": "gzip",
                                    **(headers or {})})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=60) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding", "").lower() == "gzip":
                    raw = gzip.decompress(raw)
                return raw, response.headers
        except HTTPError as exc:
            if exc.code not in (408, 429, 500, 502, 503, 504) or attempt == 4:
                raise
            retry = exc.headers.get("Retry-After", "")
        except (OSError, EOFError, IncompleteRead):
            if attempt == 4:
                raise
            retry = ""
        time.sleep(int(retry) if retry.isdigit() else 2 ** attempt)


def article(row):
    source, identifier = row["source"], row["id"]
    key = f"{source}/{identifier}"
    published = date.fromisoformat(row["firstPublicationDate"]).isoformat()
    details = {k: row[k] for k in ("doi", "pmid", "pmcid", "authorString", "license",
                                    "firstIndexDate", "pubTypeList") if row.get(k)}
    details["external_id"] = key
    from lxml import html
    abstract = row.get("abstractText") or ""
    if "<" in abstract and ">" in abstract:
        # EPMC embeds JATS/HTML formatting in abstracts. Keep only readable text.
        abstract = " ".join(html.fragment_fromstring(abstract, create_parent="div").itertext())
    return dict(id=key, kind="article", since=published, until=published, title=row.get("title") or key,
                body=abstract, url=f"https://europepmc.org/article/{key}", details=details)


def cached_page(folder, uri):
    today = datetime.now(timezone.utc).date().isoformat()
    cache = folder / "epmc-pages" / today / (digest(uri.encode()) + ".json")
    if cache.is_file():
        meta = json.loads(cache.read_text("utf-8"))
        key = meta["sha256"]
        blob = folder / "blobs" / key[:2] / (key + ".json.gz")
        if meta["url"] == uri and blob.is_file():
            packed = blob.read_bytes()
            if digest(packed) == key:
                return json.loads(gzip.decompress(packed)), key
    raw, _ = get(uri)
    page = json.loads(raw)
    key = write_blob(folder, gzip.compress(raw, compresslevel=5, mtime=0), ".json.gz")
    atomic(cache, dict(url=uri, sha256=key))
    return page, key


class IncompletePage(ValueError):
    def __init__(self, expected, found):
        self.expected = expected
        super().__init__(f"Incomplete Europe PMC response: {found}/{expected}")


def read_pages(folder, start, end):
    query = f"{PHASE_QUERY} AND FIRST_PDATE:[{start} TO {end}]"
    token = "*"
    tokens, seen, pages, articles = set(), set(), [], []
    expected = None
    while True:
        if token in tokens:
            raise ValueError("Europe PMC repeated a cursor")
        tokens.add(token)
        uri = EPMC + "?" + urlencode(dict(query=query, format="json", resultType="core",
                                          pageSize=500, cursorMark=token))
        page, sha = cached_page(folder, uri)
        if expected is None:
            expected = int(page["hitCount"])
        elif expected != int(page["hitCount"]):
            raise ValueError("Europe PMC count changed during pagination; repeat collection")
        listings = page["resultList"]["result"]
        for item in listings:
            doc = article(item)
            if doc["id"] in seen or not start <= doc["since"] <= end:
                raise ValueError("Duplicate or out-of-period Europe PMC record: " + doc["id"])
            seen.add(doc["id"])
            articles.append(doc)
        pages.append(dict(url=uri, sha256=sha, format="json.gz", count=len(listings)))
        if len(seen) == expected:
            return articles, pages
        token = page.get("nextCursorMark")
        if not token or not listings or len(seen) > expected:
            raise IncompletePage(expected,len(seen))


def article_pages(folder, start, end):
    try:
        return read_pages(folder, start, end)
    except IncompletePage as exc:
        if start == end:
            raise
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        mid = date.fromordinal((first.toordinal() + last.toordinal()) // 2)
        left, lp = article_pages(folder, start, mid.isoformat())
        right, rp = article_pages(folder, date.fromordinal(mid.toordinal() + 1).isoformat(), end)
        if len(left) + len(right) != exc.expected:
            raise ValueError(f"Europe PMC counts disagree for {start} through {end}") from exc
        return left + right, lp + rp


def periods(start, end):
    # Small, disjoint windows bound retries and avoid deep-pagination drift.
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    while first <= last:
        stop_month = ((first.month - 1) // 3 + 1) * 3
        stop = min(last, date(first.year, stop_month, calendar.monthrange(first.year, stop_month)[1]))
        yield first.isoformat(), stop.isoformat()
        first = date.fromordinal(stop.toordinal() + 1)


def collect_articles(folder, start, end):
    rows, pages = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(article_pages, folder, a, b) for a, b in periods(start, end)]
        for job in jobs:
            items, evidence = job.result()
            rows.extend(items)
            pages.extend(evidence)
    return rows, dict(query=PHASE_QUERY, geography="world", documents=pages)


def sync(folder, source, start, end):
    start, end = date.fromisoformat(start).isoformat(), date.fromisoformat(end).isoformat()
    if start > end:
        raise ValueError("Start date follows end date")
    folder.mkdir(parents=True, exist_ok=True)
    observed = datetime.now(timezone.utc).isoformat()
    if source == "pmda":
        from radar.registries.pmda_library import collect_pmda
        rows, provenance = collect_pmda(folder, start, end)
    elif source == "europepmc":
        rows, provenance = collect_articles(folder, start, end)
    else:
        raise ValueError(source)
    receipt = dict(source=source, start=start, through=end, retrieved_at=observed,
                   count=len(rows), **provenance)
    receipt_hash = write_blob(folder, json.dumps(receipt, sort_keys=True, ensure_ascii=False).encode(), ".json")
    with closing(sqlite3.connect(folder / "index.sqlite", timeout=60)) as db:
        db.executescript(SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE")
            newer = db.execute("SELECT 1 FROM imports WHERE source=? AND since<=? AND until>=? "
                               "AND observed>? LIMIT 1", (source, end, start, observed)).fetchone()
            if newer:
                raise ValueError("A newer overlapping snapshot is already indexed; retry")
            # Normalized IDs, coverage and ranks belong to the exact imported snapshot.
            for table in ("source_rank","source_normalization","source_mention","source_molecule"):
                db.execute("DROP TABLE IF EXISTS " + table)
            db.execute("DELETE FROM evidence WHERE source=? AND since<=? AND until>=?", (source, end, start))
            db.executemany("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?,?) "
                           "ON CONFLICT(source,id) DO UPDATE SET kind=excluded.kind,since=excluded.since,"
                           "until=excluded.until,title=excluded.title,body=excluded.body,url=excluded.url,"
                           "details=excluded.details,receipt=excluded.receipt",
                           ((source, r["kind"], r["id"], r["since"], r["until"], r["title"], r["body"],
                             r["url"], json.dumps(r["details"], ensure_ascii=False), receipt_hash) for r in rows))
            db.execute("INSERT OR REPLACE INTO imports VALUES(?,?,?,?,?,?)",
                       (source, start, end, receipt_hash, observed, len(rows)))
    return receipt_hash, receipt


def search(folder, query="", source="", start="", end="", offset=0, limit=30):
    path = folder / "index.sqlite"
    if not path.is_file():
        return [], 0
    filters, params = [], []
    for condition, value in [("source=?", source), ("until>=?", start), ("since<=?", end)]:
        if value:
            filters.append(condition)
            params.append(value)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        if query.strip():
            term = query.strip()
            if not term.isascii():
                db.create_function("lower", 1, lambda s: str(s or "").casefold(), deterministic=True)
            condition = "instr(lower(title || ' ' || body || ' ' || id || ' ' || details),lower(?))>0"
            params.append(term)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='source_normalization'").fetchone():
                condition += """ OR (source,id) IN (SELECT h.source,h.record FROM source_mention h
                    JOIN source_molecule m ON h.id=m.id WHERE h.status IN ('existing','new')
                    AND (m.id=? OR lower(m.display)=lower(?) OR h.label=lower(?)))"""
                params.extend((term,term,term))
            filters.append("("+condition+")")
        where = " WHERE " + " AND ".join(filters) if filters else ""
        count = db.execute("SELECT count(*) FROM evidence" + where, params).fetchone()[0]
        rows = db.execute("SELECT * FROM evidence" + where +
                          " ORDER BY since DESC,source,id LIMIT ? OFFSET ?", [*params, limit, offset])
        return [dict(r, details=json.loads(r["details"])) for r in rows], count


def import_status(folder):
    path = folder / "index.sqlite"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM imports ORDER BY observed DESC")]


def verify(folder):
    """Verify the locally published receipts and their source files without using the network."""
    path = folder / "index.sqlite"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        receipts = [r[0] for r in db.execute("SELECT receipt FROM imports UNION SELECT receipt FROM evidence")]
    if not receipts:
        raise ValueError("No published source imports")
    checked = set()
    for key in receipts:
        raw = (folder / "blobs" / key[:2] / (key + ".json")).read_bytes()
        if digest(raw) != key:
            raise ValueError("Corrupt receipt " + key)
        receipt = json.loads(raw)
        assets = [(d["sha256"], d["format"]) for d in receipt["documents"]]
        assets.extend((sha, "pdf") for sha in receipt.get("pdf_files", {}).values())
        for sha, ext in assets:
            if (sha, ext) in checked:
                continue
            if digest((folder / "blobs" / sha[:2] / f"{sha}.{ext}").read_bytes()) != sha:
                raise ValueError("Corrupt source blob " + sha)
            checked.add((sha, ext))
    return len(receipts), len(checked)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--library", type=Path, default=DEFAULT)
    p.add_argument("--source", choices=("pmda", "europepmc", "both"), default="both")
    p.add_argument("--verify", action="store_true", help="Verify local source snapshots without network access")
    p.add_argument("--from", dest="start")
    p.add_argument("--through")
    args = p.parse_args()
    if args.verify:
        print("Verified receipts and source files:", *verify(args.library))
        return
    if not args.start or not args.through:
        p.error("collection requires --from and --through")
    for source in (("europepmc", "pmda") if args.source == "both" else (args.source,)):
        key, receipt = sync(args.library, source, args.start, args.through)
        print(f"{source}: {receipt['count']} records; receipt {key}", flush=True)
        if receipt.get("unavailable"):
            print(f"Unavailable PMDA documents: {len(receipt['unavailable'])}; details in receipt", flush=True)


if __name__ == "__main__":
    main()

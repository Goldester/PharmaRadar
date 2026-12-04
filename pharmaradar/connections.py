"""Join personal evidence to the active dated catalog. Mentions never establish identity."""

from collections import defaultdict
from contextlib import closing
from functools import lru_cache
import hashlib
import json
import re
import sqlite3

from radar.catalog.registry_synonyms import reusable
from radar.catalog.molecule_normalization import normalize
from radar.commercial.identity_resolution import key, transliterate
from . import catalog, ingest


def internal(text):
    return bool(re.search(r"\b(?:M|ct)-[a-f0-9]{16,}\b", text, re.I))


@lru_cache(maxsize=2)
def owners(folder):
    table = defaultdict(set)
    if folder:
        with catalog.read(folder) as db:
            for mid, display, raw in db.execute("SELECT id,display,identity_data FROM molecule"):
                card = json.loads(raw)
                for alias in (mid, display, *card.get("aliases", {}), *card.get("external_ids", {})):
                    if alias and len(alias) <= 200:
                        table[key(alias)].add(mid)
                        if re.fullmatch(r"[a-z0-9 -]+", key(alias)) and any(c.isdigit() for c in alias):
                            table[normalize(alias)].add(mid)
    return dict(table)


def find(folder, name):
    lookup = owners(folder)
    return sorted(lookup.get(key(name), ()) or lookup.get(normalize(name), ()))


def status(store, source):
    return next((s["last"] for s in ingest.sources(store) if s["id"] == source), None) or {}


def records(store, source=None, kind=None):
    path = ingest.folder(store) / "index.sqlite"
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            query = "SELECT * FROM evidence WHERE 1"
            args = []
            for column, value in (("source", source), ("kind", kind)):
                if value is not None:
                    query += " AND " + column + "=?"
                    args.append(value)
            for r in db.execute(query, args):
                yield dict(r, details=json.loads(r["details"]))


def ru_keys(name):
    t = transliterate(name)
    # Used for candidate retrieval only. Never establish identity through transliteration.
    return {t, t + "e"}


@lru_cache(maxsize=2)
def _grls(home, receipt):
    from types import SimpleNamespace

    products = []
    by_name = defaultdict(set)
    for r in records(SimpleNamespace(home=home), "grls", "registration"):
        x = r["details"]
        product = dict(
            registration=x["certificate"],
            registered=x.get("registration_date"),
            stated_expiry=x.get("expiry_date"),
            cancellation=x.get("cancellation_date"),
            archive_member=x.get("archive_member"),
            workbook_tab=x.get("workbook_tab"),
            workbook_sha256=x.get("workbook_sha256"),
            registration_status=x.get("registration_status"),
            holder=x.get("holder"),
            country=x.get("holder_country"),
            forms=x.get("forms"),
            product=x["trade_name"],
            inn=x.get("inn") or "",
            status=x["sheet"],
            source_row=x["row"],
            snapshot_date=r["since"],
            receipt=r["receipt"],
        )
        for term in {key(product["inn"]), key(product["product"]), *ru_keys(product["inn"])}:
            if term:
                by_name[term].add(len(products))
        products.append(product)
    return products, by_name


def grls_adapter(store):
    meta = status(store, "grls")
    rows, idx = _grls(store.home, meta.get("receipt"))
    valid = bool(meta and rows and meta.get("date") and meta.get("receipt") and all(
        r["receipt"] == meta["receipt"] and r["snapshot_date"] == meta["date"] for r in rows
    ))

    from .grls_archive import NAMES
    counts = {label: sum(r["status"] == label for r in rows) for label in NAMES}
    valid = valid and all(r["status"] in NAMES for r in rows) and bool(counts["Действующий"])

    def search(name, *unused, identity_lookup=False):
        wanted = key(name)
        matched = [
            rows[i] for i in sorted(idx.get(wanted, ())) if valid and (identity_lookup or key(rows[i]["inn"]) == wanted)
        ]
        # Preserve the original active-only contract for identity and competitor/price engines.
        items = [r for r in matched if r["status"] == "Действующий"]
        status_items = [r for r in matched if key(r["inn"]) == wanted]
        return dict(
            status="snapshot_parsed" if valid else "needs_manual_review" if meta else "not_installed",
            origin=meta.get("origin"),
            imported_at=meta.get("checked_at"),
            as_of=meta.get("date"),
            sha256=meta.get("sha256"),
            receipt=meta.get("receipt"),
            source_url=ingest.grls.PORTAL,
            products=items,
            status_products=status_items,
            coverage=dict(rows_scanned=counts["Действующий"], status_rows_scanned=len(rows),
                          status_counts={label: count for label, count in counts.items() if count}),
            limitation="Проверены только импортированные статусы. Текущая регистрация и показания требуют проверки.",
        )

    return search


def links_for(folder, name):
    ids = find(folder, name)
    basis = "catalog_name"
    if not ids and re.search("[а-яё]", name, re.I):
        ids = sorted({i for s in ru_keys(name) for i in find(folder, s)})
        basis = "transliteration_candidate"
    return dict(name=name, molecule_id=ids[0] if len(ids) == 1 else None, candidates=ids, basis=basis)


@lru_cache(maxsize=2)
def _search_terms(folder):
    return {
        k: next(iter(v))
        for k, v in owners(folder).items()
        if len(v) == 1 and len(k) >= 4 and (reusable(k) or internal(k) or k.startswith("chembl"))
    }


def matches(row, terms):
    d = row["details"]
    raw = [row["title"], row["id"]]
    if row["kind"] == "dictionary":
        raw.extend(d.get("aliases", []))
    elif row["kind"] == "registration":
        raw.append(d.get("inn") or "")
    else:
        raw.extend([row["body"], json.dumps(d, ensure_ascii=False)])
    hits = {}
    for s in raw:
        k = key(s)
        if k in terms:
            hits[terms[k]] = (k, "name")
        elif row["kind"] not in ("dictionary", "registration"):
            # Also recognize a Latin development code beside CJK characters.
            words = list(re.finditer(r"[а-яёa-z0-9]+(?:-[а-яёa-z0-9]+)*", k))
            for i, part in enumerate(words):
                for j in range(min(i + 3, len(words)) - 1, i - 1, -1):
                    word = k[part.start() : words[j].end()]
                    alias = word if word in terms else (normalize(word) if j == i and "-" in word else "")
                    if alias in terms:
                        hits[terms[alias]] = (word, "mention")
                        break
    if d.get("inn") and not hits:
        possible = {terms[k] for k in ru_keys(d["inn"]) if k in terms}
        if len(possible) == 1:
            hits[possible.pop()] = (d["inn"], "transliteration_candidate")
    return hits


def series(store):
    folder = store.active()
    return folder.name if folder else ""


def index(store, emit):
    folder = store.active()
    path = ingest.folder(store) / "catalog_links.sqlite"
    if not folder or not path.parent.exists():
        return None
    with closing(sqlite3.connect(path, timeout=30)) as db, db, catalog.read(folder) as clinical:
        db.executescript(
            "CREATE TABLE IF NOT EXISTS version(source TEXT PRIMARY KEY,ref TEXT,matched INTEGER);"
            "CREATE TABLE IF NOT EXISTS links(source TEXT,id TEXT,molecule TEXT,alias TEXT,basis TEXT);"
            "CREATE INDEX IF NOT EXISTS by_id ON links(molecule)"
        )
        for s in ingest.sources(store):
            source = s["id"]
            if not s["last"] or not s["last"].get("receipt"):
                continue
            ref = "2|" + folder.name + "|" + s["last"]["receipt"]
            if db.execute("SELECT 1 FROM version WHERE source=? AND ref=?", (source, ref)).fetchone():
                continue
            db.execute("DELETE FROM links WHERE source=?", (source,))
            names = _search_terms(folder)
            count = 0
            for i, r in enumerate(records(store, source)):
                linked = matches(r, names)
                if r["kind"] in {"published_cohorts", "reviewed_map", "access_index", "cohort_input"}:
                    from .library_files import file

                    data = json.loads(file(store, r).read_bytes())
                    for obj in data.get("records", data.get("rows", [])):
                        for term in (
                            obj.get("inn_terms") or obj.get("inns") or [obj.get("inn") or obj.get("name")]
                        ):
                            if isinstance(term, str) and term:
                                found = links_for(folder, term)
                                if found["molecule_id"]:
                                    linked[found["molecule_id"]] = (term, found["basis"])
                if r["kind"] not in ("dictionary", "registration"):
                    for nct in set(
                        re.findall(
                            r"\bNCT\d{8}\b",
                            r["id"] + " " + r["title"] + " " + r["body"] + " " + json.dumps(r["details"]),
                        )
                    ):
                        for (mid,) in clinical.execute("SELECT molecule FROM link WHERE study=?", (nct,)):
                            linked.setdefault(mid, (nct, "trial_mention_not_drug_attribution"))
                if linked:
                    count += 1
                    db.executemany(
                        "INSERT INTO links VALUES(?,?,?,?,?)",
                        ((source, r["id"], mid, *v) for mid, v in linked.items()),
                    )
                if i % 10000 == 0:
                    emit(f"Библиотека · {source} · {i:,} из {s['last']['total']:,}")
            db.execute("INSERT OR REPLACE INTO version VALUES(?,?,?)", (source, ref, count))
    return path


def coverage(store, job):
    file = index(store, job.progress)
    counts = {}
    if file:
        with closing(sqlite3.connect(file)) as db:
            counts = dict(db.execute("SELECT source,matched FROM version"))
    return dict(
        catalog=series(store),
        sources=[
            dict(
                name=s["id"],
                total=s["last"]["total"],
                linked=counts.get(s["id"]),
                remaining=s["last"]["total"] - counts[s["id"]] if s["id"] in counts else None,
            )
            for s in ingest.sources(store)
            if (s.get("last") or {}).get("receipt")
        ],
    )


def related(store, mid, emit):
    file = index(store, emit) if mid else None
    rows = []
    if file:
        with closing(sqlite3.connect(file, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("ATTACH ? AS library", ((file.parent / "index.sqlite").as_uri() + "?mode=ro",))
            for r in db.execute(
                "SELECT e.source,e.id,e.url,e.title,e.since,e.receipt,l.alias,l.basis "
                "FROM links l JOIN library.evidence e ON e.source=l.source AND e.id=l.id "
                "WHERE l.molecule=? ORDER BY e.source,e.since DESC",
                (mid,),
            ):
                rows.append(dict(r))
    return dict(catalog=series(store), molecule_id=mid, count=len(rows), rows=rows)


def fingerprint(store, sources):
    ids = [(s["id"], (s["last"] or {}).get("receipt")) for s in ingest.sources(store) if s["id"] in sources]
    return hashlib.sha256(json.dumps([ids, series(store)]).encode()).hexdigest()

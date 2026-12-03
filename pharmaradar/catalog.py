"""Indexed, immutable projections. All ranking values originate in dated releases."""

import csv
import io
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = "pharmaradar.workspace.v1"


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def create(path):
    db = sqlite3.connect(path)
    db.executescript("""
        PRAGMA user_version=1;
        CREATE TABLE model(id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE molecule(id TEXT PRIMARY KEY, display TEXT, phase REAL, trials INTEGER,
          sponsors TEXT, conditions TEXT, identity_data TEXT, search TEXT);
        CREATE TABLE score(model TEXT, rank INTEGER, molecule TEXT, display TEXT, score REAL,
          PRIMARY KEY(model,rank), UNIQUE(model,molecule));
        CREATE TABLE study(id TEXT PRIMARY KEY, posted TEXT, phase TEXT, sponsor TEXT,
          conditions TEXT, search TEXT, data TEXT);
        CREATE INDEX posted ON study(posted DESC,id);
        CREATE TABLE link(molecule TEXT, study TEXT, evidence TEXT, PRIMARY KEY(molecule,study));
        CREATE INDEX by_study ON link(study);
    """)
    return db


def insert_study(db, row):
    text = [row["nct_id"], row["title"], row["sponsor"], *row["conditions"], *row["interventions"]]
    db.execute(
        "INSERT INTO study VALUES(?,?,?,?,?,?,?)",
        (
            row["nct_id"],
            row["posted"],
            row["phase"],
            row["sponsor"].casefold(),
            dump(row["conditions"]).casefold(),
            "\n".join(text).casefold(),
            dump(row),
        ),
    )


def insert_molecule(db, mid, name, phase, trials, sponsors, conditions, identity):
    text = [
        mid,
        name,
        *identity.get("aliases", {}),
        *identity.get("external_ids", {}),
        *conditions,
        *sponsors,
    ]
    db.execute(
        "INSERT INTO molecule VALUES(?,?,?,?,?,?,?,?)",
        (
            mid,
            name,
            phase,
            trials,
            dump(sorted(sponsors)),
            dump(sorted(conditions)),
            dump(identity),
            "\n".join(text).casefold(),
        ),
    )


@contextmanager
def read(folder):
    db = sqlite3.connect((Path(folder) / "catalog.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA mmap_size=1073741824")
    db.row_factory = sqlite3.Row
    db.create_function("fold", 1, str.casefold, deterministic=True)
    try:
        yield db
    finally:
        db.close()


def models(db):
    return [json.loads(r[0]) for r in db.execute("SELECT data FROM model ORDER BY rowid")]


def basic(row):
    data = dict(row)
    data["sponsors"] = json.loads(data["sponsors"])
    return data


def listing(db, filters, model_id=None, export=False):
    f = filters
    cols = "m.id molecule_id,m.phase,m.trials,m.sponsors,"
    cond, args = ["1"], []
    if model_id:
        cols += "s.display,s.rank,s.score"
        source = "score s JOIN molecule m ON m.id=s.molecule"
        cond.append("s.model=?")
        args.append(model_id)
        if f.top:
            cond.append("s.rank<=?")
            args.append(f.top)
    else:
        cols += "m.display"
        source = "molecule m"
    if f.q:
        cond.append("(instr(m.search,?) OR m.id IN (SELECT molecule FROM link WHERE study=?))")
        args.extend([f.q.casefold(), f.q.upper()])
    for val, field in ((f.condition, "conditions"), (f.sponsor, "sponsors")):
        if val:
            cond.append(f"instr(fold(m.{field}),?)")
            args.append(val.casefold())
    if f.phase is not None:
        cond.append("m.phase=?")
        args.append(f.phase)
    query = " FROM " + source + " WHERE " + " AND ".join(cond)
    order = {
        "display": "s.display" if model_id else "m.display",
        "phase": "m.phase",
        "trials": "m.trials",
        "rank": "s.rank" if model_id else "m.display",
        "score": "s.score" if model_id else "m.display",
    }[f.sort]
    sql = (
        "SELECT "
        + cols
        + query
        + " ORDER BY "
        + order
        + (" DESC" if f.order == "desc" else " ASC")
        + " NULLS LAST,m.id"
    )
    if export:
        buf = io.StringIO()
        writer = csv.writer(buf)
        meta = next(m for m in models(db) if m["model_id"] == model_id)
        prefix = ["model_id", "target", "horizon_months", "score_date", "issued_on", "score_kind"]
        cursor = db.execute(sql, args)
        writer.writerow(prefix + [x[0] for x in cursor.description])
        for row in cursor:
            writer.writerow(
                [meta[k] for k in prefix]
                + [
                    "'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
                    for x in row
                ]
            )
        return buf.getvalue().encode("utf-8-sig")
    return {
        "total": db.execute("SELECT count(*)" + query, args).fetchone()[0],
        "items": [basic(r) for r in db.execute(sql + " LIMIT ? OFFSET ?", [*args, f.limit, f.offset])],
    }


def molecule(db, ident):
    row = db.execute(
        "SELECT id molecule_id,display,phase,trials,sponsors,conditions,identity_data FROM molecule WHERE id=?",
        (ident,),
    ).fetchone()
    if not row:
        raise LookupError
    result = basic(row)
    identity = json.loads(result.pop("identity_data"))
    scores = {r["model"]: r for r in db.execute("SELECT * FROM score WHERE molecule=?", (ident,))}
    result.update(
        conditions=json.loads(row["conditions"]),
        identity=identity,
        aliases=list(identity.get("aliases", {})),
        identifiers=list(identity.get("external_ids", {})),
        source=identity["source"],
        models=[],
    )
    for meta in models(db):
        mid = meta["model_id"]
        s = scores.get(mid)
        complete = meta.get("normalizer_version") == 2
        status = "scored" if s else "ineligible" if (complete or scores) else "missing"
        result["models"].append(
            dict(model_id=mid, status=status, rank=s["rank"] if s else None, score=s["score"] if s else None)
        )
    return result


def studies(db, f, molecule_id=None):
    cond, args = ["1"], []
    if molecule_id:
        cond.append("id IN (SELECT study FROM link WHERE molecule=?)")
        args.append(molecule_id)
    for value, col in ((f.q, "search"), (f.sponsor, "sponsor"), (f.condition, "conditions")):
        if value:
            cond.append(f"instr({col},?)")
            args.append(value.casefold())
    if f.phase is not None:
        cond.append("instr('/'||phase||'/',?)")
        args.append("/EARLY_PHASE1/" if f.phase < 1 else f"/PHASE{int(f.phase)}/")
    sql = " FROM study WHERE " + " AND ".join(cond)
    rows = db.execute(
        "SELECT data" + sql + " ORDER BY posted DESC,id LIMIT ? OFFSET ?", [*args, f.limit, f.offset]
    )
    items = []
    for row in rows:
        item = json.loads(row[0])
        item.pop("record", None)
        items.append(item)
    return {"total": db.execute("SELECT count(*)" + sql, args).fetchone()[0], "items": items}


def study(db, nct):
    row = db.execute("SELECT data FROM study WHERE id=?", (nct,)).fetchone()
    if not row:
        raise LookupError
    result = json.loads(row[0])
    result["links"] = [
        dict(molecule_id=m, display=d, **json.loads(e))
        for m, d, e in db.execute(
            "SELECT m.id,m.display,l.evidence FROM link l JOIN molecule m ON m.id=l.molecule WHERE l.study=?",
            (nct,),
        )
    ]
    return result

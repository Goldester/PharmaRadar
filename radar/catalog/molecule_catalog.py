"""Build and query the molecule index of the local six-year trial archive."""

import argparse
import collections
import functools
import gzip
import io
import json
import sqlite3
import uuid
import zipfile
from pathlib import Path

from radar.catalog.molecule_normalization import nonspecific_name, normalize, parse, surface, unsupported_reported
from radar.editions.locking import exclusive_run
from radar.catalog.unii_dictionary import code_key, digest, new_database


ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/molecule_crosswalk"
CATALOG = DATA / "molecule_catalog.sqlite"
CROSS = DATA / "trial_molecule_crosswalk.sqlite"
FDA = DATA / "unii_dictionary.sqlite"
NCI = ROOT / "tmp/unii_semantic/ncit.zip"
TYPED = ("DRUG", "BIOLOGICAL", "GENETIC", "DIETARY_SUPPLEMENT", "COMBINATION_PRODUCT")
ELIGIBLE = "('DRUG','BIOLOGICAL','GENETIC','DIETARY_SUPPLEMENT','COMBINATION_PRODUCT','REPORTED','OTHER')"
NAMESPACE = uuid.UUID("29a90cdc-731d-4e41-82e4-22d14735c0c7")

SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE reference(ref TEXT PRIMARY KEY,preferred TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE reference_alias(key TEXT NOT NULL,ref TEXT NOT NULL REFERENCES reference,source TEXT NOT NULL,
  searchable INTEGER NOT NULL,PRIMARY KEY(key,ref)) WITHOUT ROWID;
CREATE TABLE study(id INTEGER PRIMARY KEY,registry TEXT NOT NULL,trial_id TEXT NOT NULL,scope TEXT NOT NULL,UNIQUE(registry,trial_id));
CREATE TABLE field(id INTEGER PRIMARY KEY,source TEXT NOT NULL,path TEXT NOT NULL,role TEXT NOT NULL);
CREATE TABLE source_name(id INTEGER PRIMARY KEY,raw TEXT NOT NULL,normalized TEXT NOT NULL DEFAULT '',state TEXT NOT NULL DEFAULT '');
CREATE TABLE appearance(id INTEGER PRIMARY KEY,study_id INTEGER NOT NULL REFERENCES study,field_id INTEGER NOT NULL REFERENCES field,
    intervention_id INTEGER NOT NULL,kind TEXT NOT NULL,raw_id INTEGER NOT NULL REFERENCES source_name,path TEXT NOT NULL);
CREATE TABLE part(raw_id INTEGER NOT NULL REFERENCES source_name,position INTEGER NOT NULL,normalized TEXT NOT NULL,
    ref TEXT NOT NULL,method TEXT NOT NULL,kind TEXT NOT NULL,scoped INTEGER NOT NULL,
    PRIMARY KEY(raw_id,position)) WITHOUT ROWID;
CREATE TABLE molecule(id TEXT PRIMARY KEY,display_name TEXT NOT NULL,ref TEXT UNIQUE REFERENCES reference,
    kind TEXT NOT NULL,origin TEXT NOT NULL,redirect_to TEXT REFERENCES molecule) WITHOUT ROWID;
CREATE TABLE name(id INTEGER PRIMARY KEY,key TEXT NOT NULL,scope TEXT NOT NULL,ref TEXT NOT NULL,kind TEXT NOT NULL,
    original_id TEXT NOT NULL REFERENCES molecule,molecule_id TEXT REFERENCES molecule,
    method TEXT NOT NULL,status TEXT NOT NULL,UNIQUE(key,scope,ref,kind));
CREATE TABLE text_mention(raw_id INTEGER NOT NULL REFERENCES source_name,start INTEGER NOT NULL,end INTEGER NOT NULL,
    ref TEXT NOT NULL REFERENCES reference,candidates INTEGER NOT NULL,PRIMARY KEY(raw_id,start,end,ref)) WITHOUT ROWID;
CREATE VIEW registry_components AS SELECT a.id AS appearance_id,a.intervention_id,a.study_id,s.registry,s.trial_id,
    f.source,a.path,f.role,a.kind AS registry_type,r.id AS raw_id,r.raw,r.state AS source_state,p.position,
    n.key AS normalized,n.kind,n.id AS name_id,n.molecule_id,n.status,p.method AS extraction_method
    FROM appearance a JOIN study s ON s.id=a.study_id JOIN field f ON f.id=a.field_id JOIN source_name r ON r.id=a.raw_id
    JOIN part p ON p.raw_id=r.id JOIN name n ON n.key=p.normalized AND n.ref=p.ref AND n.kind=p.kind
       AND n.scope=''
    WHERE a.kind IN ('DRUG','BIOLOGICAL','GENETIC','DIETARY_SUPPLEMENT','COMBINATION_PRODUCT','REPORTED','OTHER');
CREATE VIEW synonyms AS SELECT n.key AS normalized,n.scope,n.molecule_id,m.display_name,n.method,n.status
    FROM name n JOIN molecule m ON m.id=n.molecule_id WHERE m.redirect_to IS NULL;
"""


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


def attach(db, alias, path):
    db.execute(f"ATTACH DATABASE ? AS {alias}", (Path(path).resolve().as_uri() + "?mode=ro",))


def mid(key, scope="", kind="single", ref=""):
    # The empty slot preserves UUIDs that were already global in earlier catalogs.
    return "M-" + uuid.uuid5(NAMESPACE, json.dumps(["ref", ref] if ref else [kind, key, ""], ensure_ascii=False)).hex


def put_meta(db, **values):
    db.executemany("INSERT OR REPLACE INTO metadata VALUES(?,?)", ((k, json.dumps(v, ensure_ascii=False)) for k,v in values.items()))


def reference_index(db, nci):
    db.execute("INSERT INTO reference SELECT 'UNII:'||unii,display_name FROM fda.substance")
    # FDA has already resolved retired UNIIs to their current identifier.
    db.execute("""INSERT INTO reference_alias SELECT key,'UNII:'||unii,name_type,
        name_type IN ('preferred','preferred_utf8','of','bn','cd') FROM fda.name_index WHERE method='exact'""")
    db.execute("""INSERT OR IGNORE INTO reference_alias SELECT key,'UNII:'||unii,'code',0
                  FROM fda.name_index WHERE method='code'""")
    db.create_function("surface", 1, surface, deterministic=True)
    db.execute("""INSERT OR IGNORE INTO reference_alias SELECT surface(key),'UNII:'||unii,name_type,
        name_type IN ('preferred','preferred_utf8','of','bn','cd') FROM fda.name_index
        WHERE method='exact' AND (length(CAST(key AS BLOB))<>length(key) OR instr(key,'&') OR instr(key,'<'))
          AND key<>surface(key)""")
    # One FDA index row may select an earlier name type. Keep every preferred, official, trade and code spelling searchable.
    db.execute("""INSERT INTO reference_alias SELECT surface(display_name),'UNII:'||unii,'preferred',1 FROM fda.substance
        WHERE display_name<>'' ON CONFLICT(key,ref) DO UPDATE SET searchable=1""")
    db.execute("""INSERT INTO reference_alias SELECT surface(name),'UNII:'||unii,name_type,1 FROM fda.dictionary_name
        WHERE name_type IN ('of','bn','cd') ON CONFLICT(key,ref) DO UPDATE SET searchable=1""")
    bridge = collections.defaultdict(set)
    for unii, codes in db.execute("SELECT unii,ncit FROM fda.substance WHERE ncit<>''"):
        for code in codes.split(";"):
            bridge[code.strip()].add("UNII:" + unii)
    # Homonyms in non-pharmacologic NCIt concepts must not become unambiguous drug aliases.
    owners, concepts = {}, []
    with zipfile.ZipFile(nci) as z, io.TextIOWrapper(z.open("Thesaurus.txt"), encoding="utf-8-sig") as src:
        for line in src:
            code, _, _, names, _, _, state, semantic, *_ = line.rstrip("\r\n").split("\t")
            if "retired" in state.lower() or "obsolete" in state.lower():
                continue
            words = names.split("|")
            keys = {surface(w) for w in words if w}
            for k in keys:
                owners[k] = code if owners.get(k, code) == code else "*"
            if {"Pharmacologic Substance", "Antibiotic", "Clinical Drug", "Immunologic Factor"} & set(semantic.split("|")):
                ref = next(iter(bridge[code])) if len(bridge[code]) == 1 else "NCI:" + code
                concepts.append((code, ref, words[0], keys))
    for code, ref, preferred, keys in concepts:
        db.execute("INSERT OR IGNORE INTO reference VALUES(?,?)", (ref, preferred))
        db.executemany("""INSERT INTO reference_alias VALUES(?,?,'NCI',1)
            ON CONFLICT(key,ref) DO UPDATE SET searchable=1""", ((k,ref) for k in keys if owners[k] == code))
    put_meta(db, nci_sha256=digest(nci), fda_release=db.execute("SELECT value FROM fda.metadata WHERE key='release'").fetchone()[0])
    print("FDA and NCIt indexed", flush=True)


def dictionary_lookup(db):
    @functools.lru_cache(150000)
    def lookup(key,allow_short=False):
        if not key or len(key) > 450:
            return "", ""
        rows = list(db.execute("SELECT ref,source FROM reference_alias WHERE key=?", (key,)))
        if not rows:
            return "", ""
        if len(rows) > 1:
            return "", "dictionary_ambiguous"
        ref, source = rows[0]
        chars = "".join(c for c in key if c.isalnum())
        if not allow_short and (len(chars) <= 3 or chars.isdigit()) and source not in {"UNII","RN","legacy_UNII","INCHIKEY"}:
            return "", "dictionary_short"
        return ref, "NCI" if source == "NCI" else "FDA"
    return lookup


def source_tables(db, sponsors):
    db.execute("INSERT INTO study SELECT id,registry,trial_id,'study:'||registry||'/'||trial_id FROM x.study")
    if sponsors.is_file():
        attach(db,"prior",sponsors)
        db.execute("""UPDATE study AS s SET scope='sponsor:'||surface(p.sponsor) FROM prior.study p
            WHERE s.id=p.id AND s.registry=p.registry AND s.trial_id=p.trial AND trim(p.sponsor)<>''""")
    db.execute("INSERT INTO field SELECT id,source,path_format,role FROM x.field WHERE role IN ('name','alias','translation')")
    db.execute("""INSERT INTO source_name(id,raw) SELECT r.id,r.raw FROM
       (SELECT DISTINCT o.value_id FROM field f JOIN x.occurrence o ON o.field_id=f.id WHERE o.intervention_id IS NOT NULL) k
       JOIN x.raw_value r ON r.id=k.value_id""")
    db.execute("""INSERT INTO appearance SELECT o.id,v.study_id,f.id,o.intervention_id,upper(replace(i.kind,' ','_')),o.value_id,
       printf(f.path,o.i,o.j,o.k) FROM field f CROSS JOIN x.occurrence o ON o.field_id=f.id
       JOIN x.intervention i ON i.id=o.intervention_id JOIN x.version v ON v.id=o.version_id""")
    db.execute("CREATE INDEX appearance_raw ON appearance(raw_id,kind,study_id)")
    db.execute("CREATE INDEX appearance_trial ON appearance(study_id,intervention_id)")
    print("Archive spellings and study links imported", flush=True)


def build_names(db):
    lookup = dictionary_lookup(db)
    db.execute("CREATE TEMP TABLE eligibility AS SELECT raw_id,max(kind IN ('DRUG','BIOLOGICAL','GENETIC','DIETARY_SUPPLEMENT','COMBINATION_PRODUCT')) typed,"
               f"max(kind IN {ELIGIBLE}) usable FROM appearance GROUP BY raw_id")
    rows = db.execute("SELECT r.id,r.raw,e.typed,e.usable FROM source_name r JOIN eligibility e ON e.raw_id=r.id ORDER BY r.id")
    for rid, raw, typed, usable in rows:
        state, parts = parse(raw, lookup, bool(typed)) if usable else ("non_drug_type", [])
        db.execute("UPDATE source_name SET normalized=?,state=? WHERE id=?", (normalize(raw),state,rid))
        db.executemany("INSERT INTO part VALUES(?,?,?,?,?,?,?)", (
            (rid,i,p.key,p.ref,p.basis,p.kind,0) for i,p in enumerate(parts)))
    db.execute("""CREATE INDEX part_identity ON part(normalized,ref,kind,raw_id)""")
    db.execute(f"""CREATE TEMP TABLE identities AS SELECT p.normalized AS key,'' AS scope,
        p.ref,p.kind,min(p.method) AS method FROM part p JOIN appearance a ON a.raw_id=p.raw_id
        WHERE a.kind IN {ELIGIBLE} GROUP BY 1,2,3,4""")
    db.create_function("global_mid",3,lambda key,kind,ref:mid(key,kind=kind,ref=ref),deterministic=True)
    db.execute("""INSERT INTO molecule SELECT global_mid(k.key,k.kind,k.ref),coalesce(r.preferred,k.key),nullif(k.ref,''),
        CASE WHEN min(k.kind)='regimen' THEN 'regimen' ELSE 'single' END,
        CASE WHEN k.ref<>'' THEN 'downloaded_dictionary' ELSE 'registry_unresolved' END,NULL
        FROM identities k LEFT JOIN reference r ON r.ref=k.ref GROUP BY global_mid(k.key,k.kind,k.ref)""")
    db.execute("""INSERT INTO name(key,scope,ref,kind,original_id,molecule_id,method,status)
        SELECT key,scope,ref,kind,global_mid(key,kind,ref),
        CASE WHEN ref<>'' OR method NOT IN ('dictionary_ambiguous','dictionary_short','dictionary_conflict')
             THEN global_mid(key,kind,ref) END,method,
        CASE WHEN ref<>'' THEN 'dictionary' WHEN method IN ('dictionary_ambiguous','dictionary_short','dictionary_conflict') THEN 'ambiguous'
             ELSE 'pending_embedding' END FROM identities ORDER BY key,scope,ref,kind""")
    db.execute("CREATE INDEX name_entity ON name(molecule_id)")
    # An occurrence in free prose may concern a prior treatment or a comparator. Retain its actual text span.
    db.execute("""INSERT INTO text_mention SELECT h.value_id,h.start_offset,h.end_offset,'UNII:'||h.unii,h.candidate_count
        FROM source_name r CROSS JOIN x.mention h ON h.value_id=r.id
        WHERE r.state IN ('description','complex_regimen','partial_combination','unclassified_text','generic_or_procedure')""")
    print("Molecule IDs and component bindings created", flush=True)


def screen_labels(db):
    """Remove nonspecific constituents while preserving the raw label and the rest of its regimen."""
    db.execute("CREATE INDEX IF NOT EXISTS name_original ON name(original_id)")
    db.execute("CREATE INDEX IF NOT EXISTS molecule_redirect ON molecule(redirect_to) WHERE redirect_to IS NOT NULL")
    db.create_function("non_specific",1,nonspecific_name,deterministic=True)
    db.execute("CREATE TEMP TABLE screened(key TEXT PRIMARY KEY,reason TEXT NOT NULL) WITHOUT ROWID")
    db.execute("""INSERT INTO screened SELECT key,non_specific(key) FROM (SELECT DISTINCT key FROM name)
        WHERE non_specific(key)<>''""")
    db.execute("""CREATE TEMP TABLE affected AS SELECT p.raw_id,min(s.reason) AS reason
        FROM part p JOIN screened s ON s.key=p.normalized GROUP BY p.raw_id""")
    db.execute("DELETE FROM part WHERE normalized IN (SELECT key FROM screened)")
    db.execute("""UPDATE source_name AS r SET state=CASE WHEN EXISTS(SELECT 1 FROM part p WHERE p.raw_id=r.id)
        THEN 'partial_combination' ELSE a.reason END FROM affected a WHERE a.raw_id=r.id""")
    db.execute("DELETE FROM name WHERE key IN (SELECT key FROM screened)")
    db.create_function("unsupported_reported",1,unsupported_reported,deterministic=True)
    db.execute("""CREATE TEMP TABLE unsupported AS SELECT p.raw_id,p.position FROM part p JOIN source_name s ON s.id=p.raw_id
        WHERE p.ref='' AND s.state='reported_name' AND unsupported_reported(p.normalized)""")
    db.execute("DELETE FROM part WHERE (raw_id,position) IN (SELECT * FROM unsupported)")
    db.execute("UPDATE source_name SET state='unclassified_text' WHERE id IN (SELECT raw_id FROM unsupported)")
    db.execute("""DELETE FROM name WHERE NOT EXISTS(SELECT 1 FROM part p WHERE p.normalized=name.key AND p.ref=name.ref AND p.kind=name.kind)""")
    db.execute("""DELETE FROM molecule WHERE NOT EXISTS (SELECT 1 FROM name n WHERE n.molecule_id=molecule.id)
        AND NOT EXISTS (SELECT 1 FROM name n WHERE n.original_id=molecule.id)""")
    put_meta(db,specificity_screen=True)
    print("Controls and nonspecific labels separated",flush=True)


def build(output=CATALOG, cross=CROSS, fda=FDA, nci=NCI):
    if output.exists():
        raise FileExistsError(f"Index already exists: {output}. Use the existing index for the pilot.")
    with new_database(output) as db:
        attach(db,"x",cross)
        attach(db,"fda",fda)
        db.executescript(SCHEMA)
        meta = dict(db.execute("SELECT key,value FROM x.metadata"))
        if meta["all_historical_loaded"] != "1" or digest(fda) != meta["dictionary_sha256"]:
            raise ValueError("Incomplete archive or changed FDA reference")
        put_meta(db, archive_range=json.loads(meta["archive_range"]), who_archive_gaps=json.loads(meta["who_archive_gaps"]),
                 archive_created=meta["created_utc"], fda_sha256=meta["dictionary_sha256"], normalization_version=2)
        reference_index(db,nci)
        source_tables(db,DATA/"development_pilot/development_dictionary.sqlite")
        build_names(db)
        if db.execute("SELECT 1 FROM source_name WHERE state='' LIMIT 1").fetchone():
            raise ValueError("Unclassified input")


def find(db, raw, sponsor=None, as_of=None, nct=None, source_library=None):
    from radar.catalog.registry_synonyms import Target, active, registry_index
    lookup = dictionary_lookup(db)
    state, parts = parse(raw,lookup,True)
    learned = active(db) and state=="single" and len(parts)==1
    global_index = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_name_source'").fetchone())
    result = []
    for p in parts:
        if (not p.ref or p.kind=="regimen") and db.execute("SELECT 1 FROM sqlite_master WHERE name='regimen_alias'").fetchone():
            recipe=db.execute("""SELECT x.key,x.ref,x.code FROM regimen_alias a JOIN regimen_recipe x ON x.code=a.code
                WHERE a.key=? ORDER BY x.position""",(p.key,)).fetchall()
            if recipe:
                state="dictionary_regimen"
                for k,ref,code in recipe:
                    ids=list(db.execute("SELECT id,'' FROM molecule WHERE ref=?",(ref,)))
                    result.append(dict(normalized=k,reference=ref,regimen=code,matches=ids))
                continue
        if p.ref:
            ids = list(db.execute("SELECT id,'' FROM molecule WHERE ref=?", (p.ref,)))
        else:
            if as_of and global_index:
                ids = list(db.execute("""SELECT DISTINCT original_id,'' FROM name WHERE key=? AND kind=?
                    AND method NOT LIKE 'dictionary_%' AND ref=''""",(p.key,p.kind)))
            else:
                ids = list(db.execute("""SELECT DISTINCT molecule_id,scope FROM name WHERE key=? AND kind=?
                    AND molecule_id IS NOT NULL ORDER BY scope""", (p.key,p.kind)))
        item = dict(normalized=p.key,reference=p.ref or None,matches=ids)
        if learned and not p.basis.startswith("dictionary_"):
            key = normalize(raw)
            if as_of:
                from datetime import date
                day=date.fromisoformat(as_of).isoformat()
                rules={s:v for (s,k),v in registry_index(db,day).items() if k==key}
            else:
                rules={s:Target(t,d,r) if t else None for s,t,d,r in db.execute(
                    "SELECT scope,target,display,ref FROM registry_alias WHERE key=?",(key,))}
            # All active rules are global. Sponsor and NCT remain accepted caller metadata.
            if rules:
                item["registry_aliases"]=[dict(scope=s,id=v.ident if v else None,display=v.display if v else None,
                    reference=v.ref or None if v else None,status="confirmed" if v else "conflict")
                    for s,v in sorted(rules.items())]
                confirmed={s:v for s,v in rules.items() if v and (not p.ref or v.ref==p.ref)}
                if p.ref:
                    merged=set() if confirmed else set(ids)
                else:
                    merged={(i,s) for i,s in ids if s not in rules and "" not in rules}
                if "" in confirmed:
                    merged.add((confirmed[""].ident,""))
                    merged.update((v.ident,s) for s,v in confirmed.items() if v.ident!=confirmed[""].ident)
                else:
                    merged.update((v.ident,s) for s,v in confirmed.items())
                item["matches"]=sorted(merged)
                refs={v.ref for v in confirmed.values()}
                if (not p.ref and len(refs)==1 and "" not in refs and all(rules.values())
                        and {ident for ident,_ in merged} <= {v.ident for v in confirmed.values()}):
                    item["reference"]=next(iter(refs))
                    item["reference_source"]="catalog_global_name" if global_index else "registry_other_names"
        result.append(item)
    output = dict(input=raw,state=state,components=result)
    if source_library is not None and (Path(source_library)/"index.sqlite").is_file():
        from contextlib import closing
        with closing(readonly(Path(source_library)/"index.sqlite")) as library:
            library.execute("BEGIN")
            if library.execute("SELECT 1 FROM sqlite_master WHERE name='source_normalization'").fetchone():
                reranked = library.execute("SELECT 1 FROM sqlite_master WHERE name='source_rank'").fetchone()
                rank = "(SELECT r.rank FROM source_rank r WHERE r.id=m.id)" if reranked else "m.rank"
                receipt = json.loads(library.execute("SELECT receipt FROM source_normalization").fetchone()[0])
                show_rank = not as_of or as_of>=receipt["ranking_date"]
                matches = library.execute(f"""SELECT DISTINCT m.id,m.display,m.status,{rank if show_rank else 'NULL'},
                    {'m.rank' if show_rank else 'NULL'} FROM source_mention h
                    JOIN source_molecule m ON m.id=h.id JOIN evidence e ON e.source=h.source AND e.id=h.record
                    WHERE h.status IN ('new','existing') AND (h.label=? OR lower(m.display)=? OR m.id=?)
                    AND (? IS NULL OR (e.until<=? AND (e.source!='europepmc' OR json_extract(e.details,'$.firstIndexDate')<=?)))
                    ORDER BY m.id""",(raw.lower(),raw.lower(),raw,as_of,as_of,as_of))
                output["source_molecules"]=[dict(id=i,display=d,status=s,rank=r,rank_before=b) for i,d,s,r,b in matches]
    return output


def export_inputs(db, target):
    """One exact input string per JSON line, including its components and an original registry locator."""
    import itertools
    query = """SELECT r.id,r.raw,r.normalized,r.state,f.source,s.trial_id,a.path,f.role
        FROM source_name r JOIN appearance a ON a.id=(SELECT a2.id FROM appearance a2
            WHERE a2.raw_id=r.id ORDER BY a2.id LIMIT 1)
        JOIN study s ON s.id=a.study_id JOIN field f ON f.id=a.field_id ORDER BY r.id"""
    semantic=(dict(db.execute("SELECT key,candidate FROM embedding")) if db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='embedding'").fetchone() else {})
    parts = itertools.groupby(db.execute("SELECT raw_id,normalized,ref,method,kind FROM part ORDER BY raw_id,position"),key=lambda p:p[0])
    def collect():
        for rid,rows in parts:
            items=[]
            for _,k,ref,method,kind in rows:
                score_key=normalize(k)
                fallback=not ref and method=="registry" and score_key in semantic
                items.append(dict(name=k,reference=ref or None,method=method,kind=kind,embedding_query=fallback,
                                  above_threshold=bool(semantic[score_key]) if fallback else None))
            yield rid,items
    groups=iter(collect())
    following=next(groups,None)
    mention_rows=itertools.groupby(db.execute("SELECT raw_id,start,end,ref,candidates FROM text_mention ORDER BY raw_id,start,end,ref"),key=lambda p:p[0])
    mentions=((rid,list(rows)) for rid,rows in mention_rows)
    following_mention=next(mentions,None)
    tmp=target.with_suffix(".partial.gz")
    with gzip.open(tmp,"wt",encoding="utf-8",compresslevel=5,newline="\n") as stream:
        for rid,raw,normalized,state,source,trial,path,role in db.execute(query):
            components=[]
            if following and following[0]==rid:
                _,components=following
                following=next(groups,None)
            line=dict(id=rid,raw=raw,normalized=normalized,state=state,components=components,
                      example=dict(source=source,trial=trial,path=path,role=role))
            if following_mention and following_mention[0]==rid:
                line["context_mentions"]=[dict(quote=raw[start:end],span=[start,end],reference=ref,candidates=n)
                    for _,start,end,ref,n in following_mention[1]]
                following_mention=next(mentions,None)
            stream.write(json.dumps(line,ensure_ascii=False,separators=(",",":"))+"\n")
    tmp.replace(target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=("build","find","export-inputs"))
    cli.add_argument("text",nargs="?")
    cli.add_argument("--db",type=Path,default=CATALOG)
    cli.add_argument("--sponsor",help="Lead sponsor from the source study")
    cli.add_argument("--nct",help="Optional source study metadata")
    cli.add_argument("--as-of",help="Use registry alias evidence available through YYYY-MM-DD")
    cli.add_argument("--source-library",type=Path,default=ROOT/".radar/source-library",
                     help="Include verified PMDA/Europe PMC records in a catalog lookup")
    args = cli.parse_args()
    if args.action == "build":
        with exclusive_run(ROOT/"tmp/molecule-catalog"):
            build(args.db)
    elif args.action=="export-inputs":
        with readonly(args.db) as conn:
            export_inputs(conn,args.db.with_name("normalization_inputs.jsonl.gz"))
    elif args.text:
        with readonly(args.db) as conn:
            print(json.dumps(find(conn,args.text,args.sponsor,args.as_of,args.nct,args.source_library),ensure_ascii=False,indent=2))
    else:
        cli.error("find needs a registry name")

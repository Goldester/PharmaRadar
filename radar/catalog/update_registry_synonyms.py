"""Publish BioChamp otherNames evidence from dated AACT inputs or complete CT.gov cards."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timezone
from functools import lru_cache
import hashlib
import inspect
import json
from pathlib import Path
import shutil
import sqlite3
import uuid

from radar.catalog.molecule_catalog import CATALOG, ROOT, TYPED, readonly
from radar.editions.locking import exclusive_run
from radar.catalog.registry_synonyms import DDL, EvidenceBuilder, publish_index, reusable, scope_for
from radar.catalog.unii_dictionary import digest


HISTORY = ROOT / "phase_rank/artifacts"
STATE = ROOT / "Mira/release-state"
RULE_VERSION = "registry-otherNames-v3"
INDEX_VERSION = "global-normalized-name-3"


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(",",":"), sort_keys=True)


def signature(values):
    return hashlib.sha256(packed(values).encode()).hexdigest()


def pinned_catalog(path, checksum):
    return path.parent / "pinned" / (checksum + ".sqlite")


def publish_entities(db):
    # The FDA/NCI reference remains unique on its original M-ID. A ChEMBL ID has its own namespace.
    db.execute("""INSERT OR IGNORE INTO molecule(id,display_name,ref,kind,origin,redirect_to)
        SELECT target,min(display),CASE WHEN target LIKE 'M-%' THEN nullif(max(ref),'') END,'single',
        'catalog_global_name',NULL FROM registry_alias WHERE status='confirmed' GROUP BY target""")
    dangling=db.execute("""SELECT a.target FROM registry_alias a LEFT JOIN molecule m ON m.id=a.target
        WHERE a.status='confirmed' AND m.id IS NULL LIMIT 1""").fetchone()
    if dangling:
        raise ValueError("Registry synonym target missing from molecule: "+dangling[0])
    db.execute("DROP VIEW IF EXISTS synonyms")
    db.execute("""CREATE VIEW synonyms AS
        SELECT n.key AS normalized,n.scope,n.molecule_id,m.display_name,n.method,n.status
        FROM name n JOIN molecule m ON m.id=n.molecule_id WHERE m.redirect_to IS NULL AND NOT EXISTS (
          SELECT 1 FROM registry_alias a WHERE a.key=n.key AND a.scope=''
            AND (n.ref='' OR (a.ref=n.ref AND a.status='confirmed')))
        UNION ALL SELECT key,scope,target,display,'catalog_global_name',status
        FROM registry_alias WHERE status='confirmed'""")
    db.execute("INSERT OR REPLACE INTO metadata VALUES('registry_alias_entities_version','3')")


def publish_derived(db):
    from radar.catalog.catalog_identity import prepare_names, apply_names, publish_inputs, input_conflicts
    prepare_names(db)
    input_conflicts(db)
    counts = publish_index(db)
    publish_entities(db)
    publish_inputs(db)
    apply_names(db)
    db.execute("INSERT OR REPLACE INTO metadata VALUES('registry_alias_index_version',?)",(packed(INDEX_VERSION),))
    return counts


def reindex(path):
    """Rebuild global aliases from the catalog's existing dated intervention evidence."""
    path=Path(path).resolve(strict=True)
    with exclusive_run(path.parent/".registry-alias-lock"), closing(sqlite3.connect(path,timeout=120)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA cache_size=-131072")
        db.execute("BEGIN IMMEDIATE")
        version=db.execute("SELECT value FROM metadata WHERE key='registry_alias_rule_version'").fetchone()
        if version != (packed(RULE_VERSION),):
            raise ValueError("Refresh the source evidence with --cache or --source before rebuilding the index")
        if db.execute("SELECT 1 FROM metadata WHERE key='registry_alias_engine'").fetchone():
            ensure_spelling_anchors(db,Sources(db,state=None))
        return publish_derived(db)


def preserve_base(path):
    with closing(readonly(path)) as db:
        saved = db.execute("SELECT value FROM metadata WHERE key='registry_alias_base_sha256'").fetchone()
    checksum = json.loads(saved[0]) if saved else digest(path)
    target = pinned_catalog(path, checksum)
    if not target.exists():
        if saved:
            raise FileNotFoundError(f"Original catalog missing: {target}")
        target.parent.mkdir(parents=True,exist_ok=True)
        temp = target.with_suffix("." + uuid.uuid4().hex + ".tmp")
        try:
            shutil.copyfile(path,temp)
            if digest(temp) != checksum:
                raise ValueError("Catalog changed during backup")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    elif digest(target) != checksum:
        raise ValueError("Pinned catalog checksum mismatch")
    return checksum


class Sources:
    def __init__(self, db, state=STATE, history=HISTORY):
        import polars as pl
        from phase_rank.extract import PACKAGE
        folder = ROOT / "Mira"
        self.meta = json.loads((history/"historical_mira.json").read_bytes())
        decision_file = history/"historical_mira.parquet"
        if digest(decision_file) != self.meta["decisions_sha256"]:
            raise ValueError("Historical MIRA decisions failed verification")
        vocab = folder/"data"/self.meta["release"]/"drug_molecule/00000000.parquet"
        manifest=json.loads((vocab.parents[1]/"manifest.json").read_bytes())
        if digest(vocab) not in {row["sha256"] for row in manifest["datasets"]["drug_molecule"]}:
            raise ValueError("Open Targets drug vocabulary failed verification")
        names = dict(pl.read_parquet(vocab,columns=["id","name"]).iter_rows())
        bridge_path = folder/"results/unii_chembl.parquet"
        bridge = {"UNII:"+u:c for u,c in pl.read_parquet(bridge_path).select("unii","drugId").iter_rows()}
        if not set(bridge.values()) <= names.keys():
            raise ValueError("Unknown ChEMBL in structure bridge")
        typed = dict(pl.read_parquet(decision_file,columns=["label","typed_ids"]).iter_rows())
        self.builder = EvidenceBuilder(db, typed, names, bridge)
        self.historical_facts = lru_cache(maxsize=200000)(self.builder.assess)
        evidence_code=signature([inspect.getsource(f) for f in (EvidenceBuilder,reusable,scope_for)])
        self.pins = [RULE_VERSION,evidence_code,self.meta["decisions_sha256"],digest(vocab),digest(bridge_path)]
        self.snapshots = {s["date"]:s for s in self.meta["snapshots"]}
        self.archives = {s["date"]:s for s in json.loads((PACKAGE/"archives.json").read_bytes())}
        self.local, self.cards = defaultdict(dict), {}
        self.generation = None
        if state is not None:
            generation = (state/"CURRENT_VALIDATED").read_text("ascii").strip()
            if not generation or Path(generation).name != generation:
                raise ValueError("Invalid validated MIRA generation")
            directory = state/"validated"/generation
            receipt = json.loads((directory/"receipt.json").read_bytes())
            if receipt["generation"]!=generation or receipt["engine"]!=self.meta["engine"]:
                raise ValueError("MIRA engine differs between historical and validated reports")
            for file in ("clinical_report.parquet","studies.parquet"):
                if digest(directory/file)!=receipt["files"][file]:
                    raise ValueError("Validated report checksum mismatch: "+file)
            self.cards = dict(pl.read_parquet(directory/"studies.parquet",columns=["id","sha"]).iter_rows())
            reports = (pl.read_parquet(directory/"clinical_report.parquet",columns=["id","drugs"])
                       .explode("drugs",empty_as_null=True).unnest("drugs").drop_nulls(["drugId","drugFromSource"]))
            for n,raw,ident in reports.select("id","drugFromSource","drugId").iter_rows():
                if ident not in names:
                    raise ValueError("Invalid typed MIRA drug ID")
                self.local[n].setdefault(raw.lower(),set()).add(ident)
            self.generation=generation

    def supplement(self, db, labels):
        from radar.catalog.registry_alias_mapper import extra_decisions
        engine=self.meta["engine"]
        self.builder.typed.update((q,json.loads(v)) for q,v in db.execute(
            "SELECT label,ids FROM registry_alias_mira_decision WHERE engine=?",(engine,)))
        missing=labels-self.builder.typed.keys()
        if missing:
            extra=extra_decisions(missing,engine,ROOT)
            if extra.keys()!=missing or any(set(ids)-self.builder.names.keys() for ids in extra.values()):
                raise ValueError("Incomplete supplementary MIRA decisions")
            db.executemany("INSERT INTO registry_alias_mira_decision VALUES(?,?,?)",
                           ((engine,k,packed(v)) for k,v in extra.items()))
            self.builder.typed.update(extra)


def write_cards(db, sources, source, seen, cards, previous_revisions=None):
    revisions, evidence, inputs = [], [], []
    def flush():
        db.executemany("""INSERT INTO registry_alias_revision VALUES(?,?,?,?,?)
            ON CONFLICT(nct,seen,source) DO UPDATE SET posted=excluded.posted,scope=excluded.scope""", revisions)
        db.executemany("INSERT INTO registry_alias_evidence VALUES(?,?,?,?,?,?,?,?)", evidence)
        db.executemany("INSERT INTO registry_intervention_input VALUES(?,?,?,?,?,?,?,?)",inputs)
        revisions.clear()
        evidence.clear()
        inputs.clear()
    for nct,posted,lead,interventions,local in cards:
        if not nct or not posted or posted > seen:
            raise ValueError(f"Invalid dated revision: {nct}, {posted}, {seen}")
        scope = scope_for(lead,nct)
        revision_scope = scope if interventions else ""
        if previous_revisions is None or previous_revisions.pop(nct,None) != (posted,revision_scope):
            revisions.append((nct,seen,source,posted,revision_scope))
        for locator,main,aliases in interventions:
            if source=="CTgov":
                from radar.catalog.molecule_normalization import normalize
                votes=[set(sources.builder.typed.get(s.lower(),())) | set(local.get(s.lower(),())) for s in [main,*aliases]]
                hits=[v for v in votes if v]
                common=set.intersection(*hits) if hits else set()
                status="mira" if len(common)==1 else "conflict" if hits else "empty"
                if not sources.builder.label(main):
                    status="ineligible"
                inputs.append((nct,seen,source,str(locator),main,normalize(main),
                               next(iter(common)) if status=="mira" else None,status))
            if not aliases:
                continue
            facts = sources.historical_facts(main,tuple(aliases)) if source=="AACT" else sources.builder.assess(main,aliases,local)
            if source=="AACT" and not facts:
                continue  # The checksummed snapshot already retains every raw other name.
            ids = {s:sorted(set(sources.builder.typed.get(s.lower(),())) | set(local.get(s.lower(),())))
                   for s in [main,*aliases]}
            evidence.append((nct,seen,source,str(locator),main,packed(aliases),packed(ids),packed(facts)))
        if max(len(revisions),len(evidence),len(inputs))>=4096:
            flush()
    flush()
    if previous_revisions:
        db.executemany("DELETE FROM registry_alias_revision WHERE nct=? AND seen=? AND source=?",
                       ((nct,seen,source) for nct in previous_revisions))


def aact(db, sources, cache, day):
    import polars as pl
    stamp = day.replace("-","")
    folder = cache/"raw"/stamp
    receipt = json.loads((folder/"receipt.json").read_bytes())
    spec = sources.archives[day]
    snapshot = sources.snapshots[day]
    if any(receipt[k]!=v for k,v in spec.items()) or receipt["sha256"]!=snapshot["sha256"]:
        raise ValueError("Unverified AACT archive for "+day)
    files = {folder/name:h for name,h in receipt["outputs"].items()}
    alias_file = cache/"aliases"/(stamp+".parquet")
    files[alias_file]=snapshot["alias_sha256"]
    sig = signature([*sources.pins,*files.values()])
    if db.execute("SELECT signature FROM registry_alias_batch WHERE source='AACT' AND batch=?",(day,)).fetchone()==(sig,):
        return False
    if any(digest(p)!=h for p,h in files.items()):
        raise ValueError("AACT projection checksum mismatch for "+day)
    key=["nct_id","intervention_id"]
    arms=pl.read_parquet(folder/"arms.parquet",columns=[*key,"name"]).unique()
    aliases=pl.read_parquet(alias_file).group_by(key).agg(pl.col("name").unique().sort().alias("aliases"))
    groups=defaultdict(list)
    for n,i,m,alts in arms.join(aliases,on=key,how="inner",validate="1:1").iter_rows():
        if m:
            groups[n].append((i,m,alts))
    studies=pl.read_parquet(folder/"studies.parquet",columns=["nct_id","last_update_posted_date","study_first_posted_date","leads"])
    if studies["nct_id"].n_unique()!=studies.height:
        raise ValueError("Duplicate NCT in AACT snapshot "+day)
    rows=((n,d or first,ls[0] if ls and len(ls)==1 else None,groups.get(n,()),{}) for n,d,first,ls in studies.iter_rows())
    # Reassessing otherNames does not require deleting every unchanged study revision.
    previous={n:(posted,scope) for n,posted,scope in db.execute(
        "SELECT nct,posted,scope FROM registry_alias_revision WHERE source='AACT' AND seen=?",(day,))}
    if previous:
        db.execute("DELETE FROM registry_alias_evidence WHERE source='AACT' AND seen=?",(day,))
    write_cards(db,sources,"AACT",day,rows,previous)
    db.execute("INSERT OR REPLACE INTO registry_alias_batch VALUES('AACT',?,?)",(day,sig))
    print("AACT",day,studies.height,flush=True)
    return True


def ctgov(db, sources, path, seen=None, authoritative=False):
    from Mira.inputs import records
    if not seen and path.is_dir():
        seen=json.loads((path/"manifest.json").read_bytes())["source_version"]["dataTimestamp"][:10]
    seen=seen or datetime.now(timezone.utc).date().isoformat()
    date.fromisoformat(seen)
    manifests=[path/"manifest.json",*sorted(path.glob("[0-9][0-9][0-9][0-9]/manifest.json"))] if path.is_dir() else [path]
    sig=signature([*sources.pins,sources.generation,*[digest(p) for p in manifests]])
    batch=packed([str(path.resolve()),seen])
    if not authoritative and db.execute("SELECT signature FROM registry_alias_batch WHERE source='CTgov' AND batch=?",(batch,)).fetchone()==(sig,):
        return False
    labels={s.lower() for c in records(path) for i in c["protocolSection"].get("armsInterventionsModule",{}).get("interventions",[])
            if i.get("type") in TYPED and i.get("name") and i.get("otherNames") for s in [i["name"],*i["otherNames"]]}
    sources.supplement(db,labels)
    encountered=set()
    hashes=[]
    def cards():
        for card in records(path):
            p=card["protocolSection"]
            n=p["identificationModule"]["nctId"]
            posted=p["statusModule"]["lastUpdatePostDateStruct"]["date"]
            if n in encountered:
                raise ValueError("Duplicate NCT in CT.gov input: "+n)
            encountered.add(n)
            card_hash=signature(card)
            verified_card=sources.cards.get(n.lower())==card_hash
            if not verified_card and not authoritative:
                previous=db.execute("""SELECT h.sha FROM registry_alias_revision r JOIN registry_alias_card_hash h
                    USING(nct,seen,source) WHERE r.nct=? AND r.source='CTgov' AND r.posted=? AND r.seen<=?
                    ORDER BY r.seen DESC LIMIT 1""",(n,posted,seen)).fetchone()
                if previous and previous[0]!=card_hash:
                    raise ValueError("Conflicting same-day registry revision for "+n)
            lead=p.get("sponsorCollaboratorsModule",{}).get("leadSponsor",{}).get("name")
            interventions=[]
            for idx,item in enumerate(p.get("armsInterventionsModule",{}).get("interventions",[])):
                if item.get("type") in TYPED and item.get("name"):
                    interventions.append((str(idx),item["name"],item.get("otherNames") or []))
            old=db.execute("SELECT posted,scope FROM registry_alias_revision WHERE nct=? AND seen=? AND source='CTgov'",(n,seen)).fetchone()
            if old:
                if posted<old[0]:
                    continue
                if old[0]==posted and not authoritative:
                    previous=db.execute("SELECT sha FROM registry_alias_card_hash WHERE nct=? AND seen=? AND source='CTgov'",(n,seen)).fetchone()
                    if previous and previous[0]!=card_hash:
                        raise ValueError("Conflicting same-day registry revision for "+n)
                    stored=[(i,m,json.loads(a)) for i,m,a in db.execute(
                        "SELECT intervention,main,other_names FROM registry_alias_evidence WHERE nct=? AND seen=? AND source='CTgov'",(n,seen))]
                    relevant=[row for row in interventions if row[2]]
                    if sorted(stored)!=sorted(relevant) or (old[1] and old[1]!=scope_for(lead,n)):
                        raise ValueError("Conflicting same-day registry revision for "+n)
                db.execute("DELETE FROM registry_alias_revision WHERE nct=? AND seen=? AND source='CTgov'",(n,seen))
            # Study-specific MIRA decisions belong to the exact source card, never an older amendment.
            local=sources.local.get(n.lower(),{}) if verified_card else {}
            hashes.append((n,seen,"CTgov",card_hash))
            yield n,posted,lead,interventions,local
    write_cards(db,sources,"CTgov",seen,cards())
    db.executemany("INSERT INTO registry_alias_card_hash VALUES(?,?,?,?)",hashes)
    db.execute("INSERT OR REPLACE INTO registry_alias_batch VALUES('CTgov',?,?)",(batch,sig))
    print("CT.gov",seen,len(encountered),flush=True)
    return True


def ensure_spelling_anchors(db,sources):
    from radar.catalog.catalog_identity import spelling_anchors
    receipt=packed([sources.meta["spellings_sha256"],sources.meta["decisions_sha256"],*sources.pins[-2:],INDEX_VERSION])
    if db.execute("SELECT value FROM metadata WHERE key='catalog_spelling_receipt'").fetchone()==(receipt,):
        return False
    spelling_anchors(db,sources,HISTORY)
    db.execute("INSERT OR REPLACE INTO metadata VALUES('catalog_spelling_receipt',?)",(receipt,))
    return True


def update(path=CATALOG, cache=None, source=None, state=STATE, day=None, authoritative=False):
    path=Path(path).resolve()
    with exclusive_run(path.parent/".registry-alias-lock"):
        base=preserve_base(path)
        with closing(sqlite3.connect(path,timeout=120)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA cache_size=-131072")
            sources=Sources(db,state)
            # Publish every batch, corrections, receipts and the derived lookup atomically.
            db.executescript("BEGIN IMMEDIATE;"+DDL)
            try:
                db.execute("INSERT OR IGNORE INTO metadata VALUES('registry_alias_base_sha256',?)",(packed(base),))
                db.executemany("""INSERT INTO metadata VALUES(?,?) ON CONFLICT(key) DO UPDATE SET
                    value=excluded.value WHERE value<>excluded.value""",[
                    ("registry_alias_engine",packed(sources.meta["engine"])),("registry_alias_release",packed(sources.meta["release"])),
                    ("registry_alias_rule_version",packed(RULE_VERSION))])
                changed=False
                if cache:
                    for stamp in sorted(sources.snapshots):
                        changed=aact(db,sources,cache,stamp) or changed
                if source:
                    changed=ctgov(db,sources,source,day,authoritative) or changed
                index_version=db.execute("SELECT value FROM metadata WHERE key='registry_alias_index_version'").fetchone()
                anchors_changed=ensure_spelling_anchors(db,sources)
                if anchors_changed or changed or index_version != (packed(INDEX_VERSION),):
                    print("Registry alias keys / conflicts:",publish_derived(db),flush=True)
                elif db.execute("SELECT value FROM metadata WHERE key='registry_alias_entities_version'").fetchone()!=("3",):
                    from radar.catalog.catalog_identity import preserve_direct_assignments
                    preserve_direct_assignments(db)
                    publish_entities(db)
                db.commit()
            except BaseException:
                db.rollback()
                raise


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db",type=Path,default=CATALOG)
    p.add_argument("--cache",type=Path,help="Verified historical AACT projections")
    p.add_argument("--reindex",action="store_true",help="Rebuild only the lookup from already refreshed source evidence")
    p.add_argument("--source",type=Path,help="CT.gov API v2 study, page, or verified archive directory")
    p.add_argument("--configured-archive",action="store_true",help="Use the native archive configured for MIRA if available")
    p.add_argument("--state",type=Path,default=STATE)
    p.add_argument("--seen",type=date.fromisoformat)
    p.add_argument("--authoritative-same-day",action="store_true")
    args=p.parse_args()
    if args.reindex:
        if args.cache or args.source or args.configured_archive:
            p.error("--reindex uses the existing evidence. Use --cache or --source to refresh and publish together")
        print("Registry alias keys / conflicts:",reindex(args.db))
        raise SystemExit(0)
    if args.configured_archive:
        import tomllib
        if args.source:
            p.error("Specify a source or the configured archive")
        cfg=tomllib.loads((ROOT/"Mira/config.toml").read_text("utf8"))
        args.source=ROOT/"Mira"/cfg["archive"]
        if not args.source.exists():
            print("MIRA replay completed from prepared inputs. Updating registry aliases requires the native CT.gov archive:",args.source)
            raise SystemExit(0)
    if not args.cache and not args.source:
        p.error("Specify --cache or --source")
    update(args.db,args.cache,args.source,args.state,args.seen.isoformat() if args.seen else None,args.authoritative_same_day)

"""Global catalog identities and migration of the original study-scoped name index."""
from collections import defaultdict
from functools import lru_cache
import json

from radar.catalog.molecule_catalog import SCHEMA, mid
from radar.catalog.registry_synonyms import Target, common_target


def exists(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())


def prepare_names(db):
    """Keep original decisions as evidence. Rebuild active names without study-dependent keys."""
    if exists(db, "catalog_name_source"):
        return
    db.execute("""CREATE TABLE catalog_name_source AS
        SELECT n.id,n.key,n.kind,n.ref,n.original_id,coalesce(n.molecule_id,n.original_id) AS molecule_id,
               m.display_name,m.ref AS target_ref,n.method,n.status
        FROM name n JOIN molecule m ON m.id=coalesce(n.molecule_id,n.original_id)""")
    db.execute("CREATE INDEX catalog_name_source_key ON catalog_name_source(key,kind)")
    db.execute("CREATE INDEX catalog_name_source_original ON catalog_name_source(original_id)")
    # Splits point to name row IDs. Move them to the surviving global name before removing duplicates.
    if exists(db, "resolved_part"):
        db.execute("""CREATE TEMP TABLE saved_parts AS SELECT min(s.id) AS parent_name,r.molecule_id,r.job
            FROM resolved_part r JOIN catalog_name_source n ON n.id=r.parent_name
            JOIN catalog_name_source s ON (s.key,s.kind,s.ref)=(n.key,n.kind,n.ref)
            GROUP BY r.parent_name,r.molecule_id,r.job""")
        db.execute("DELETE FROM resolved_part")
    db.execute("DROP TABLE name")
    db.execute("CREATE TABLE name(" + SCHEMA.split("CREATE TABLE name(",1)[1].split(";",1)[0])
    db.execute("CREATE INDEX name_entity ON name(molecule_id)")
    db.execute("CREATE INDEX name_original ON name(original_id)")
    db.execute("DROP VIEW registry_components")
    db.execute("CREATE VIEW registry_components AS " + SCHEMA.split("CREATE VIEW registry_components AS ",1)[1].split(";",1)[0])
    db.execute("UPDATE part SET scoped=0 WHERE scoped<>0")
    db.create_function("global_mid",3,lambda k,kind,r: mid(k,kind=kind,ref=r),deterministic=True)
    db.execute("""INSERT OR IGNORE INTO molecule SELECT global_mid(key,kind,ref),coalesce(target_ref,key),
        nullif(ref,''),kind,'registry_unresolved',NULL FROM catalog_name_source WHERE ref='' GROUP BY key,kind""")
    db.execute("""INSERT INTO name SELECT min(id),key,'',ref,kind,global_mid(key,kind,ref),NULL,min(method),min(status)
        FROM catalog_name_source GROUP BY key,ref,kind""")
    if exists(db, "resolved_part"):
        db.execute("INSERT OR IGNORE INTO resolved_part SELECT * FROM saved_parts ORDER BY job")
        db.execute("DROP TABLE saved_parts")


def spelling_anchors(db, sources, history):
    """Index fixed MIRA results by normalized spelling and first observed date for historical lookups."""
    import polars as pl
    from radar.catalog.unii_dictionary import digest
    from radar.catalog.molecule_normalization import normalize
    from radar.catalog.registry_synonyms import reusable
    path=history/"mira_spellings.parquet"
    if digest(path)!=sources.meta["spellings_sha256"]:
        raise ValueError("Invalid dated spelling inventory")
    rows=pl.read_parquet(path,columns=["label","first_seen"]).group_by("label").agg(pl.col("first_seen").min())
    anchors={}
    vocabulary=sources.builder.names
    for label,day in rows.iter_rows():
        ids=sources.builder.typed.get(label,())
        # Several candidates for one spelling are an unresolved MIRA result.
        # Only independently resolved spellings can supply competing substance IDs.
        if len(set(ids))!=1:
            continue
        key=normalize(label)
        if not reusable(key) or not sources.builder.label(label):
            continue
        for ident in ids:
            pair=(key,ident)
            seen=str(day)
            anchors[pair]=min(anchors.get(pair,seen),seen)
    db.execute("""CREATE TABLE IF NOT EXISTS catalog_spelling_anchor(
        key TEXT,ident TEXT,display TEXT,seen TEXT,PRIMARY KEY(key,ident)) WITHOUT ROWID""")
    db.execute("DELETE FROM catalog_spelling_anchor")
    db.execute("""CREATE TABLE IF NOT EXISTS catalog_ref_bridge(ref TEXT PRIMARY KEY,ident TEXT,display TEXT) WITHOUT ROWID""")
    db.execute("DELETE FROM catalog_ref_bridge")
    db.executemany("INSERT INTO catalog_ref_bridge VALUES(?,?,?)",
                   ((r,i,vocabulary[i]) for r,i in sorted(sources.builder.bridge.items())))
    db.executemany("INSERT INTO catalog_spelling_anchor VALUES(?,?,?,?)",
                   ((key,ident,vocabulary[ident],seen) for (key,ident),seen in sorted(anchors.items())))


def input_conflicts(db):
    """Validate the direct ChEMBL decision against independent references in the same intervention."""
    from radar.catalog.molecule_catalog import dictionary_lookup
    from radar.catalog.molecule_normalization import parse
    lookup=dictionary_lookup(db)
    bridges=dict(db.execute("SELECT ref,ident FROM catalog_ref_bridge")) if exists(db,"catalog_ref_bridge") else {}
    @lru_cache(maxsize=150000)
    def reference(raw):
        state,parts=parse(raw,lookup,True)
        return parts[0].ref if state=="single" and len(parts)==1 else ""
    db.execute("DROP TABLE IF EXISTS catalog_intervention_conflict")
    db.execute("""CREATE TABLE catalog_intervention_conflict(
        nct TEXT,seen TEXT,source TEXT,intervention TEXT,direct_id TEXT,
        PRIMARY KEY(nct,seen,source,intervention)) WITHOUT ROWID""")
    rows=db.execute("""SELECT i.nct,i.seen,i.source,i.intervention,i.main,i.mira_id,e.other_names,e.mira_ids
        FROM registry_intervention_input i LEFT JOIN registry_alias_evidence e USING(nct,seen,source,intervention)
        WHERE i.decision='mira'""")
    def conflicts():
        for n,seen,source,i,raw,ident,aliases,decisions in rows:
            refs={r for label in (raw,*(json.loads(aliases) if aliases else ())) for r in [reference(label)] if r}
            if len(refs)>1 or any(bridges[r]!=ident for r in refs if r in bridges):
                primary=json.loads(decisions).get(raw,[]) if decisions else [ident]
                yield n,seen,source,i,ident if set(primary)=={ident} else None
    db.executemany("INSERT INTO catalog_intervention_conflict VALUES(?,?,?,?,?)",conflicts())


def preserve_direct_assignments(db):
    """Upgrade an existing conflict index without changing its dated name evidence."""
    columns={r[1] for r in db.execute("PRAGMA table_info(catalog_intervention_conflict)")}
    if "direct_id" not in columns:
        db.execute("ALTER TABLE catalog_intervention_conflict ADD COLUMN direct_id TEXT")
        rows=db.execute("""SELECT c.nct,c.seen,c.source,c.intervention,i.main,i.mira_id,e.mira_ids
            FROM catalog_intervention_conflict c JOIN registry_intervention_input i USING(nct,seen,source,intervention)
            LEFT JOIN registry_alias_evidence e USING(nct,seen,source,intervention)""")
        for n,seen,source,i,raw,ident,decisions in rows.fetchall():
            primary=json.loads(decisions).get(raw,[]) if decisions else [ident]
            if set(primary)=={ident}:
                db.execute("""UPDATE catalog_intervention_conflict SET direct_id=?
                    WHERE nct=? AND seen=? AND source=? AND intervention=?""",(ident,n,seen,source,i))
    publish_inputs(db)
    finish_redirects(db)


def apply_names(db):
    """Publish canonical bindings and leave an unresolved occurrence NULL when its key conflicts."""
    prepare_names(db)
    rules={key:Target(ident,display,ref or "") if ident else None for key,ident,display,ref in
           db.execute("SELECT key,target,display,ref FROM registry_alias WHERE scope=''")}
    seeds=defaultdict(list)
    for key,kind,ref,old,ident,display,target_ref,method,status in db.execute(
            """SELECT key,kind,ref,original_id,molecule_id,display_name,target_ref,method,status
               FROM catalog_name_source ORDER BY id"""):
        seeds[key,kind].append((ref,old,ident,display,target_ref,method,status))
    targets,redirects={},defaultdict(set)
    updated=[]
    for (key,kind),rows in seeds.items():
        rule=rules.get(key) if kind=="single" else None
        claims={Target(ident,display,r) for _,_,ident,display,r,_,_ in rows if r}
        if rule and (rule.ref or rule.ident.startswith("CHEMBL")):
            claims.add(rule)
        has_rule=kind=="single" and key in rules
        blocked=has_rule and rule is None or bool(claims) and common_target(claims) is None
        internal_aliases={Target(mid(display,kind=kind),display) for _,old,i,display,r,_,_ in rows if old!=i and not r}
        for ref,old,ident,display,substance,method,status in rows:
            if blocked:
                target=Target(ident,display,substance) if substance else None
            elif claims:
                target=common_target(claims)
            elif has_rule:
                target=rule
            elif len(internal_aliases)==1:
                target=next(iter(internal_aliases))
            elif status=="ambiguous" or method.startswith("dictionary_"):
                target=None
            else:
                target=Target(mid(key,kind=kind),key)
            updated.append((key,kind,ref,target,method,status))
            redirects[old].add(target.ident if target else None)
            if target:
                targets[target.ident]=target
    db.executemany("""INSERT OR IGNORE INTO molecule VALUES(?,?,NULL,'single','normalized_name',NULL)""",
                   ((t.ident,t.display) for t in targets.values()))
    # Distinct direct reference rows stay distinct. Ambiguity on an unqualified row yields no ID.
    by_name=defaultdict(set)
    for key,kind,ref,target,method,status in updated:
        by_name[key,kind,ref].add(target.ident if target else None)
    db.executemany("""UPDATE name SET molecule_id=?,status=CASE WHEN ? IS NULL THEN 'identity_conflict'
        WHEN status='identity_conflict' THEN 'normalized_name' ELSE status END WHERE key=? AND kind=? AND ref=?""",
        ((ident,ident,*k) for k,v in by_name.items() for ident in [next(iter(v)) if len(v)==1 else None]))
    # A previous scoped UUID remains traceable through the current molecule table.
    db.executemany("UPDATE molecule SET redirect_to=? WHERE id=? AND ref IS NULL",
        ((dest if dest!=old else None,old) for old,values in redirects.items()
         for dest in [next(iter(values)) if len(values)==1 else None]))
    finish_redirects(db)


def finish_redirects(db):
    redirects=dict(db.execute("SELECT id,redirect_to FROM molecule WHERE redirect_to IS NOT NULL"))
    for old,first in redirects.items():
        dest,seen=first,{old}
        while dest in redirects:
            if dest in seen:
                raise ValueError("Cycle in molecule redirects")
            seen.add(dest)
            dest=redirects[dest]
        if first!=dest:
            db.execute("UPDATE molecule SET redirect_to=? WHERE id=?",(dest,old))
    db.execute("""UPDATE name SET molecule_id=m.redirect_to FROM molecule m WHERE name.molecule_id=m.id
        AND m.redirect_to IS NOT NULL AND name.ref=''""")
    if exists(db,"resolved_part"):
        db.execute("""INSERT OR IGNORE INTO resolved_part SELECT p.parent_name,m.redirect_to,p.job
            FROM resolved_part p JOIN molecule m ON m.id=p.molecule_id WHERE m.redirect_to IS NOT NULL""")
        db.execute("DELETE FROM resolved_part WHERE molecule_id IN (SELECT id FROM molecule WHERE redirect_to IS NOT NULL)")


def publish_inputs(db):
    db.execute("CREATE INDEX IF NOT EXISTS registry_input_seen ON registry_intervention_input(seen)")
    # The CT.gov feed may contain a new spelling outside the original six-year name inventory.
    from radar.catalog.registry_synonyms import reusable
    rows=db.execute("""SELECT DISTINCT i.key FROM registry_intervention_input i WHERE i.decision='empty'
        AND NOT EXISTS (SELECT 1 FROM name n WHERE n.key=i.key AND n.kind='single')
        ORDER BY i.key""")
    fresh=[(key,mid(key)) for key, in rows if reusable(key)]
    db.executemany("INSERT OR IGNORE INTO molecule VALUES(?,?,NULL,'single','normalized_name',NULL)",
                   ((ident,key) for key,ident in fresh))
    db.executemany("""INSERT OR IGNORE INTO name(key,scope,ref,kind,original_id,molecule_id,method,status)
        VALUES(?,'','','single',?,?,'registry','normalized_name')""",((k,i,i) for k,i in fresh))
    db.execute("""INSERT INTO catalog_name_source SELECT n.id,n.key,n.kind,n.ref,n.original_id,n.original_id,
        n.key,NULL,'registry','normalized_name' FROM name n WHERE n.method='registry' AND
        NOT EXISTS (SELECT 1 FROM catalog_name_source s WHERE s.key=n.key AND s.kind=n.kind)""")
    db.execute("DROP VIEW IF EXISTS registry_intervention_identity")
    db.execute("""CREATE VIEW registry_intervention_identity AS SELECT i.nct,i.seen,i.intervention,i.main,r.scope,i.mira_id,
        CASE WHEN c.nct IS NOT NULL THEN c.direct_id WHEN i.decision='mira' THEN i.mira_id WHEN i.decision='empty' THEN
          CASE WHEN a.key IS NOT NULL THEN a.target ELSE n.molecule_id END END AS molecule_id,
        CASE WHEN c.direct_id IS NOT NULL THEN 'mira_primary_conflicting_alias'
             WHEN c.nct IS NOT NULL THEN 'confirmed_reference_conflict'
             WHEN i.decision<>'empty' THEN i.decision ELSE coalesce(a.status,n.status,'unresolved') END AS decision
        FROM registry_intervention_input i JOIN registry_alias_revision r USING(nct,seen,source)
        LEFT JOIN catalog_intervention_conflict c USING(nct,seen,source,intervention)
        LEFT JOIN registry_alias a ON a.scope='' AND a.key=i.key
        LEFT JOIN name n ON n.key=i.key AND n.kind='single' AND n.ref='' AND n.scope=''
        WHERE (i.seen,i.source)=(SELECT x.seen,x.source FROM registry_alias_revision x WHERE x.nct=i.nct
          ORDER BY x.posted DESC,x.seen DESC,x.source DESC LIMIT 1)""")

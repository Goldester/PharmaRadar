"""Dated, study-reported synonyms. The FDA/NCI index and upstream MIRA stay independent."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import json
import re

from radar.catalog.molecule_catalog import dictionary_lookup, mid
from radar.catalog.molecule_normalization import (CLASS, MODIFIER, NONDRUG, REGIMEN, TARGET, description,
                                    generic, normalize, nonspecific_name, parse, scoped, surface)
from radar.catalog.unii_cards import CONTROL


DDL = """
CREATE TABLE IF NOT EXISTS registry_alias_revision(
 nct TEXT NOT NULL, seen TEXT NOT NULL, source TEXT NOT NULL, posted TEXT NOT NULL, scope TEXT NOT NULL,
 PRIMARY KEY(nct,seen,source)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS registry_alias_revision_date ON registry_alias_revision(nct,posted DESC,seen DESC,source DESC);
CREATE TABLE IF NOT EXISTS registry_alias_evidence(
 nct TEXT NOT NULL, seen TEXT NOT NULL, source TEXT NOT NULL, intervention TEXT NOT NULL,
 main TEXT NOT NULL, other_names TEXT NOT NULL, mira_ids TEXT NOT NULL, evidence TEXT NOT NULL,
 PRIMARY KEY(nct,seen,source,intervention),
 FOREIGN KEY(nct,seen,source) REFERENCES registry_alias_revision ON DELETE CASCADE) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS registry_alias_batch(
 source TEXT NOT NULL, batch TEXT NOT NULL, signature TEXT NOT NULL, PRIMARY KEY(source,batch)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS registry_alias_mira_decision(
 engine TEXT NOT NULL,label TEXT NOT NULL,ids TEXT NOT NULL,PRIMARY KEY(engine,label)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS registry_alias_card_hash(
 nct TEXT NOT NULL,seen TEXT NOT NULL,source TEXT NOT NULL,sha TEXT NOT NULL,PRIMARY KEY(nct,seen,source),
 FOREIGN KEY(nct,seen,source) REFERENCES registry_alias_revision ON DELETE CASCADE) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS registry_alias(
 scope TEXT NOT NULL, key TEXT NOT NULL, target TEXT, display TEXT, ref TEXT, status TEXT NOT NULL,
 PRIMARY KEY(key,scope)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS registry_intervention_input(
 nct TEXT NOT NULL, seen TEXT NOT NULL, source TEXT NOT NULL, intervention TEXT NOT NULL,
 main TEXT NOT NULL, key TEXT NOT NULL, mira_id TEXT, decision TEXT NOT NULL,
 PRIMARY KEY(nct,seen,source,intervention),
 FOREIGN KEY(nct,seen,source) REFERENCES registry_alias_revision ON DELETE CASCADE) WITHOUT ROWID;
CREATE VIEW IF NOT EXISTS registry_intervention_identity AS
 SELECT i.nct,i.seen,i.intervention,i.main,r.scope,i.mira_id,
 CASE WHEN i.decision='mira' THEN i.mira_id WHEN i.decision='empty' THEN a.target END AS molecule_id,
 CASE WHEN i.decision<>'empty' THEN i.decision ELSE coalesce(a.status,'unresolved') END AS decision
 FROM registry_intervention_input i JOIN registry_alias_revision r USING(nct,seen,source)
 LEFT JOIN registry_alias a ON a.scope='' AND a.key=i.key
 WHERE (i.seen,i.source)=(SELECT x.seen,x.source FROM registry_alias_revision x
 WHERE x.nct=i.nct ORDER BY x.posted DESC,x.seen DESC,x.source DESC LIMIT 1);
"""


def scope_for(lead, nct):
    return "sponsor:" + surface(lead) if lead and lead.strip() else "study:ClinicalTrials.gov/" + nct


def active(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='registry_alias'").fetchone())


def reusable(key):
    if (sum(c.isalnum() for c in key) < 4 or generic(key) or nonspecific_name(key) or CLASS.fullmatch(key) or TARGET.fullmatch(key)
            or REGIMEN.search(key) or NONDRUG.search(key) or MODIFIER.search(key) or description(key)):
        return False
    if re.search(r"\b(?:dose|level|arm|group|cohort|phase|study|drug|product|injection|tablet|agent|treatment)\b", key):
        return False
    return bool(scoped(key) or re.fullmatch(r"[^\W\d_][\w' -]{2,62}", key) and len(key.split()) <= 3)


@dataclass(frozen=True)
class Target:
    ident: str
    display: str
    ref: str = ""


class EvidenceBuilder:
    def __init__(self, db, typed, names, bridge):
        self.lookup = dictionary_lookup(db)
        self.preferred = dict(db.execute("SELECT ref,preferred FROM reference"))
        self.typed, self.names, self.bridge = typed, names, bridge
        self.label = lru_cache(maxsize=400000)(self._label)

    def _label(self, raw):
        state, parts = parse(raw, self.lookup, True)
        if state != "single" or len(parts) != 1 or CONTROL.search(raw):
            return None
        p = parts[0]
        if p.basis.startswith("dictionary_") or p.kind != "single":
            return None
        return normalize(raw), p.ref

    def assess(self, main, aliases, local=None):
        """Evidence only ever comes from *one* intervention. No learned rule is an input."""
        raw = list(dict.fromkeys([main, *aliases]))
        if len(raw) < 2:
            return []
        parsed = [self.label(s) for s in raw]
        keys = sorted({p[0] for p in parsed if p and reusable(p[0])})
        if not keys:
            return []
        decisions, refs = set(), set()
        unassigned=set()
        for label, part in zip(raw, parsed):
            query = label.lower()
            hits = set(self.typed.get(query, ())) | set((local or {}).get(query, ()))
            hits = {h for h in hits if h in self.names}
            decisions.update(hits)
            if not hits and part and not part[1]:
                unassigned.add(part[0])
            if part and part[1]:
                refs.add(part[1])
        bridged = {self.bridge[r] for r in refs if r in self.bridge}
        chemicals = decisions | bridged
        conflict = len(chemicals) > 1 or len(refs) > 1
        if any(p is None for p in parsed):
            # Opaque mixtures, placebos and classes cannot teach a relationship.
            return [(k, "", "", "", "conflict") for k in keys if k in unassigned] if conflict else []
        if conflict:
            return [(k, "", "", "", "conflict") for k in keys if k in unassigned]
        if chemicals:
            ident, = chemicals
            name, ref, basis = self.names[ident], next(iter(refs)) if refs else "", "MIRA" if decisions else "structure_bridge"
        elif refs:
            ref, = refs
            ident, name, basis = mid("", ref=ref), self.preferred[ref], "reference"
        else:
            # An explicit pair can also establish an identity without an external ID.
            root = parsed[0][0]
            if any(p[0] not in keys for p in parsed):
                return []
            return [(k,root,root,"","registry_local") for k in keys]
        return [(k, ident, name, ref, basis) for k in keys]


def common_target(targets):
    """Reconcile direct evidence, including a ChEMBL ID explicitly paired with the same UNII."""
    if None in targets or len({t.ref for t in targets if t.ref}) > 1:
        return None
    chembl = {t.ident for t in targets if t.ident.startswith("CHEMBL")}
    if len(chembl) == 1:
        ident, = chembl
        refs = {t.ref for t in targets if t.ident == ident and t.ref}
        all_refs = {t.ref for t in targets if t.ref}
        if len(all_refs) == 1:
            # Two declarations can meet on a code, with the ChEMBL and UNII in different cards.
            refs = all_refs
        if any(t.ident != ident and not (t.ref in refs and t.ident == mid("", ref=t.ref))
               for t in targets):
            return None
        if len(all_refs) == 1:
            ref, = all_refs
            return Target(ident, min((t.display for t in targets if t.ident == ident), key=lambda s:(s==ident,s)), ref)
        targets = {t for t in targets if t.ident == ident}
    if len({t.ident for t in targets}) != 1:
        return None
    return min(targets, key=lambda t: (not t.ref, t.ref, t.display==t.ident, t.display))


def dated_evidence(db, days, *, dated_only=False):
    """Read the revision ledger once for a sequence of historical snapshots.

    Votes are sets. For identical declarations from several trials only the earliest
    active observation can influence the canonical name of an unanchored group.
    """
    from itertools import groupby
    from operator import itemgetter
    dates=sorted(set(days))
    facts={day:{} for day in dates}
    evidence=groupby(db.execute("""SELECT nct,seen,source,evidence FROM registry_alias_evidence
        ORDER BY nct,seen,source,intervention"""),key=itemgetter(0))
    revisions=groupby(db.execute("""SELECT nct,posted,seen,source FROM registry_alias_revision
        INDEXED BY registry_alias_revision_date ORDER BY nct"""),key=itemgetter(0))
    current=next(evidence,None)
    for nct,versions in revisions:
        if current is None:
            break
        if nct!=current[0]:
            continue
        by_revision=defaultdict(set)
        for _,seen,source,payload in current[1]:
            by_revision[seen,source].add(payload)
        current=next(evidence,None)
        ordered=sorted(((max(seen,posted) if dated_only else seen,seen,posted,source) for _,posted,seen,source in versions))
        index=0
        best=None
        for day in dates:
            while index<len(ordered) and ordered[index][0]<=day:
                _,seen,posted,source=ordered[index]
                candidate=(posted,seen,source)
                if best is None or candidate>best:
                    best=candidate
                index+=1
            if best:
                _,seen,source=best
                active=facts[day]
                for payload in by_revision.get((seen,source),()):
                    if payload not in active or seen<active[payload]:
                        active[payload]=seen
    if current is not None:
        raise ValueError("Alias evidence without its revision")
    return facts


def registry_index(db, day="9999-12-31", evidence=None, *, dated_only=False):
    # Only the last available posted version of a trial can vote. An amendment with no aliases withdraws its vote.
    sql = """WITH trials AS MATERIALIZED (SELECT DISTINCT nct FROM registry_alias_evidence WHERE seen<=?),
      latest AS MATERIALIZED (SELECT t.nct,(SELECT json_array(r.seen,r.source) FROM registry_alias_revision r
        WHERE r.nct=t.nct AND r.seen<=?2 ORDER BY r.posted DESC,r.seen DESC,r.source DESC LIMIT 1) AS v FROM trials t)
      SELECT e.evidence,e.seen FROM latest l JOIN registry_alias_evidence e
      ON e.nct=l.nct AND e.seen=json_extract(l.v,'$[0]') AND e.source=json_extract(l.v,'$[1]')"""
    votes, neighbours, primary = defaultdict(set), defaultdict(set), {}
    from radar.catalog.catalog_identity import exists
    bridges={r:Target(i,d,r) for r,i,d in db.execute("SELECT ref,ident,display FROM catalog_ref_bridge")} if exists(db,"catalog_ref_bridge") else {}
    if dated_only:
        sql=sql.replace("r.seen<=?2","r.seen<=?2 AND r.posted<=?2")
    if not dated_only and exists(db,"catalog_name_source"):
        for key,ident,name,ref in db.execute("""SELECT DISTINCT key,molecule_id,display_name,target_ref
                FROM catalog_name_source WHERE kind='single' AND target_ref IS NOT NULL"""):
            votes[key].add(bridges.get(ref,Target(ident,name,ref)))
    if exists(db,"catalog_spelling_anchor"):
        for key,ident,name in db.execute("SELECT key,ident,display FROM catalog_spelling_anchor WHERE seen<=?",(day,)):
            votes[key].add(Target(ident,name))
    # Raw direct decisions on the latest CT.gov cards also constrain reusable spelling matches.
    valid_input=("NOT EXISTS (SELECT 1 FROM catalog_intervention_conflict c WHERE "
                 "(c.nct,c.seen,c.source,c.intervention)=(i.nct,i.seen,i.source,i.intervention))"
                 if exists(db,"catalog_intervention_conflict") else "1")
    first=db.execute("SELECT min(seen) FROM registry_intervention_input").fetchone()[0]
    if first and first<=day:
        posted_guard="AND r.posted<=?2" if dated_only else ""
        for key,ident in db.execute(f"""SELECT DISTINCT i.key,i.mira_id FROM registry_intervention_input i WHERE
                i.decision='mira' AND i.seen<=? AND {valid_input} AND (i.seen,i.source)=(SELECT r.seen,r.source FROM registry_alias_revision r
                WHERE r.nct=i.nct AND r.seen<=?2 {posted_guard} ORDER BY r.posted DESC,r.seen DESC,r.source DESC LIMIT 1)""",(day,day)):
            if reusable(key):
                votes[key].add(Target(ident,ident))
    for facts, seen in (db.execute(sql, (day,day)) if evidence is None else evidence.items()):
        facts = json.loads(facts)
        # Retain the asserted equality even when an intervention already has a reference.
        # Another card may later give one of its synonyms a more specific external ID.
        anchored = [key for key, ident, _, _, basis in facts if ident and basis != "registry_local"]
        for key in anchored[1:]:
            neighbours[anchored[0]].add(key)
            neighbours[key].add(anchored[0])
        for key, ident, display, ref, basis in facts:
            if basis == "registry_local":
                neighbours[key].add(ident)
                neighbours[ident].add(key)
                primary[ident] = min(seen, primary.get(ident, seen))
                continue
            if ref in bridges:
                votes[key].add(bridges[ref])
            votes[key].add(Target(ident,display,ref) if ident else None)
    result = {key: common_target(values) for key,values in votes.items()}
    ambiguous = {key for key, target in result.items() if target is None}
    visited=set()
    for start in neighbours:
        if start in visited or start in ambiguous:
            continue
        group, pending = set(), [start]
        while pending:
            node=pending.pop()
            if node not in group:
                group.add(node)
                pending.extend(neighbours[node]-group-ambiguous)
        visited.update(group)
        anchors = {t for k in group for t in votes.get(k, ())}
        if not anchors and any(neighbours[k] & ambiguous for k in group):
            anchor = None
        elif not anchors:
            key = min((k for k in group if k in primary), key=lambda k: (primary[k], k))
            anchor = Target(mid(key), key)
        else:
            anchor = common_target(anchors)
        for k in group:
            # An unresolved code/code chain cannot overturn an independently anchored name.
            direct = result.get(k)
            if anchor and direct and direct.ref:
                result[k] = Target(anchor.ident, anchor.display, direct.ref)
            elif anchor or k not in result:
                result[k] = anchor
    return {("", key): target for key, target in result.items()}


def publish_index(db):
    values = registry_index(db)
    db.execute("DELETE FROM registry_alias")
    db.executemany("INSERT INTO registry_alias VALUES(?,?,?,?,?,?)", (
        (scope,key,v.ident if v else None,v.display if v else None,v.ref if v else None,
         "confirmed" if v else "conflict") for (scope,key),v in values.items()))
    return len(values), sum(v is None for v in values.values())

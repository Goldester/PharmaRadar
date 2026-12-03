"""Build a searchable UI projection from V2 links. No V1 identity joins."""

from collections import defaultdict
from contextlib import closing
from zipfile import ZipFile
import polars as pl

from phase_rank import extract
from . import catalog
from .packages import digest


def project(folder, raw, archive, links, maximum, day, paths, emit, pending=None):
    needs_review = defaultdict(list)
    if pending is not None:
        for nct, name in pending.iter_rows():
            needs_review[nct].append(name)
    titles = {}
    if archive:
        with ZipFile(archive) as z:
            titles = dict(extract.table(z, "studies", "brief_title").iter_rows())
    origin = "AACT"
    if (raw / "titles.parquet").is_file():
        titles.update(pl.read_parquet(raw / "titles.parquet").select("nct_id", "brief_title").iter_rows())
        origin = "ClinicalTrials.gov + AACT" if archive else "ClinicalTrials.gov"
    emit("Индексирую протоколы и доказательства идентификации")
    names, by_trial = {}, defaultdict(list)
    aliases = defaultdict(dict)
    owners = defaultdict(set)
    phases = dict(maximum.iter_rows())
    changes = defaultdict(list)
    transitions = defaultdict(list)
    audit = paths["assets"] / "reports/identity_fallback_v2/changed_interventions.parquet"
    if (
        str(day) == "2026-09-01"
        and audit.is_file()
        and digest(audit) == "389672b8e8a8fd0d4192c60ce573964a3d7b090016c2a7891f6c95d46fb26d19"
    ):
        for r in pl.read_parquet(audit).iter_rows(named=True):
            if not {"old_id", "new_id", "raw", "new_method", "nct_id"} <= r.keys():
                break
            e = {k: r[k] for k in ("old_id", "new_id", "raw", "new_method", "nct_id")}
            transitions[r["nct_id"]].append(e)
            for mid in {r["old_id"], r["new_id"]} - {None, ""}:
                changes[mid].append(e)
    arms = defaultdict(set)
    for nct, drug in pl.read_parquet(raw / "arms.parquet", columns=["nct_id", "name"]).iter_rows():
        if drug:
            arms[nct].add(drug)
    summary = defaultdict(lambda: [0, set(), set()])
    with closing(catalog.create(folder / "catalog.sqlite")) as db:
        db.execute("PRAGMA cache_size=-131072")
        for r in links.sort("molecule_id", "nct_id").iter_rows(named=True):
            mid, nct = r.pop("molecule_id"), r.pop("nct_id")
            label = r.pop("display")
            names[mid] = min(label, names.get(mid, label))
            role = r["role"]
            by_trial[nct].append(
                (
                    mid,
                    role == "investigational"
                    and r.get("entity_kind", "named_intervention") == "named_intervention",
                )
            )
            for term in (r.get("raw_names") or []) + (r.get("source_aliases") or []):
                if term:
                    owners[term.casefold()].add(mid)
                    aliases[mid][term] = [None, origin + " " + nct]
            for term in r.get("title_codes") or []:
                owners[term.casefold()].add(mid)
                aliases[mid][term]=[None,origin+" · заголовок и лекарственная форма · "+nct]
            db.execute("INSERT INTO link VALUES(?,?,?)", (mid, nct, catalog.dump(r)))
        studies = pl.read_parquet(raw / "studies.parquet")
        for i, rec in enumerate(studies.iter_rows(named=True), 1):
            nct = rec["nct_id"]
            leads, conditions = rec["leads"] or [], rec["conditions"] or []
            for mid, investigational in by_trial.pop(nct, []):
                if investigational:
                    summary[mid][0] += 1
                    summary[mid][1].update(leads)
                    summary[mid][2].update(conditions)
            if nct in transitions:
                rec["identity_v2"] = transitions[nct]
            if nct in needs_review:
                rec["awaiting_mira"] = needs_review[nct]
            catalog.insert_study(
                db,
                dict(
                    nct_id=nct,
                    title=titles.get(nct) or nct,
                    posted=rec["study_first_posted_date"],
                    phase=rec["phase"] or "",
                    status=rec["overall_status"] or "",
                    sponsor=", ".join(leads),
                    conditions=conditions,
                    interventions=sorted(arms.pop(nct, [])),
                    url="https://clinicaltrials.gov/study/" + nct,
                    record={k: v for k, v in rec.items() if v is not None},
                ),
            )
            if i % 10000 == 0:
                emit(f"Индекс протоколов · {i:,} из {len(studies):,}")
        if by_trial:
            raise ValueError("Orphan links")
        for mid in sorted(names):
            terms = {k: v for k, v in aliases[mid].items() if len(owners[k.casefold()]) == 1}
            card = dict(
                aliases=terms,
                external_ids={mid: ["MIRA"]} if mid.startswith("CHEMBL") else {},
                source=f"{origin} · {day} · MIRA 26.09 + V2. Фаза и число исследований учитывают исследуемую роль.",
                changes_v2=changes[mid],
                catalog_release=str(day),
            )
            catalog.insert_molecule(db, mid, names[mid], phases.get(mid), *summary[mid], card)
        db.commit()

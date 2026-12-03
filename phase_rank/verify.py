"""Independent replay of labels, exported metrics, raw registry spot checks and model serialization."""
import argparse
import bisect
from collections import defaultdict
import csv
from datetime import date
import io
import json
import math
from pathlib import Path
import re
import tempfile
import zipfile

from .extract import DATE, NCT, PACKAGE, ROOT, sha, write_json
import polars as pl


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compare_rankings(reference, replay):
    """Compare rank and evidence exactly; allow roundoff in CatBoost's probability only."""
    largest_delta = 0.0
    with reference.open(encoding="utf-8-sig", newline="") as original, replay.open(encoding="utf-8-sig", newline="") as computed:
        expected_rows, actual_rows = csv.DictReader(original), csv.DictReader(computed)
        require(expected_rows.fieldnames and expected_rows.fieldnames == actual_rows.fieldnames and "score" in expected_rows.fieldnames,
                "Ranking columns differ")
        for index, (expected, actual) in enumerate(zip(expected_rows, actual_rows, strict=True), start=1):
            before, after = float(expected.pop("score")), float(actual.pop("score"))
            require(actual == expected, f"Ranking or evidence differs at row {index}: {actual} != {expected}")
            delta = abs(before - after)
            require(0 <= before <= 1 and 0 <= after <= 1 and delta <= 8 * math.ulp(before),
                    f"Model probability differs at row {index}: {after!r} != {before!r}")
            largest_delta = max(largest_delta, delta)
    return largest_delta


def check_labels(out):
    keys=["as_of","molecule_id","baseline_phase","horizon_end","mature","y","original_version_hit","event_nct","event_phase"]
    panel=pl.read_parquet(out/"panel.parquet",columns=keys)
    require(panel.select("molecule_id","as_of").n_unique()==len(panel),"Duplicate molecule/date")
    events=pl.read_parquet(out/"registrations.parquet")
    require(events.select("molecule_id",NCT).n_unique()==len(events),"Duplicate registration")
    by_id=defaultdict(list)
    for mid,post,nct,seen,phase,original in events.select("molecule_id",DATE,NCT,"observed_on","phase_value","original_version").iter_rows():
        by_id[mid].append((post,nct,seen,phase,original))
    for seq in by_id.values():
        seq.sort()
    days=set(panel["as_of"])
    positive=mature_n=0
    for d,mid,phase,end,observed,y,strict,first,new_phase in panel.iter_rows():
        require(end==date(d.year+2,d.month,d.day) and observed==(end in days),"Observation calendar mismatch")
        if not observed:
            require(y is None and first is None and strict is None,"Censored sample labeled")
            continue
        seq=by_id.get(mid,[])
        lo,hi=bisect.bisect_left(seq,(d,"\uffff")),bisect.bisect_left(seq,(end,"\uffff"))
        hits=[v for v in seq[lo:hi] if v[2]<=end and v[3]>phase]
        require(bool(hits)==bool(y) and any(v[4] for v in hits)==bool(strict),"Label mismatch")
        require((hits[0][1] if hits else None)==first and (hits[0][3] if hits else None)==new_phase,"Wrong first evidence")
        positive+=int(y)
        mature_n+=1
    return dict(rows=len(panel),mature=mature_n,positive=positive,unique_registration_pairs=len(events))


def raw_rows(archive, table, wanted, fields):
    with archive.open(table+".txt") as raw, io.TextIOWrapper(raw,encoding="utf-8-sig",newline="") as stream:
        reader=csv.reader(stream,delimiter="|")
        header=next(reader)
        ni=header.index(NCT)
        indices=[header.index(f) for f in fields]
        for r in reader:
            if r[ni] in wanted:
                yield r[ni],tuple(r[i] for i in indices)


def raw_audit(out,archives):
    csv.field_size_limit(32_000_000)
    registry=json.loads((out/"cohort.json").read_bytes())
    dates=[x["date"] for x in registry["snapshots"]]
    last=date.fromisoformat(dates[-1])
    panel=pl.read_parquet(out/"panel.parquet",columns=["as_of","molecule_id","trials","median_enrollment",
        "countries","lead_sponsors","results_posted","days_since_last_post","baseline_phase","current_max_phase"])
    linked=pl.read_parquet(out/"latest_links.parquet")
    require(linked.select("molecule_id",NCT).n_unique()==len(linked),"Double counted arm in latest snapshot")
    samples=(panel.filter((pl.col("as_of")==last)&(pl.col("trials")==1)&pl.col("median_enrollment").is_not_null())
             .join(linked,on="molecule_id").with_columns(pl.col("molecule_id").hash(seed=122).alias("sample_order"),
                 pl.col("molecule_id").str.starts_with("CHEMBL").alias("chembl"))
             .sort("sample_order").group_by("chembl").head(6).to_dicts())
    wanted={r[NCT] for r in samples}
    with zipfile.ZipFile(archives/(last.strftime("%Y%m%d")+"_flat.zip")) as z:
        values=dict(raw_rows(z,"studies",wanted,["study_first_posted_date","results_first_posted_date","enrollment","phase"]))
        countries=defaultdict(set)
        for n,(country,removed) in raw_rows(z,"countries",wanted,["name","removed"]):
            if country and removed.lower() not in {"true","t","1"}:
                countries[n].add(country)
        leads=defaultdict(set)
        for n,(name,role) in raw_rows(z,"sponsors",wanted,["name","lead_or_collaborator"]):
            if name and role.lower()=="lead":
                leads[n].add(name.lower())
        arm_types={(n,g):t.upper().replace(" ","_") for n,(g,t) in raw_rows(z,"design_groups",wanted,["id","group_type"])}
        roles=defaultdict(set)
        for n,(g,i) in raw_rows(z,"design_group_interventions",wanted,["design_group_id","intervention_id"]):
            roles[n,i].add(arm_types.get((n,g)))
        drugs=defaultdict(list)
        for n,(i,raw) in raw_rows(z,"interventions",wanted,["id","name"]):
            drugs[n].append((raw,roles[n,i]))
    audit=[]
    for r in samples:
        n=r[NCT]
        posted,res,enrol,phase=values[n]
        require((last-date.fromisoformat(posted)).days==r["days_since_last_post"],n+" registration age")
        require(float(enrol)==r["median_enrollment"] and len(countries[n])==r["countries"] and len(leads[n])==r["lead_sponsors"],
                n+" patients/countries/sponsors")
        require(int(bool(res and res<=dates[-1]))==r["results_posted"],n+" results visibility")
        require(any(raw in r["raw_names"] and assigns=={"EXPERIMENTAL"} for raw,assigns in drugs[n]),n+" arm attribution")
        phase_numbers=re.findall(r"phase[ _]*([1-4])",phase.lower())
        if phase_numbers:
            val=0.5 if "early" in phase.lower() else float(max(phase_numbers))
            require(val==r["current_max_phase"], n+" phase")
        audit.append(dict(nct=n,molecule_id=r["molecule_id"],names=r["raw_names"],enrollment=int(enrol),
                          countries=len(countries[n]),leads=len(leads[n]),phase=phase,posted=posted))
    return sorted(audit,key=lambda r:r["nct"])


def event_audit(out,archives):
    """Trace leading held-out hits back to the registry archive in which they first appeared."""
    preds=pl.read_parquet(out/"validation_predictions.parquet")
    last=preds["as_of"].max()
    positive=(preds.filter((pl.col("as_of")==last)&(pl.col("y")==1)).sort("catboost",descending=True).head(3)
              .select("molecule_id",pl.col("event_nct").alias(NCT),"baseline_phase"))
    selected=positive.join(pl.read_parquet(out/"registrations.parquet"),on=["molecule_id",NCT],validate="1:1")
    result=[]
    for (seen,),group in selected.group_by("observed_on"):
        wanted=set(group[NCT])
        with zipfile.ZipFile(archives/(seen.strftime("%Y%m%d")+"_flat.zip")) as z:
            records=dict(raw_rows(z,"studies",wanted,[DATE,"phase"]))
            roles={(n,g):t.upper() for n,(g,t) in raw_rows(z,"design_groups",wanted,["id","group_type"])}
            attached=defaultdict(set)
            for n,(g,i) in raw_rows(z,"design_group_interventions",wanted,["design_group_id","intervention_id"]):
                attached[n,i].add(roles.get((n,g)))
            names=defaultdict(set)
            for n,(i,raw) in raw_rows(z,"interventions",wanted,["id","name"]):
                if attached[n,i]=={"EXPERIMENTAL"}:
                    names[n].add(raw)
        for r in group.to_dicts():
            n=r[NCT]
            post,phase=records[n]
            value=max(float(x) for x in re.findall(r"phase[ _]*([1-4])",phase.lower()))
            require(r[DATE].isoformat()==post and last<r[DATE]<=seen and value==r["phase_value"] and value>r["baseline_phase"],
                    "Registry event date or phase mismatch for "+n)
            require(set(r["raw_names"]) & names[n],"No matching original experimental-arm intervention for "+n)
            result.append(dict(nct=n,molecule_id=r["molecule_id"],baseline_phase=r["baseline_phase"],new_phase=value,
                          first_posted=post,first_snapshot=seen.isoformat(),raw_names=r["raw_names"]))
    return sorted(result,key=lambda r:r["first_posted"])


def caplacizumab_trace(out,archives):
    from radar.catalog.molecule_catalog import CATALOG, dictionary_lookup, mid, readonly
    from radar.catalog.molecule_normalization import parse
    state=ROOT/"Mira/release-state"
    generation=(state/"CURRENT_VALIDATED").read_text("ascii").strip()
    folder=state/"validated"/generation
    trial="NCT03172208"
    inventory=pl.read_parquet(folder/"studies.parquet",columns=["id"])
    reports=(pl.read_parquet(folder/"clinical_report.parquet",columns=["id","drugs"])
             .explode("drugs",empty_as_null=True).unnest("drugs")
             .filter(pl.col("drugFromSource").str.contains("(?i)caplacizumab")).sort("drugFromSource","id"))
    links=pl.read_parquet(out/"latest_links.parquet").filter(pl.col(NCT)==trial)
    with zipfile.ZipFile(archives/"20260901_flat.zip") as z:
        raw_names=sorted({raw for _,(raw,) in raw_rows(z,"interventions",{trial},["name"]) if raw.lower().startswith("caplacizumab dose ")})
    require(len(raw_names)==4,"Unexpected source formulations for the historical caplacizumab case")
    require(links.height==1 and links["molecule_id"][0]=="CHEMBL2109624","Review historical caplacizumab role/identity")
    legacy=[]
    with readonly(CATALOG) as db:
        lookup=dictionary_lookup(db)
        for raw in raw_names:
            status,parts=parse(raw,lookup,True)
            require(status=="single" and len(parts)==1 and not parts[0].ref,"Unexpected legacy input")
            part=parts[0]
            legacy.append(dict(raw=raw,legacy_key=part.key,legacy_ref=part.ref or None,
                               fallback_id_before_qualifier_fix=mid(part.key,ref=part.ref)))
    keys=[s.lower() for s in raw_names]
    historical=pl.read_parquet(out/"historical_mira.parquet").filter(pl.col("label").is_in(keys)).sort("label")
    require(set(historical["label"])==set(keys),"Missing primary pass on caplacizumab dose formulations")
    return dict(generation=generation, direct_mira_assignments=reports.select("id","drugFromSource","drugId").to_dicts(),
                archive_nct=trial,in_mira_inventory=trial.lower() in set(inventory["id"]),
                historical_fallback=legacy,full_aact_mira_assignments=historical.to_dicts(), corrected_link=links.to_dicts()[0])


def historical_coverage(out,archives):
    """Read all original primary/alternative name fields independently with Python's CSV reader."""
    from radar.catalog.unii_aact import rows
    csv.field_size_limit(32_000_000)
    manifest=json.loads((PACKAGE/"archives.json").read_bytes())
    meta=json.loads((out/"historical_mira.json").read_bytes())
    decisions=pl.read_parquet(out/"historical_mira.parquet")
    published=pl.read_parquet(out/"mira_spellings.parquet")
    require(sha(out/"historical_mira.parquet")==meta["decisions_sha256"] and
            sha(out/"mira_spellings.parquet")==meta["spellings_sha256"] and
            sha(out/"historical_mira_ner.parquet")==meta["ner_evidence"]["artifact_sha256"],"Primary MIRA receipt mismatch")
    valid=set(pl.read_parquet(ROOT/"Mira/data/26.09/drug_molecule/00000000.parquet",columns=["id"])["id"])
    typed={}
    for q,raw,ids,invalid in decisions.select("label","raw_ids","typed_ids","invalid_ids").iter_rows():
        require(set(ids)==set(raw)&valid and set(invalid)==set(raw)-valid,"Typed-ID mismatch")
        typed[q]=set(ids)
    expected=set(published.select("raw","field").iter_rows())
    seen=set()
    for entry in manifest:
        path=archives/(entry["date"].replace("-","")+"_flat.zip")
        with zipfile.ZipFile(path) as z:
            drugs=set()
            for n,i,kind,name in rows(z,"interventions","nct_id id intervention_type name"):
                if re.sub(r"[ -]+","_",kind.strip().upper()) in {"DRUG","BIOLOGICAL","COMBINATION_PRODUCT"}:
                    drugs.add((n,i))
                    if name.strip():
                        seen.add((name,"primary"))
            for n,i,name in rows(z,"intervention_other_names","nct_id intervention_id name"):
                if (n,i) in drugs and name.strip():
                    seen.add((name,"alias"))
    require(seen==expected and set(published["label"])==set(typed) and len(typed)==len(decisions),
            "Historical MIRA failed full primary/alias coverage")
    state=ROOT/"Mira/release-state"
    base=state/"validated"/(state/"CURRENT_VALIDATED").read_text("ascii").strip()
    original=(pl.read_parquet(base/"clinical_report.parquet",columns=["drugs"]).explode("drugs",empty_as_null=True)
              .unnest("drugs").drop_nulls("drugFromSource").select("drugFromSource","drugId").unique())
    old=defaultdict(set)
    for raw,chem in original.iter_rows():
        ids=old[raw]
        if chem: ids.add(chem)
    overlap=old.keys() & typed.keys()
    diffs=[dict(label=k,published=sorted(old[k]),historical=sorted(typed[k])) for k in sorted(overlap) if old[k]!=typed[k]]
    cohort=json.loads((out/"cohort.json").read_bytes())
    wrong=sum(s["identity_routes"]["fallback_despite_mira_candidate"] for s in cohort["snapshots"])
    require(wrong==0,"Legacy called on a mapped intervention")
    return dict(archives=len(manifest),raw_spelling_field_pairs=len(seen),all_mapper_queries=len(typed),
                previous_validated_overlap=len(overlap),previous_exact_id_set_agreement=len(overlap)-len(diffs),
                previous_disagreements=len(diffs),previous_disagreement_examples=diffs[:10],
                missing_primary_or_alias=0,invalid_ids_in_typed_output=0,fallback_despite_candidate=wrong)


def verify(out,archives=None):
    from .train import score
    audit=dict(labels=check_labels(out))
    meta=json.loads((out/"model.json").read_bytes())
    measures=json.loads((out/"metrics.json").read_bytes())
    preds=pl.read_parquet(out/"validation_predictions.parquet")
    require(preds.select("molecule_id","as_of").n_unique()==preds.height,"Duplicate held-out prediction")
    for fold in measures["folds"]:
        d=date.fromisoformat(fold["as_of"])
        require(date.fromisoformat(fold["train_labels_through"])<=d and all(date.fromisoformat(s)<d for s in fold["train_cutoffs"]),
                "Fold overlap")
        group=preds.filter(pl.col("as_of")==d)
        for name,r in fold["methods"].items():
            bins=(group.group_by(name).agg(pl.len().alias("n"),pl.col("y").cast(pl.Int64).sum().alias("pos")).sort(name,descending=True))
            total=tp=0
            ap=top=0.
            for n,p in bins.select("n","pos").iter_rows():
                top+=min(max(20-total,0),n)*p/n
                total+=n
                tp+=p
                ap+=p*tp/total
            require(tp==r["positive"] and total==r["n"] and abs(ap/tp-r["ap"])<1e-10 and abs(top-r["hits20"])<1e-10,
                    f"Metric mismatch {d} {name}")
    audit["replayed_date_method_pairs"]=len(measures["folds"])*len(measures["macro"])
    audit["held_out_rows"]=preds.height
    with tempfile.TemporaryDirectory() as temp:
        replay=Path(temp)/"score.csv"
        score(out,out/"panel.parquet",date.fromisoformat(meta["score_date"]),replay)
        audit["ranking_max_score_difference"] = compare_rankings(out/"latest_ranking.csv", replay)
        audit["ranking_replay_sha256"] = sha(replay)
    audit["ranking_reference_sha256"] = sha(out/"latest_ranking.csv")
    if archives:
        audit["historical_mira_coverage"]=historical_coverage(out,archives)
        audit["raw_registry_checks"]=raw_audit(out,archives)
        audit["held_out_events_in_original_archives"]=event_audit(out,archives)
        audit["caplacizumab_identity"]=caplacizumab_trace(out,archives)
    return audit


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path,default=PACKAGE/"artifacts")
    cli.add_argument("--archives",type=Path)
    cli.add_argument("--save",type=Path)
    a=cli.parse_args()
    audit=verify(a.out,a.archives)
    if a.save:
        write_json(a.save,audit)
    print(json.dumps(audit,indent=2,ensure_ascii=False))

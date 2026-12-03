"""Build molecule/date rows plus independent new-registration evidence and calendar maturity."""
import argparse
from datetime import date
from functools import lru_cache
import json
from pathlib import Path

from .extract import CACHE, DATE, NCT, PACKAGE, UPDATED, check_unique, sha, write_json
from .features import ID, META, aggregate, prepare_trials
from .identity import Identities, classify_roles, molecular_programs
from radar.catalog.molecule_normalization import nonspecific_name, parse
from radar.catalog.unii_cards import CONTROL
import polars as pl


OUT = PACKAGE / "artifacts"


def horizon(day):
    try:
        return day.replace(year=day.year+2)
    except ValueError:  # Feb 29
        return day.replace(year=day.year+2, day=28)


@lru_cache(maxsize=400000)
def literal_name(raw):
    # No reference dictionary, external IDs, edges from another study or future spellings.
    key = " ".join(raw.casefold().split())
    if CONTROL.search(raw):
        return None, "control"
    state, parts = parse(raw, lambda *_: ("",""), True)
    if state != "single" or len(parts)!=1 or nonspecific_name(parts[0].key):
        return None, state
    return key, "literal"


def literal_links(arms, studies, normalizer_version=1):
    tbl = pl.DataFrame([(n,*literal_name(n)) for n in arms["name"].unique()], orient="row",
                       schema={"name":pl.String,"molecule_id":pl.String,"method":pl.String})
    rows = arms.join(tbl,on="name").with_columns(pl.col(ID).alias("display"),pl.lit(False).alias("mira_nct_agrees"))
    return classify_roles(rows,normalizer_version)


def registrations(trials, links, prev, day, seen_nct):
    new = trials.filter((pl.col(DATE)>prev) & (pl.col(DATE)<=day)).select(
        NCT,DATE,UPDATED,"phase_value","phase")
    if seen_nct:
        new = new.filter(~pl.col(NCT).is_in(seen_nct))
    return (molecular_programs(links).join(new,on=NCT).drop_nulls("phase_value")
            .with_columns(pl.lit(day).alias("observed_on"),(pl.col(DATE)==pl.col(UPDATED)).fill_null(False).alias("original_version"))
            .select(ID,NCT,DATE,"observed_on","phase_value","phase","original_version","mira_nct_agrees","raw_names"))


def label_panel(frame, events, days):
    pieces = []
    for d in days:
        block = frame.filter(pl.col("as_of")==d)
        end = horizon(d)
        mature = end in days
        block = block.with_columns(pl.lit(end).alias("horizon_end"),pl.lit(mature).alias("mature"))
        if mature:
            candidates = events.filter((pl.col(DATE)>d) & (pl.col(DATE)<=end) & (pl.col("observed_on")<=end))
            hits = (block.select(ID,"baseline_phase").join(candidates,on=ID)
                    .filter(pl.col("phase_value")>pl.col("baseline_phase")).sort(DATE,NCT)
                    .group_by(ID,maintain_order=True).agg(pl.col(NCT).first().alias("event_nct"),
                         pl.col(DATE).first().alias("event_posted"),pl.col("phase_value").first().alias("event_phase"),
                         pl.col("original_version").any().alias("original_version_hit")))
            block = block.join(hits,on=ID,how="left").with_columns(pl.col("event_nct").is_not_null().cast(pl.UInt8).alias("y"),
                                 pl.col("original_version_hit").fill_null(False).cast(pl.UInt8))
        else:
            block = block.with_columns(pl.lit(None,pl.String).alias("event_nct"),pl.lit(None,pl.Date).alias("event_posted"),
                    pl.lit(None,pl.Float64).alias("event_phase"),pl.lit(None,pl.UInt8).alias("original_version_hit"),
                    pl.lit(None,pl.UInt8).alias("y"))
        pieces.append(block)
    result = pl.concat(pieces).sort("as_of",ID)
    check_unique(result,["as_of",ID])
    return result


def build(cache, out, literal=False, state=None, catalog=None, historical=None, normalizer_version=1,
          *, dated=None, assets=None):
    out.mkdir(parents=True,exist_ok=True)
    manifest = json.loads((PACKAGE/"archives.json").read_bytes())
    identities = None if literal else Identities(state,catalog,historical,assets=assets,normalizer_version=normalizer_version)
    pair_receipts = {}
    seen_nct, snapshots, panels, events, linkage = set(), [], [], [], []
    max_phase = pl.DataFrame(schema={ID:pl.String,"baseline_phase":pl.Float64})
    dates = [date.fromisoformat(r["date"]) for r in manifest]
    if len(dates)!=len(set((d.year,(d.month-1)//3) for d in dates)) or any(
        not 60<=(b-a).days<=125 for a,b in zip(dates,dates[1:])):
        raise ValueError("Expected one complete, ordered series of quarterly archives")
    if identities:
        identities.prepare_registry_dates(dates)
    for i,(day,source) in enumerate(zip(dates,manifest)):
        directory = cache/"raw"/day.strftime("%Y%m%d")
        rec = json.loads((directory/"receipt.json").read_bytes())
        if (any(rec[k]!=source[k] for k in source) or
                any(sha(directory/name)!=h for name,h in rec["outputs"].items())):
            raise ValueError(f"Source verification failed at {day}")
        s = prepare_trials(pl.read_parquet(directory/"studies.parquet"),day)
        arms = pl.read_parquet(directory/"arms.parquet")
        if literal:
            links,counts=literal_links(arms,s,normalizer_version)
        else:
            alias_file=cache/"aliases"/(day.strftime("%Y%m%d")+".parquet")
            if sha(alias_file)!=identities.alias_hashes[day.isoformat()]:
                raise ValueError(f"Missing or changed aliases for {day}")
            identities.use_registry_date(day)
            links,counts=identities.links(arms,s,pl.read_parquet(alias_file))
        selected = molecular_programs(links)
        if dated is not None:
            from .extract import DATE as FIRST, RESULT, UPDATED
            dated.mkdir(parents=True, exist_ok=True)
            fields = [NCT,FIRST,UPDATED,RESULT,"overall_status","why_stopped","phase","leads",
                      "primary_purpose","conditions"]
            raw = pl.read_parquet(directory/"studies.parquet",columns=fields)
            pairs = selected.select(ID,NCT).join(raw,on=NCT,validate="m:1").sort(ID,NCT)
            path = dated / (day.strftime("%Y%m%d") + ".parquet")
            pairs.write_parquet(path)
            pair_receipts[day.isoformat()] = dict(rows=len(pairs),sha256=sha(path),archive_sha256=source["sha256"])
        check_unique(links,[ID,NCT])
        data,max_phase = aggregate(s,links,max_phase,day)
        if not literal:
            routes=selected.group_by(ID).agg(pl.col("mira_has_candidate").sum().alias("mira_protocols"),
                pl.col("fallback_called").sum().alias("fallback_protocols"),pl.len().alias("unique_protocols"))
            linkage.append(data.select(ID,"as_of").join(routes,on=ID,validate="1:1"))
        if i:
            events.append(registrations(s,links,dates[i-1],day,seen_nct))
        seen_nct.update(s[NCT])
        panels.append(data)
        methods = selected.explode("method",empty_as_null=True).group_by("method").len()
        snapshots.append(dict(date=day.isoformat(),original_studies=rec["registry_studies"],drug_protocols=s.height,
            accepted_nct=selected[NCT].n_unique(), accepted_pairs=selected.height, direct_mira_pairs=int(selected["mira_nct_agrees"].sum()),
            methods=dict(methods.iter_rows()),at_risk_molecules=data.height,**counts))
        if i==len(dates)-1 and not literal:
            selected.select(ID,NCT,"display","raw_names","source_aliases","method","mira_nct_agrees",
                            "mira_has_candidate","fallback_called").sort(ID,NCT).write_parquet(out/"latest_links.parquet")
            excluded=(links.filter(pl.col("role")!="investigational") if normalizer_version==1 else
                      links.join(selected.select(NCT,ID),on=[NCT,ID],how="anti"))
            categories=["role"] if normalizer_version==1 else ["role","entity_kind"]
            (excluded.sort("role",NCT,ID).group_by(categories,maintain_order=True)
             .head(15).write_parquet(out/"excluded_role_examples.parquet"))
        print(f"{day} {selected.height:,} investigational pairs; {data.height:,} at-risk molecules",flush=True)
    if dated is not None:
        write_json(dated/"pairs.json",pair_receipts)
    evt = pl.concat(events).sort("observed_on",NCT,ID)
    check_unique(evt,[NCT,ID])
    panel = label_panel(pl.concat(panels),evt,dates)
    panel.write_parquet(out/"panel.parquet",compression="zstd",compression_level=7)
    evt.write_parquet(out/"registrations.parquet")
    if linkage:
        pl.concat(linkage).sort("as_of",ID).write_parquet(out/"identity_coverage_by_date.parquet")
    write_json(out/"cohort.json",dict(identity=("historical_exact_spelling" if literal else identities.provenance),
        snapshots=snapshots, features=[c for c in panels[0].columns if c not in META],
        feature_source="Dated original AACT flat archives, full registry",
        labeled_dates=[d.isoformat() for d in dates if horizon(d) in dates],
        missing_exact_endpoint=[d.isoformat() for d in dates if horizon(d)<=dates[-1] and horizon(d) not in dates],
        right_censored_dates=[d.isoformat() for d in dates if horizon(d)>dates[-1]],
        panel_sha256=sha(out/"panel.parquet"),registrations_sha256=sha(out/"registrations.parquet")))


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--cache",type=Path,default=CACHE)
    cli.add_argument("--out",type=Path)
    cli.add_argument("--state",type=Path)
    cli.add_argument("--catalog",type=Path)
    cli.add_argument("--historical-mira",type=Path,help="Directory containing the complete dated MIRA receipt and decisions")
    cli.add_argument("--literal",action="store_true")
    cli.add_argument("--normalizer-version",type=int,choices=[1,2],default=1)
    a=cli.parse_args()
    destination=a.out or ((CACHE/"literal-v2" if a.literal else CACHE/"panel-v2") if a.normalizer_version==2
                          else (CACHE/"literal" if a.literal else OUT))
    build(a.cache,destination,a.literal,a.state,a.catalog,a.historical_mira,a.normalizer_version)

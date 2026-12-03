"""Create nullable horizon labels, exact archive maturity and auditable event witnesses."""
import argparse
import json
from pathlib import Path

from phase_rank.extract import DATE, NCT, PACKAGE, sha, write_json
from phase_rank.features import ID
from .calendar_time import horizon_end
from .target_definitions import write_spec
import polars as pl

HORIZONS = (6, 12, 24, 36)
PHASE = ("phase_up", "phase_2", "phase_3")
EVENT = {"event_nct": pl.String, "event_date": pl.Date, "observed_on": pl.Date}
C = pl.col


def phase_risk(name):
    if name == "phase_2":
        return C("baseline_phase") < 2
    if name == "phase_3":
        return C("baseline_phase") < 3
    return pl.lit(True)


def phase_hits(block, candidates, name):
    candidates = candidates.join(block.select(ID, "baseline_phase"), on=ID)
    if name == "phase_up":
        condition = C("phase_value") > C("baseline_phase")
    else:
        number = 2 if name == "phase_2" else 3
        condition = C("phase").str.to_uppercase().str.contains(rf"PHASE[ _-]*{number}\b")
    return candidates.filter(condition).select(ID, C(NCT).alias("event_nct"),
                                                C(DATE).alias("event_date"), "observed_on")


def finish(block, eligible, hits, missing, end, dates, kth=1):
    base = block.select(ID, "as_of", eligible.alias("eligible"))
    complete = end in dates
    evidence = (hits.sort("observed_on", "event_date", "event_nct").unique([ID, "event_nct"], maintain_order=True)
                .with_columns(C(ID).cum_count().over(ID).alias("n")).filter(C("n") == kth)
                .select(ID, *EVENT))
    unknown = missing.select(ID).unique().with_columns(pl.lit(True).alias("unverified"))
    known_through = max(d for d in dates if d <= end)
    return (base.join(evidence, on=ID, how="left").join(unknown, on=ID, how="left")
            .with_columns(pl.lit(end).alias("horizon_end"), pl.lit(known_through).alias("observed_through"),
                pl.when(C("eligible") & complete)
                  .then(pl.when(C("event_nct").is_not_null()).then(1)
                          .when(C("unverified").fill_null(False)).then(None).otherwise(0))
                  .otherwise(None).cast(pl.UInt8).alias("y"))
            .with_columns(pl.when(C("y").is_not_null()).then(pl.lit(end)).otherwise(None).alias("label_available_on"),
                          *[pl.when(C("y") == 1).then(C(k)).otherwise(None).alias(k) for k in EVENT])
            .drop("unverified").sort("as_of", ID))


def audit(labels, target, months):
    return {"target": target, "months": months, **labels.select(
        pl.len().alias("rows"), C("eligible").sum().alias("eligible_rows"),
        C("y").count().alias("known_rows"), C("y").sum().cast(pl.Int64).alias("positive_rows"),
        C(ID).filter(C("y") == 1).n_unique().alias("positive_molecules"),
        C("event_nct").drop_nulls().n_unique().alias("witness_trials"),
        C("as_of").filter(C("y").is_not_null()).n_unique().alias("mature_dates")).row(0, named=True)}


def save(labels, target, months, out):
    path = out / "labels" / f"{target}_{months}m.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    labels.write_parquet(tmp, compression="zstd")
    tmp.replace(path)
    write_spec(out, target, months)
    return {**audit(labels, target, months), "labels_sha256": sha(path)}


def phase_labels(artifacts, out, months=HORIZONS):
    receipt = json.loads((artifacts / "cohort.json").read_bytes())
    if any(sha(artifacts / f"{name}.parquet") != receipt[f"{name}_sha256"] for name in ("panel", "registrations")):
        raise ValueError("The panel and registration ledger must match their frozen receipt")
    panel = pl.read_parquet(artifacts / "panel.parquet", columns=["as_of", ID, "baseline_phase", "y"])
    registrations = pl.read_parquet(artifacts / "registrations.parquet")
    dates = sorted(panel["as_of"].unique())
    empty = pl.DataFrame(schema={ID: pl.String})
    report = []
    for name in PHASE:
        for m in months:
            rows = []
            for day, block in panel.partition_by("as_of", as_dict=True).items():
                day = day[0]
                end = horizon_end(day, m)
                candidates = registrations.filter((C(DATE) > day) & (C(DATE) <= end) & (C("observed_on") <= end))
                hits = phase_hits(block, candidates, name)
                rows.append(finish(block, phase_risk(name), hits, empty, end, dates))
            labels = pl.concat(rows).sort("as_of", ID)
            if name == "phase_up" and m == 24:
                gold = panel.sort("as_of", ID)["y"]
                if not labels["y"].equals(gold):
                    raise ValueError("Existing phase labels were not reproduced exactly")
            report.append(save(labels, name, m, out))
            print(name, m, report[-1]["positive_rows"], flush=True)
    write_json(out / "phase_counts.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--artifacts", type=Path, default=PACKAGE / "artifacts")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    phase_labels(**vars(args))

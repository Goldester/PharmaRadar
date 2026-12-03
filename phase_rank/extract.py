"""Read original, dated AACT flat exports; materialize only columns used downstream."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import zipfile

os.environ.setdefault("POLARS_MAX_THREADS", "3")
import polars as pl
import pyarrow as pa
import pyarrow.csv as csv


ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = ROOT / "data/history_2020-11-26_2026-11-26/aact"
CACHE = ROOT / "tmp/phase-rank"
PACKAGE = Path(__file__).resolve().parent
NCT = "nct_id"
DATE = "study_first_posted_date"
UPDATED = "last_update_posted_date"
RESULT = "results_first_posted_date"
TYPED = ["DRUG", "BIOLOGICAL", "COMBINATION_PRODUCT"]
BACKGROUND = (r"(?i)\b(?:background (?:therapy|treatment|medication)|concomitant (?:therapy|medication)|"
              r"premedication|rescue medication|best supportive care|standard of care (?:in|for) (?:both|all) (?:arms|groups))\b")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + "\n", "utf-8")
    tmp.replace(path)


def table(z, name, fields):
    columns = [NCT, *fields.split()]
    convert = csv.ConvertOptions(include_columns=columns, column_types={c: pa.string() for c in columns},
                                 strings_can_be_null=True, null_values=[""])
    with z.open(name + ".txt") as stream:
        reader = csv.open_csv(stream, read_options=csv.ReadOptions(block_size=4 << 20, use_threads=False),
                              parse_options=csv.ParseOptions(delimiter="|", newlines_in_values=True),
                              convert_options=convert)
        return pl.from_arrow(reader.read_all())


def tag(col):
    return pl.col(col).str.strip_chars().str.to_uppercase().str.replace_all(r"[ -]+", "_")


def check_unique(df, keys):
    if df.select(keys).n_unique() != df.height:
        raise ValueError(f"Duplicate rows for {keys}")


def extract(path, out, receipt):
    sidecar = path.with_suffix(".zip.json")
    if sidecar.exists():
        local = json.loads(sidecar.read_bytes())
        if any(local[k]!=v for k,v in receipt.items()):
            raise ValueError(f"Local receipt differs from the pinned manifest: {path.name}")
    day = receipt["date"]
    if path.stem != day.replace("-", "") + "_flat" or path.stat().st_size != receipt["size_bytes"]:
        raise ValueError(f"Archive metadata mismatch for {path.name}")
    out.mkdir(parents=True, exist_ok=True)
    done = out / "receipt.json"
    version = sha(Path(__file__))
    if done.exists():
        prev = json.loads(done.read_bytes())
        if (prev["sha256"] == receipt["sha256"] and prev["extractor"] == version
                and all(sha(out / name) == digest for name, digest in prev["outputs"].items())):
            return
    if sha(path) != receipt["sha256"]:
        raise ValueError(f"Checksum mismatch for {path}")
    with zipfile.ZipFile(path) as z:
        s = table(z, "studies", f"study_type {DATE} {UPDATED} {RESULT} phase overall_status enrollment enrollment_type "
                  "number_of_arms primary_completion_date primary_completion_date_type why_stopped has_dmc "
                  "is_fda_regulated_drug start_date start_date_type")
        check_unique(s, [NCT])
        original = s.height
        s = s.filter((tag("study_type") == "INTERVENTIONAL") & (pl.col(DATE) <= day)
                     & (pl.col(UPDATED).is_null() | (pl.col(UPDATED) <= day)))
        eligible = s.select(NCT)
        def read(name, fields):
            return table(z, name, fields).join(eligible, on=NCT, how="semi")

        interventions = (read("interventions", "id intervention_type name description")
                         .filter(tag("intervention_type").is_in(TYPED) & pl.col("name").is_not_null())
                         .with_columns((pl.col("name").str.contains(BACKGROUND)
                                        | pl.col("description").fill_null("").str.contains(
                                            r"(?i)^(?:given as |used as |administered as )?(?:background therapy|concomitant medication|premedication|rescue medication)\b"))
                                       .alias("background")).drop("description"))
        eligible = interventions.select(NCT).unique()
        s = s.join(eligible, on=NCT, how="semi")
        groups = read("design_groups", "id group_type").rename({"id":"design_group_id"})
        groups = groups.with_columns(tag("group_type"))
        links = read("design_group_interventions", "design_group_id intervention_id").join(
            groups, on=[NCT, "design_group_id"], how="left", validate="m:1")
        arms = interventions.rename({"id":"intervention_id"}).join(links, on=[NCT, "intervention_id"], how="left")
        arms.select(NCT, "intervention_id", "name", "design_group_id", "group_type", "background").unique().sort(
            NCT, "intervention_id", "design_group_id").write_parquet(out / "arms.parquet")
        del arms, links, groups, interventions

        sponsors = read("sponsors", "name lead_or_collaborator agency_class")
        lead = tag("lead_or_collaborator") == "LEAD"
        sponsors = sponsors.group_by(NCT).agg(
            pl.col("name").str.to_lowercase().filter(lead).drop_nulls().unique().sort().alias("leads"),
            pl.col("name").str.to_lowercase().filter(~lead).drop_nulls().unique().sort().alias("collaborators"),
            tag("agency_class").filter(lead).drop_nulls().unique().sort().alias("lead_classes"))
        countries = (read("countries", "name removed").filter(~pl.col("removed").fill_null("").str.to_lowercase()
                     .is_in(["t","true","1"])).group_by(NCT).agg(pl.col("name").drop_nulls().unique().sort().alias("countries")))
        conditions = read("conditions", "downcase_name").group_by(NCT).agg(
            pl.col("downcase_name").drop_nulls().unique().sort().alias("conditions"))
        counts = ("number_of_facilities number_of_primary_outcomes_to_measure number_of_secondary_outcomes_to_measure "
                  "number_of_sae_subjects minimum_age_num minimum_age_unit maximum_age_num maximum_age_unit")
        for df in [read("designs", "allocation masking primary_purpose intervention_model"),
                   read("calculated_values", counts), sponsors, countries, conditions]:
            s = s.join(df, on=NCT, how="left", validate="1:1")
        # Numeric clinical summaries are study-level and usable only after public results posting.
        analyses = read("outcome_analyses", "outcome_id p_value")
        analyses = analyses.group_by(NCT).agg(pl.len().alias("n_analyses"),
                        pl.col("p_value").is_not_null().sum().alias("n_p_values"))
        outcomes = read("outcomes", "outcome_type").group_by(NCT).agg(
            (tag("outcome_type") == "PRIMARY").sum().alias("reported_primary"))
        s = s.join(analyses, on=NCT, how="left", validate="1:1").join(outcomes, on=NCT, how="left", validate="1:1")
        s.sort(NCT).write_parquet(out / "studies.parquet")
    write_json(done, {**{k:receipt[k] for k in ("date","id","size_bytes","sha256")}, "extractor":version,
               "registry_studies":original, "dated_interventional_with_typed_drug":s.height,
               "outputs":{n:sha(out/n) for n in ["arms.parquet","studies.parquet"]}})
    print(f"{day}  {s.height:,} dated drug/biological protocols", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archives", type=Path, default=ARCHIVES)
    p.add_argument("--cache", type=Path, default=CACHE)
    p.add_argument("--dates", nargs="*", help="YYYYMMDD; default: all archived quarters")
    args = p.parse_args()
    manifest = {r["date"].replace("-",""):r for r in json.loads((PACKAGE/"archives.json").read_bytes())}
    for stamp in args.dates or manifest:
        if stamp not in manifest:
            raise ValueError(f"Unknown snapshot {stamp}")
        extract(args.archives/(stamp+"_flat.zip"), args.cache/"raw"/stamp, manifest[stamp])


if __name__ == "__main__":
    main()

"""Freeze exact registry condition spellings using the *first* AACT archive only."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from phase_rank.extract import PACKAGE, sha, table, write_json
import polars as pl

GENERIC = ("disease", "syndrome", "signs and symptoms", "pathologic processes", "healthy volunteers",
           "healthy", "healthy subjects", "healthy participant", "healthy participants")


def build(archive, out):
    first = json.loads((PACKAGE / "archives.json").read_bytes())[0]
    if archive.stat().st_size != first["size_bytes"] or sha(archive) != first["sha256"]:
        raise ValueError("The vocabulary must come from the checksum-pinned first archive")
    with ZipFile(archive) as z:
        terms = (table(z, "browse_conditions", "downcase_mesh_term")
                 .select(pl.col("downcase_mesh_term").str.strip_chars().str.to_lowercase().alias("category"))
                 .drop_nulls().filter(~pl.col("category").is_in(GENERIC) & (pl.col("category") != ""))
                 .unique().sort("category"))
    out.mkdir(parents=True, exist_ok=True)
    terms.write_parquet(out / "condition_vocabulary.parquet")
    write_json(out / "condition_vocabulary.json",
               {"archive_date": first["date"], "archive_sha256": first["sha256"], "rows": len(terms),
                "terms_sha256": sha(out / "condition_vocabulary.parquet")})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    build(**vars(p.parse_args()))

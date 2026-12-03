"""Target quality and fingerprints shared by the horizon audit and fit-selected entry point."""
import hashlib
import json

import polars as pl

from phase_rank.extract import sha
from .train_population import classify_displays, EXCLUDED_KINDS

UNVERIFIED_TARGETS = {
    "stop_efficacy_text": "Извлечение причины прекращения из свободного текста не прошло достаточную ручную проверку.",
    "stop_safety_text": "Валидация извлечения причины из свободного текста недостаточна для метки безопасности.",
}


def reference_population(panel_path):
    panel = pl.read_parquet(panel_path, columns=["as_of", "molecule_id", "display"])
    population = (classify_displays(panel).filter(~pl.col("entity_kind").is_in(EXCLUDED_KINDS))
                  .select("as_of", "molecule_id").sort("as_of", "molecule_id"))
    return population, dict(panel_sha256=sha(panel_path), panel_last_date=str(panel["as_of"].max()),
                            population_sha256=hashlib.sha256(population.write_csv().encode()).hexdigest())


def selected_files(design_path, labels_dir, panel_path, day):
    records = json.loads(design_path.read_bytes())
    _, source = reference_population(panel_path)
    if source["panel_last_date"] != str(day):
        raise ValueError("Score date differs from the design panel endpoint")
    chosen, seen = {}, set()
    for row in records:
        target, months = row["target"], row["months"]
        stem = f"{target}_{months}m"
        if not target.isidentifier() or type(months) is not int or months <= 0 or stem in seen:
            raise ValueError("Invalid or duplicate target/horizon in design")
        seen.add(stem)
        path = labels_dir / (stem + ".parquet")
        if any(row[k] != v for k, v in source.items()) or sha(path) != row["labels_sha256"]:
            raise ValueError(f"Input no longer reproduces the horizon design for {stem}")
        if row["selected_for_fit"]:
            if (not row["eligible_for_nested_selection"] or target in chosen or target in UNVERIFIED_TARGETS
                or row.get("exclusion_reason")):
                raise ValueError(f"Invalid selection for {stem}")
            chosen[target] = path
    if not chosen:
        raise ValueError("No eligible models selected for fitting")
    return list(chosen.values())

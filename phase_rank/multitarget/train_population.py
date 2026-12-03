"""Apply the same high-specificity, dated display-name exclusion at every landmark."""
from radar.catalog.intervention_kind import entity_kind
import polars as pl

EXCLUDED_KINDS = ("biological_material", "control")
POPULATION_RULE = ("По названию в том же архивном срезе исключены целые биологические материалы и контрольные объекты "
                   "(biological_material, control). ID исходной панели сохранены.")


def classify_displays(panel):
    names = panel["display"].drop_nulls().unique()
    types = {s: entity_kind(s) for s in names}
    return panel.with_columns(pl.col("display").replace_strict(types, default="unspecified").alias("entity_kind"))


def select_population(frame):
    typed = classify_displays(frame)
    keep = ~pl.col("entity_kind").is_in(EXCLUDED_KINDS)
    before = (typed.group_by("as_of").agg(pl.len().alias("before"), keep.sum().alias("after"),
              pl.col("y").is_not_null().sum().alias("mature_before"),
              (pl.col("y").is_not_null() & keep).sum().alias("mature_after"),
              (pl.col("y") == 1).sum().alias("positive_before"),
              ((pl.col("y") == 1) & keep).sum().alias("positive_after")).sort("as_of")
              .with_columns(pl.col("as_of").cast(pl.String)))
    omitted = (typed.filter(~keep).group_by("molecule_id", "display", "entity_kind")
               .agg(pl.len().alias("landmarks"), pl.col("as_of").min().cast(pl.String).alias("first"),
                    pl.col("as_of").max().cast(pl.String).alias("last")).sort("molecule_id", "display"))
    return (typed.filter(keep).drop("entity_kind"),
            dict(rule=POPULATION_RULE, per_date=before.to_dicts(), excluded=omitted.to_dicts()))

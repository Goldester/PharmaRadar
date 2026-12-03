"""Replay the complete role ledger for the pinned 2026-09-01 AACT extract."""

from .packages import Problem, digest


# reports/identity_fallback_v2/replay.json binds the ledger to these two inputs.
# Other encodings or catalogues must go through ordinary V2 normalization.
ASSIGNMENTS = "792085775330e1a9d7ea887983d83feb7238b37fc9bdc10fb308221fa16b0e6d"
ARMS = "1820263504e4ca09b65410d660ad9c16072e0b2ea0ad53b74c5a3923856fee30"
ALIASES = "10ac505061380d147692d262a35b2df3f81ac222ec6a3cf8fa31ffb2237b7666"


def complete(paths, raw, aliases, selected, emit):
    """Return all roles, or None when the matching frozen inputs are unavailable."""
    ledger = paths["assets"] / "reports/identity_fallback_v2/assignments.parquet"
    arms = raw / "arms.parquet"
    for file, expected in ((ledger, ASSIGNMENTS), (arms, ARMS), (aliases, ALIASES)):
        if not file.is_file() or digest(file) != expected:
            return None

    import polars as pl
    from phase_rank.identity import classify_roles, molecular_programs

    emit("Восстанавливаю все роли вмешательств по проверенным назначениям V2")
    pair = ["nct_id", "molecule_id"]
    row = ["nct_id", "intervention_id"]
    assignments = pl.read_parquet(
        ledger,
        columns=[
            *row,
            "raw",
            "new_id",
            "display",
            "new_method",
            "aliases",
            "mira_candidate",
            "fallback_called",
        ],
    ).rename(
        {
            "new_id": "molecule_id",
            "new_method": "method",
            "aliases": "source_aliases",
            "mira_candidate": "mira_has_candidate",
        }
    )
    groups = pl.read_parquet(arms)
    rows = groups.join(
        assignments.select(*row, "raw", "molecule_id", "display", "method"),
        on=row,
        how="inner",
        validate="m:1",
    )
    if (
        rows.height != groups.height
        or rows.select(row).n_unique() != assignments.height
        or not rows["name"].equals(rows["raw"])
    ):
        raise Problem("Назначения V2 не совпали с вмешательствами сентябрьского среза.")
    # Keep unresolved interventions in the arm classifier. They can veto a solo role.
    flags, _ = classify_roles(rows.with_columns(pl.lit(None, pl.Boolean).alias("mira_nct_agrees")), 2)
    evidence = (
        assignments.drop_nulls("molecule_id")
        .group_by(pair)
        .agg(
            pl.col("source_aliases").explode(empty_as_null=True).drop_nulls().unique().sort(),
            pl.col("mira_has_candidate").any(),
            pl.col("fallback_called").any(),
        )
    )
    links = flags.drop("mira_nct_agrees").join(evidence, on=pair, validate="1:1")
    # The assignment ledger records MIRA candidates, not NCT-level agreement.
    # Preserve the panel's observed agreement and leave other pairs unknown.
    links = links.join(selected.select(*pair, "mira_nct_agrees"), on=pair, how="left", validate="1:1")
    if not molecular_programs(links).select(selected.columns).sort(pair).equals(selected.sort(pair)):
        raise Problem("Полный реестр ролей V2 расходится с исследуемыми связями панели.")
    emit(f"Связи V2 · {links.height:,} всего · {selected.height:,} в исследуемой роли панели")
    return links

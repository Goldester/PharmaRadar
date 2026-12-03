"""Trace each feature to the current protocol rows and the archived phase maximum."""

from datetime import date
from functools import lru_cache
import math
import re

from .packages import check, digest
from .training import load
from .inspector import require

GROUPS = {
    "Фаза": "phase",
    "Объём и давность": "study_first_posted_date last_update_posted_date",
    "Динамика": "study_first_posted_date last_update_posted_date",
    "Завершение": "primary_completion_date primary_completion_date_type start_date start_date_type",
    "Статус": "overall_status",
    "Остановка": "overall_status why_stopped",
    "Причины остановки": "overall_status why_stopped",
    "Спонсоры": "leads lead_classes collaborators",
    "Опыт спонсора": "leads sponsor_portfolio",
    "Пациенты": "enrollment enrollment_type",
    "Возраст": "minimum_age_num minimum_age_unit maximum_age_num maximum_age_unit",
    "География": "countries",
    "Центры": "number_of_facilities",
    "Дизайн": "allocation masking intervention_model",
    "Цель и контроль": "primary_purpose has_dmc is_fda_regulated_drug",
    "Группы и конечные точки": "number_of_arms number_of_primary_outcomes_to_measure number_of_secondary_outcomes_to_measure",
    "Показания": "conditions",
    "Области заболеваний": "conditions",
    "Публикация результатов": "results_first_posted_date primary_completion_date primary_completion_date_type",
    "Содержание результатов": "results_first_posted_date reported_primary n_analyses n_p_values number_of_sae_subjects",
}


@lru_cache(maxsize=1)
def definitions():
    from phase_rank import extract
    from phase_rank.features import AREAS, STOP

    doc = (extract.PACKAGE / "FEATURES.md").read_text(encoding="utf8").split("##", 1)[0]
    specs = {}
    for line in doc.splitlines():
        parts = line.split("|")
        if len(parts) < 5 or parts[1].strip() not in GROUPS:
            continue
        group = parts[1].strip()
        for key in re.findall(r"`(\w+)`", parts[2]):
            description = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", parts[3].strip()).replace("`", "")
            if key.endswith("_fraction"):
                description += f" Числитель — {key[:-9]}, знаменатель — trials."
            pattern = AREAS.get(key.removesuffix("_trials")) or STOP.get(key.removeprefix("stop_"))
            if pattern:
                description += " Выражение поиска — " + pattern
            specs[key] = dict(definition=description, fields=GROUPS[group].split())
    return specs


def evidence(folder, summary):
    files = ("links.parquet", "studies.parquet", "maximum.parquet")
    rev = tuple(((folder / name).stat().st_mtime_ns, summary["input_sha256"][name]) for name in files)
    rows, computed = materialize(folder, summary["molecule_id"], rev)
    for f in summary["features"]:
        actual = computed[f["name"]]
        source = f["source_value"]
        require(
            (source is None and actual is None)
            or (
                source is not None
                and actual is not None
                and math.isclose(source, actual, rel_tol=1e-12, abs_tol=1e-12)
            )
        )
    return rows


@lru_cache(maxsize=4)
def materialize(folder, mid, rev):
    import polars as pl
    from phase_rank.features import ID, aggregate, prepare_trials

    meta = load(folder / "installed.json")
    day = date.fromisoformat(meta["score_date"])
    for name in ("links.parquet", "studies.parquet", "maximum.parquet"):
        check(folder / name, meta["files"][name])
    links = pl.read_parquet(folder / "links.parquet").filter(pl.col(ID) == mid)
    raw = pl.read_parquet(folder / "studies.parquet")
    prepared = prepare_trials(raw, day)
    maximum = pl.read_parquet(folder / "maximum.parquet").filter(pl.col(ID) == mid)
    features, _ = aggregate(prepared, links, maximum, day)
    require(len(features) == 1)
    cols = ["nct_id", "role", "raw_names", "source_aliases", "method"]
    rows = (
        links.select(cols)
        .join(raw, on="nct_id", validate="1:1")
        .join(prepared.select("nct_id", "sponsor_portfolio", "phase_value"), on="nct_id", validate="1:1")
        .sort("nct_id")
    )
    return rows.to_dicts(), features.row(0, named=True)


def historic(base, folder, summary, current):
    """Find the first verified earlier witness if the current records no longer show the peak."""
    from .engine import history_root
    from phase_rank.features import phase_value
    import polars as pl

    maximum = next(f["value"] for f in summary["features"] if f["name"] == "baseline_phase")
    if any(r["phase_value"] == maximum for r in current):
        return [], []
    root = history_root(base)
    proof = root / "dated/sources.json"
    missing = "Сегодняшние протоколы не содержат исторического максимума. Сохранено значение в maximum.parquet, ранняя первичная запись недоступна."
    if not proof.exists():
        return [], [missing]
    receipt = load(proof)
    if receipt["cohort_sha256"] != load(folder / "installed.json")["cohort"]:
        return [], [missing]
    for day, entry in sorted(receipt["snapshots"].items()):
        if day > summary["model"]["score_date"]:
            break
        path = root / "dated" / (date.fromisoformat(day).strftime("%Y%m%d") + ".parquet")
        if not path.is_file() or digest(path) != entry["sha256"]:
            return [], [missing]
        witnesses = (
            pl.scan_parquet(path)
            .filter((pl.col("molecule_id") == summary["molecule_id"]) & (phase_value() == maximum))
            .select("nct_id", "phase")
            .collect()
        )
        if len(witnesses):
            return [
                dict(nct_id=n, role="investigational", as_of=day, fields=dict(phase=p), used=True)
                for n, p in witnesses.iter_rows()
            ], ["Показан первый архивный срез с этой максимальной фазой."]
    return [], [missing]


def feature(base, folder, summary, name, offset, limit):
    spec = definitions()[name]
    feature = next(f for f in summary["features"] if f["name"] == name)
    rows = evidence(folder, summary)
    extra, notes = historic(base, folder, summary, rows) if name == "baseline_phase" else ([], [])
    notes = [
        "Показаны исходные поля группы признаков. Значение всего вектора повторно сверено с расчётом из локальной базы.",
        *notes,
    ]
    if "portfolio" in name:
        notes.append(
            "Портфель пересчитан по всем лекарственным протоколам среза. Имена ведущих спонсоров указаны в leads."
        )
    items = extra + [
        dict(
            nct_id=r["nct_id"],
            role=r["role"],
            as_of=summary["model"]["score_date"],
            fields={k: r[k] for k in spec["fields"]},
            used=(
                r["phase_value"] == feature["value"]
                if name in {"baseline_phase", "current_max_phase"}
                else True
                if name == "trials"
                else None
            ),
        )
        for r in rows
    ]
    return dict(
        name=name,
        **spec,
        value=feature["source_value"],
        notes=notes,
        total=len(items),
        items=items[offset : offset + limit],
    )


def portfolios(folder, rows):
    """List the exact NCT denominator, even when other drugs were studied."""
    import polars as pl

    sponsors = sorted({s for r in rows for s in (r["leads"] or []) if s is not None})
    if not sponsors:
        return {}
    records = (
        pl.scan_parquet(folder / "studies.parquet")
        .select("nct_id", "leads")
        .explode("leads", empty_as_null=True)
        .filter(pl.col("leads").is_in(sponsors))
        .group_by("leads")
        .agg(pl.col("nct_id").unique().sort())
        .collect()
    )
    result = dict(records.iter_rows())
    for r in rows:
        expected = max((len(result[s]) for s in (r["leads"] or []) if s in result), default=None)
        require(expected == r["sponsor_portfolio"])
    return result


def report(base, folder, summary, details):
    rows = evidence(folder, summary)
    witnesses, notes = historic(base, folder, summary, rows)
    return dict(
        **summary,
        structure=details,
        formula="score = sigmoid(bias + scale * sum(leaf_value))",
        leaf_index="sum(go_right << bit)",
        feature_definitions=definitions(),
        source_rows=rows,
        lead_sponsor_portfolios=portfolios(folder, rows),
        historical_phase_witnesses=witnesses,
        notes=notes,
    )

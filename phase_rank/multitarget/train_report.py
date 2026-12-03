"""Independently recalculate outer-fold performance and render the dated model report."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import polars as pl

from phase_rank.extract import PACKAGE, sha, write_json
from .train import KEY, METHODS, evaluation, paired_interval, replay
from .train_selection import reference_population


def verify(directory):
    meta = json.loads((directory / "model.json").read_bytes())
    report = json.loads((directory / "metrics.json").read_bytes())
    if any(sha(directory / name) != digest for name, digest in meta["sha256"].items()):
        raise ValueError(f"Artifact checksum mismatch in {directory}")
    with TemporaryDirectory() as scratch:
        replay_result = replay(directory, Path(scratch) / "ranking.csv")
    oof = pl.read_parquet(directory / "oof.parquet")
    if oof.select(KEY).is_duplicated().any() or oof["as_of"].n_unique() != len(report["folds"]):
        raise ValueError("OOF molecule/date coverage differs")
    for fold in report["folds"]:
        held = oof.filter(pl.col("as_of").cast(pl.String) == fold["as_of"])
        if (fold["train_labels_through"] > fold["as_of"] or fold["as_of"] >= fold["labels_available_on"] or
            any(r["labels_available_on"] > fold["as_of"] for r in report["folds"] if r["as_of"] in fold["selection_dates"])):
            raise ValueError("Fold consulted unobservable outcomes")
        for method in METHODS:
            values = evaluation(held["y"].to_numpy(), held[method].to_numpy(), method not in ("activity", "recency"))
            for k, value in values.items():
                reference = fold["methods"][method][k]
                if value is None and reference is None:
                    continue
                if value is None or reference is None or not np.isclose(reference, value, atol=1e-12, rtol=1e-12):
                    raise ValueError(f"{directory.name}/{fold['as_of']}/{method}/{k} differs")
    if report["locked_date"] in meta["final_selection_dates"]:
        raise ValueError("Final search used the locked date")
    return meta, report, replay_result


def disjoint_dates(folds):
    keep = []
    for fold in reversed(folds):
        if not keep or fold["labels_available_on"] <= keep[-1]["as_of"]:
            keep.append(fold)
    return list(reversed(keep))


def render(root, output, labels_dir=None, panel=None):
    summary = []
    population = None
    if labels_dir is not None:
        population, _ = reference_population(panel)
    lines = [
        "# Временная проверка рейтингов молекул",
        "",
        "Каждая строка описывает собственный вопрос к реестру. Полные рейтинги лежат в каталоге соответствующей модели. "
        "Позиции сравнимы внутри одного рейтинга, а score показывает приоритет просмотра записи.",
        "",
        "AP — средняя точность при последовательном просмотре рейтинга до каждого положительного исхода. "
        "Колонка «Лучшая база» показывает наибольший AP среди четырёх простых правил и постоянной оценки "
        "на последней проверке. Счётчики в первой сотне учитывают одинаковые оценки на её границе пропорционально.",
        "",
        "| Модель | Строк в полном рейтинге | Внешних дат | Последняя проверка | Исходов / строк | AP модели | AP лучшей базы | Лучшая база | Попадания в 100, модель / база |",
        "|---|---:|---:|---|---:|---:|---:|---|---:|",
    ]
    details = []
    for path in sorted(root.glob("*/model.json")):
        data, report, replay_result = verify(path.parent)
        source_check = {}
        if labels_dir is not None:
            labels_path = labels_dir / (path.parent.name + ".parquet")
            if sha(labels_path) != data["source_sha256"]["labels"] or sha(panel) != data["source_sha256"]["panel"]:
                raise ValueError("Release and supplied sources differ")
            allowed = pl.read_parquet(labels_path).filter(pl.col("eligible")).join(population, on=KEY, how="semi")
            oof = pl.read_parquet(path.parent / "oof.parquet").sort(KEY)
            known = allowed.filter(pl.col("y").is_not_null() &
                                   pl.col("as_of").is_in(oof["as_of"].unique().implode())).sort(KEY)
            evidence_cols = [*KEY, "y", "horizon_end", "label_available_on", "event_nct", "event_date"]
            if not known.select(evidence_cols).equals(oof.select(evidence_cols)):
                raise ValueError(f"Source labels differ from OOF evidence for {path.parent.name}")
            latest = allowed.filter(pl.col("as_of").cast(pl.String) == data["score_date"]).select(KEY).sort(KEY)
            rank = pl.read_csv(path.parent / "ranking.csv", try_parse_dates=True).select(KEY).sort(KEY)
            if not latest.equals(rank):
                raise ValueError(f"Source risk set differs from ranking for {path.parent.name}")
            source_check = dict(oof_evidence_rows_verified=len(oof), score_population_rows_verified=len(rank))
        last = report["folds"][-1]
        m = last["methods"]
        best = max((k for k in METHODS if k != "catboost"), key=lambda k: m[k]["ap"])
        model, baseline = m["catboost"], m[best]
        lines.append(f"| [{path.parent.name}](artifacts/{path.parent.name}/model.json) | {data['ranking_rows']} | "
                     f"{len(report['folds'])} | {last['as_of']} | {model['positive']} / {model['n']} | {model['ap']:.4f} | "
                     f"{baseline['ap']:.4f} | {best} | {model['hits100']:.1f} / {baseline['hits100']:.1f} |")
        distinct = disjoint_dates(report["folds"])
        ap = np.mean([f["methods"]["catboost"]["ap"] for f in distinct])
        ref_ap = np.mean([f["methods"][best]["ap"] for f in distinct])
        delta_ci = report["locked_paired_ap_delta_ci95"].get(best)
        if delta_ci is None:
            held = pl.read_parquet(path.parent / "oof.parquet").filter(pl.col("as_of").cast(pl.String) == last["as_of"])
            delta_ci = paired_interval(held, best)
        if model["ap"] <= baseline["ap"]:
            assessment = "research_no_locked_ap_advantage"
        elif delta_ci is None or delta_ci[0] <= 0:
            assessment = "research_uncertain_locked_ap_advantage"
        elif model["hits100"] < baseline["hits100"]:
            assessment = "higher_locked_ap_fewer_top100_hits"
        else:
            assessment = "higher_locked_ap_and_at_least_as_many_observed_top100_hits"
        summary.append(dict(model_id=data["model_id"], target=data["target"], target_definition=data["target_definition"],
                            horizon_months=data["horizon_months"], score_date=data["score_date"],
                            ranking_rows=data["ranking_rows"], locked_date=last["as_of"], locked_rows=model["n"],
                            locked_positive=model["positive"], locked_catboost_ap=model["ap"], best_baseline=best,
                            locked_best_baseline_ap=baseline["ap"], locked_catboost_hits100=model["hits100"],
                            locked_best_baseline_hits100=baseline["hits100"], locked_ap_delta_ci95=delta_ci,
                            locked_phase_recency_ap=m["phase_recency"]["ap"],
                            locked_registry_opportunity_ap=m["registry_opportunity"]["ap"],
                            overlapping_outer_fold_count=len(report["folds"]),
                            disjoint_outer_dates=[r["as_of"] for r in distinct],
                            disjoint_mean_catboost_ap=ap, disjoint_mean_best_locked_baseline_ap=ref_ap,
                            assessment=assessment, score_kind=data["score_kind"], ranking_replay=replay_result, **source_check))
        caveat = (" Рейтинг остаётся исследовательским, поскольку превосходство по AP на последней дате не установлено."
                  if assessment.startswith("research") else "")
        details.append(f"- **{path.parent.name}.** Если оставить только неперекрывающиеся проверочные горизонты "
                       f"({', '.join(f['as_of'] for f in distinct)}), средний AP равен {ap:.4f} для модели и "
                       f"{ref_ap:.4f} для {best}. На последней дате парный 95% интервал разницы AP с {best} "
                       f"составил [{delta_ci[0]:.4f}, {delta_ci[1]:.4f}]. Средний score {model['mean_score']:.4f}, "
                       f"наблюдаемая частота {model['prevalence']:.4f}, Brier {model['brier']:.4f}.{caveat}")
    lines.extend(["", "## Что меняется при разнесении проверок во времени", "", *details, "",
                  "Для интервальной оценки молекулы на последнем срезе 300 раз выбирались с возвращением. "
                  "Несколько молекул могут участвовать в одном исследовании, что такая оценка неопределённости не охватывает. "
                  "Все поквартальные метрики, калибровочные группы и проверка отдельно на новых ID сохранены в metrics.json.",
                  ""])
    design = json.loads((root.parent / "horizon_design.json").read_bytes())
    omitted = []
    for target in sorted({r["target"] for r in design} - {r["target"] for r in summary}):
        rows = [r for r in design if r["target"] == target]
        if any(r["selected_for_fit"] for r in rows):
            raise ValueError(f"Selected target {target} has no verified model")
        omitted.append(dict(target=target, reason=rows[0]["exclusion_reason"]))
    tmp = output.with_suffix(".tmp")
    tmp.write_text("\n".join(lines), encoding="utf-8")
    tmp.replace(output)
    write_json(output.with_name("results_summary.json"), dict(models=summary, untrained_labelled_targets=omitted,
               baseline_selection="Largest locked-date AP among five declared comparators; descriptive comparison.",
               uncertainty="Paired molecule bootstrap on one date, 300 draws; overlapping outer dates are repeated observations.",
               score_interpretation="Uncalibrated within-model ranking score"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--artifacts", type=Path, required=True)
    cli.add_argument("--out", type=Path, required=True)
    cli.add_argument("--labels-dir", type=Path)
    cli.add_argument("--panel", type=Path, default=PACKAGE / "artifacts/panel.parquet")
    args = cli.parse_args()
    render(args.artifacts, args.out, args.labels_dir, args.panel)

"""Historical research operations. All outputs go into a new generation."""

from datetime import date
import json
from pathlib import Path
import shutil

from .packages import digest, Problem

TITLES = {
    "phase_up_12m": "Повышение фазы",
    "phase_2_12m": "Исследование II фазы",
    "phase_3_12m": "Исследование III фазы",
    "new_trial_12m": "Новое исследование",
    "program_expansion_12m": "Расширение программы",
    "new_mesh_condition_12m": "Новое заболевание MeSH",
    "new_therapy_area_12m": "Новая область терапии",
    "new_lead_name_12m": "Новое имя спонсора",
    "trial_stopped_12m": "Досрочная остановка",
    "results_posted_12m": "Публикация результатов",
    "phase_up_24m": "Повышение фазы",
}
LEGACY = "phase_up_24m"


def load(path):
    return json.loads(path.read_bytes())


def labels(root, cache, vocab):
    from phase_rank.multitarget.targets import phase_labels
    from phase_rank.multitarget.registry_targets import build
    from phase_rank.extract import write_json

    panel = root / "panel"
    dated = root / "dated"
    write_json(
        dated / "sources.json",
        dict(cohort_sha256=digest(panel / "cohort.json"), snapshots=load(dated / "pairs.json")),
    )
    for filename in ("condition_vocabulary.json", "condition_vocabulary.parquet"):
        if vocab != root:
            shutil.copyfile(vocab / filename, root / filename)
    phase_labels(panel, root, months=[12, 24])
    build(cache, dated, panel, root, months=[12])


def fit(root, key, output):
    from phase_rank import train as phase_train
    from phase_rank.multitarget import train, train_report
    from phase_rank.extract import write_json

    panel = root / "panel"
    cohort = load(panel / "cohort.json")
    if cohort["identity"].get("normalizer_version") != 2 or key not in TITLES:
        raise Problem("Требуется панель MIRA + V2.")
    day = date.fromisoformat(cohort["snapshots"][-1]["date"])
    dest = output / key
    print("Обучение", key, flush=True)
    if key == LEGACY:
        dest.mkdir(parents=True, exist_ok=True)
        for name in (
            "cohort.json",
            "panel.parquet",
            "registrations.parquet",
            "identity_coverage_by_date.parquet",
        ):
            shutil.copyfile(panel / name, dest / name)
        phase_train.run(dest)
        meta = load(dest / "model.json")
        meta.update(
            normalizer_version=2,
            identity_namespace="pharmaradar.mira.v2",
            model_id=f"catboost_phase_up_24m_{day:%Y%m%d}_v2",
            target="phase_up",
            horizon_months=24,
            score_kind="uncalibrated_ranking_score",
            score_interpretation="Балл ранжирования. Вероятность не калибрована.",
            target_definition="Новая регистрация исследования с повышением клинической фазы.",
            risk_set="Экспериментальная роль, исторический максимум фазы от ранней I до III.",
            source_sha256={"cohort": digest(panel / "cohort.json"), "panel": digest(panel / "panel.parquet")},
        )
        write_json(dest / "model.json", meta)
        phase_train.score(dest, dest / "panel.parquet", day, dest / "replay.csv")
        if digest(dest / "replay.csv") != digest(dest / "latest_ranking.csv"):
            raise Problem("Повторный расчёт двухлетней модели не совпал.")
    else:
        train.train(
            root / "labels" / (key + ".parquet"), panel / "panel.parquet", panel / "cohort.json", output, day
        )
        train_report.verify(dest)
    write_json(
        dest / "validated.json",
        dict(
            issued_on=date.today().isoformat(),
            passport=digest(dest / "model.json"),
            metrics=digest(dest / "metrics.json"),
            cohort=digest(panel / "cohort.json"),
            normalizer_version=2,
        ),
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("--cache", type=Path)
    p.add_argument("--vocab", type=Path)
    p.add_argument("--fit", nargs="+", choices=list(TITLES))
    a = p.parse_args()
    if a.cache:
        labels(a.root, a.cache, a.vocab)
    for name in a.fit or []:
        fit(a.root, name, a.root / "models")

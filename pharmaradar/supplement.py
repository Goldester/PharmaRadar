"""Isolated optional MIRA runtime. Only a locally trusted interpreter is executable."""

import json
import os
import subprocess
import time

from .packages import Problem, digest
from .scoring import fingerprint


def cached(cache, labels, engine):
    """Reuse individual decisions across dated batches, including explicit empty results."""
    import polars as pl

    wanted = set(labels)
    result = {}
    for manifest in sorted(cache.glob("*/historical_mira.json")):
        receipt = json.loads(manifest.read_bytes())
        folder = manifest.parent
        if receipt.get("engine") != engine:
            continue
        table = folder / "historical_mira.parquet"
        evidence = folder / "historical_mira_ner.parquet"
        ner = receipt.get("ner_evidence", {}).get("artifact_sha256")
        if not ner:
            continue  # interrupted before the complete dictionary/NER receipt
        if digest(table) != receipt["decisions_sha256"] or digest(evidence) != ner:
            raise Problem("Повреждена квитанция дополнительных решений MIRA.")
        for name, ids in pl.read_parquet(table, columns=["label", "typed_ids"]).iter_rows():
            if name in wanted:
                if ids is None or (name in result and sorted(result[name]) != sorted(ids)):
                    raise Problem("Кеш MIRA содержит противоречивые назначения.")
                result[name] = ids
    return result


def decisions(paths, cache, labels, engine, emit=lambda msg: None):
    result = cached(cache, labels, engine)
    missing = sorted(set(labels) - result.keys())
    emit(f"MIRA · сохранено {len(result):,} решений, требуется {len(missing):,}")
    if missing:
        run_batch(paths, cache, missing, engine, emit)
        result = cached(cache, labels, engine)
    if set(result) != set(labels):
        raise Problem("Отсутствует проверенное решение MIRA.")
    return result


def run_batch(paths, cache, labels, engine, emit):
    folder = cache / fingerprint([engine, labels])
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "request.json").write_text(json.dumps(dict(labels=labels, engine=engine)), encoding="utf8")
    if not paths["mira_python"].is_file():
        raise Problem(
            f"Для {len(labels)} новых написаний нужен локальный runtime MIRA. Неизвестные решения нельзя заменять пустыми."
        )
    # The trusted assets directory contains the pinned original project, never an upload.
    code = """
from pathlib import Path
import sys,json,re
from radar.catalog.registry_alias_mapper import map_batch
p=Path(sys.argv[1])
r=json.loads((p/'request.json').read_bytes())
try:
    x=map_batch(r['labels'],r['engine'],Path(sys.argv[2]),p)
except Exception as exc:
    if isinstance(exc, MemoryError) or re.search(r'1455|out of memory|paging file',str(exc),re.I):
        raise SystemExit(75)
    raise
(p/'typed.json').write_text(json.dumps(x),encoding='utf8')
"""
    env = {
        k: v
        for k, v in os.environ.items()
        if not any(t in k.upper() for t in ("KEY", "TOKEN", "PASSWORD", "SECRET"))
    }
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    from .setup import runtime_root

    runtime = runtime_root(paths)
    result = subprocess.Popen(
        [str(paths["mira_python"]), "-s", "-c", code, str(folder), str(runtime)],
        cwd=paths["assets"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    started = time.monotonic()
    while result.poll() is None:
        elapsed = int(time.monotonic() - started)
        if elapsed > 7200:
            result.kill()
            result.wait()
            raise Problem("Истекло время ожидания локальной MIRA.")
        stage = "Загружаю среду MIRA"
        if (folder / "mira_inventory.json").exists():
            stage = "Проверяю названия через MIRA"
        if (folder / "historical_mira.parquet").exists():
            stage = "Сверяю назначения MIRA"
        emit(f"{stage} · {len(labels):,} написаний · {elapsed // 60} мин {elapsed % 60} с")
        try:
            result.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
    if result.returncode == 75:
        raise Problem("Не хватает памяти для среды MIRA. Заверши другие тяжёлые вычисления и повтори обновление.")
    if result.returncode:
        raise Problem("MIRA не завершила нормализацию новых названий. Проверь среду и версию словарей.")
    found = json.loads((folder / "typed.json").read_bytes())
    if set(found) != set(labels) or any(not isinstance(v, list) for v in found.values()):
        raise Problem("Нет проверенного решения MIRA для каждого нового названия.")
    return found

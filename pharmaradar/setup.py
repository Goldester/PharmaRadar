"""Attach an existing corpus only with explicit, native confirmation of local trust."""

from pathlib import Path
import re

from radar.registries.regulatory_refresh import atomic
from .engine import root, load
from .packages import Problem


def runtime_root(paths):
    exe = Path(paths["mira_python"])
    # Windows .venv/Scripts/python.exe and Unix .venv/bin/python.
    if len(exe.parents) >= 4 and exe.parents[2].name == "Mira":
        return exe.parents[3]
    return paths["assets"]


def discover(selected, base):
    """Inspect only known layouts. Never execute imported code to discover paths."""
    selected = Path(selected).resolve()
    options = [selected, selected / "PharmaRadar", selected / "assets"]
    assets = next(
        (
            r
            for r in options
            if (r / "Mira/release-state/CURRENT_VALIDATED").is_file()
            and (r / "radar/catalog/registry_alias_mapper.py").is_file()
        ),
        None,
    )
    if not assets:
        raise Problem(
            "Не найдена исследовательская копия с проверенным поколением MIRA и кодом нормализации."
        )
    roots = list(dict.fromkeys([assets, selected, assets.parent]))

    def choose(locations, marker, default):
        for r in roots:
            for loc in locations:
                if (r / loc / marker).exists():
                    return r / loc
        return default

    p = dict(
        assets=assets,
        catalog=choose(["data/molecule_crosswalk", "catalog"], "molecule_catalog.sqlite", base / "catalog")
        / "molecule_catalog.sqlite",
        historical=choose(
            ["phase_rank/artifacts", "historical"], "historical_mira.json", base / "historical"
        ),
        cache=choose(["tmp/phase-rank", "cache"], "raw/20201201/receipt.json", base / "cache"),
        vocab=choose(["tmp/multitarget-data", "vocab"], "condition_vocabulary.parquet", base),
        archives=choose(
            ["data/history_2020-11-26_2026-11-26/aact", "archives", "aact"],
            "20260901_flat.zip",
            base / "archives",
        ),
    )
    options = [r / "Mira" / ".venv" / f for r in roots for f in ("Scripts/python.exe", "bin/python")]
    p["mira_python"] = next((a for a in options if a.is_file()), base / "mira-env/bin/python")
    return p


def inspect(p):
    mira = p["assets"] / "Mira"
    marker = mira / "release-state/CURRENT_VALIDATED"
    gen = marker.read_text("ascii").strip()
    if not re.fullmatch("[A-Za-z0-9_-]{1,128}", gen):
        raise Problem("Некорректный идентификатор поколения MIRA.")
    folder = mira / "release-state/validated" / gen
    baseline = mira / "results/baseline.json"
    hist = p["historical"] / "historical_mira.json"
    files = [
        folder / "receipt.json",
        folder / "clinical_report.parquet",
        p["catalog"],
        hist,
        hist.with_suffix(".parquet"),
        p["historical"] / "mira_spellings.parquet",
        baseline,
        mira / "results/unii_chembl.parquet",
        mira / "results/legacy.parquet",
        mira / "data/26.09/drug_molecule/00000000.parquet",
    ]
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        raise Problem("Не хватает файлов проверенного корпуса: " + ", ".join(missing))
    receipt = load(folder / "receipt.json")
    if (
        receipt.get("generation") != gen
        or not receipt.get("engine")
        or load(hist).get("engine") != receipt["engine"]
    ):
        raise Problem("Исторические решения относятся к другому поколению MIRA.")
    pin = load(baseline).get("catalog_sha256", "")
    if not re.fullmatch("[0-9a-f]{64}", pin):
        raise Problem("Нет контрольной суммы исходного каталога.")
    # The original baseline file may itself be supplied as the main catalog.
    issues = []
    if not (p["catalog"].parent / "pinned" / (pin + ".sqlite")).is_file():
        issues.append(
            "Нет закреплённой исходной копии каталога. Для версии с новыми синонимами она обязательна."
        )
    if not p["mira_python"].is_file() or not (runtime_root(p) / "Mira/.runtime").is_dir():
        issues.append("Для новых написаний потребуется отдельное окружение MIRA с локальными ресурсами.")
    if (
        not (p["cache"] / "raw/20201201/receipt.json").exists()
        and not (p["archives"] / "20201201_flat.zip").exists()
    ):
        issues.append(
            "В выбранной копии нет начального среза AACT для обучения. Архивы можно импортировать отдельно."
        )
    return issues


def attach(base, selected, confirm):
    paths = discover(selected, base)
    values = {k: str(v) for k, v in paths.items()}
    text = (
        "При обновлении программа сможет запустить Python и скрипты из этих папок "
        "с твоими правами, читать корпус и дополнять кеш. "
        "Подключай только собственную проверенную копию. "
        "Новые привязки заменят прежние настройки движка.\n\n"
        + "\n".join(f"{k} — {v}" for k, v in values.items())
        + f"\nMIRA — {runtime_root(paths) / 'Mira'}\n\n"
        "У тебя есть право использовать эти данные и ты доверяешь указанным программам?"
    )
    if not confirm(text):
        return dict(connected=False, missing=[], message="Подключение отменено.")
    missing = inspect(paths)
    atomic(base / "inputs.json", values)
    return dict(
        connected=True,
        missing=missing,
        paths=values,
        message="Пути сохранены. Проверка контрольных сумм выполняется при сборке.",
    )


def connect(store):
    """The HTTP request cannot supply a path or confirm the trust prompt."""
    try:
        from tkinter import Tk, filedialog, messagebox

        window = Tk()
    except Exception:
        raise Problem("Диалог ОС недоступен. Для подключения нужна локальная графическая сессия.") from None
    try:
        window.withdraw()
        window.attributes("-topmost", True)
        path = filedialog.askdirectory(parent=window, title="Доверенная исследовательская копия PharmaRadar")
        if not path:
            return dict(connected=False, missing=[], message="Каталог не выбран.")

        def confirm(text):
            return messagebox.askyesno(
                "Запуск локальных программ", text, default="no", icon="warning", parent=window
            )

        return attach(root(store), path, confirm)
    except (OSError, ValueError, KeyError) as exc:
        if isinstance(exc, Problem):
            raise
        raise Problem(
            "Не удалось прочитать корпус или сохранить настройки. Проверь файлы и права доступа."
        ) from None
    finally:
        window.destroy()

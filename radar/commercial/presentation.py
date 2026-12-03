"""Curator report supplements and read-only CatBoost v1 validation."""
import argparse
from collections import defaultdict
from hashlib import sha256
from html import escape
import json
from math import fsum
from pathlib import Path
from urllib.parse import urlsplit

from .market import calculate
from .valuation import render_valuation


KS = (1, 2, 3, 5, 10, 20, 100)
PHASES = {"Все": None, "Ранняя I": 0.5, "I": 1.0, "II": 2.0, "III": 3.0}
RETATRUTIDE = "CHEMBL5095485"
TRIUMPH = "NCT05929066"


def validation_metrics(path):
    from phase_rank.train import top_hits
    return _metrics_from_predictions(path, top_hits)


def _metrics_from_predictions(path, top_hits):
    import numpy as np
    from pyarrow import parquet

    predictions = parquet.read_table(path, columns=["as_of", "baseline_phase", "y", "catboost"])
    by_date = defaultdict(list)
    for row in predictions.to_pylist():
        by_date[row["as_of"]].append((row["baseline_phase"], row["y"], row["catboost"]))
    folds = []
    for day, records in sorted(by_date.items()):
        phases = {}
        for label, phase in PHASES.items():
            selected = records if phase is None else [row for row in records if row[0] == phase]
            truth = np.array([row[1] for row in selected])
            score = np.array([row[2] for row in selected])
            top = {str(k): {"hits": top_hits(truth, score, k), "slots": min(k, len(selected))}
                   for k in KS if selected}
            phases[label] = {"n": len(selected), "positive": int(truth.sum()), "top": top}
        folds.append({"date": day.isoformat(), "phases": phases})
    target = next(fold for fold in folds if fold["date"] == "2024-09-01")
    mean = {}
    for phase in PHASES:
        mean[phase] = {}
        for k in KS:
            values = [f["phases"][phase]["top"][str(k)] for f in folds
                      if str(k) in f["phases"][phase]["top"]]
            if values:
                mean[phase][str(k)] = {"hits": fsum(v["hits"] for v in values) / len(values),
                                       "precision": fsum(v["hits"] / v["slots"] for v in values) / len(values)}
    return {"date": target["date"], "phases": target["phases"], "folds": [f["date"] for f in folds],
            "mean": mean, "sha256": sha256(path.read_bytes()).hexdigest()}


def metric_rows(data):
    for phase in PHASES:
        row = data["phases"][phase]
        values = [row["top"].get(str(k)) for k in KS]
        yield [phase, row["n"], row["positive"], *[
            f'{v["hits"]:g}/{v["slots"]} ({100 * v["hits"] / v["slots"]:.1f}%)' if v else "—"
            for v in values
        ]]


def mean_rows(data):
    for phase in PHASES:
        values = [data["mean"][phase].get(str(k)) for k in KS]
        yield [phase, *[f'{v["hits"]:.2f} ({v["precision"]:.1%})' if v else "—" for v in values]]


def markdown_metrics(data):
    def table(head, rows):
        return "\n".join("| " + " | ".join(map(str, row)) + " |"
                         for row in [head, ["---"] * len(head), *rows])
    heads = [f"P@{k}" for k in KS]
    return (f'# CatBoost v1 · {data["date"]}\n\n'
            f'Parquet SHA-256: `{data["sha256"]}`\n\n'
            'Попадания и Precision@K. При равенстве баллов на границе используются ожидаемые попадания '
            'по исходной функции top_hits.\n\n'
            + table(["Фаза", "N", "Событий", *heads], metric_rows(data))
            + f'\n\nСредние попадания и Precision@K по {len(data["folds"])} срезам '
            + f'({", ".join(data["folds"])}).\n\n'
            + table(["Фаза", *heads], mean_rows(data)) + "\n")


def _table(head, rows):
    return "<table><thead><tr>" + "".join(f"<th>{escape(h)}</th>" for h in head) + "</tr></thead><tbody>" + "".join(
        "<tr>" + "".join(f"<td>{escape(str(value))}</td>" for value in row) + "</tr>" for row in rows
    ) + "</tbody></table>"


def render_metrics(data):
    if not data:
        return ""
    heads = [f"P@{k}" for k in KS]
    return ('<section><h2>Историческая проверка CatBoost v1</h2>'
            f'<p>Срез {escape(data["date"])}. В ячейке — попадания, размер отбора и Precision. '
            'При равных баллах на границе — ожидаемое число попаданий.</p>'
            + _table(["Фаза", "Молекул", "Событий", *heads], metric_rows(data))
            + f'<details><summary>Средние по {len(data["folds"])} историческим срезам</summary>'
            + _table(["Фаза", *heads], mean_rows(data)) + '</details></section>')


def attach_case(batch, dossier, competitors=None, valuation=None):
    cohort = dossier.get("cohort", {})
    if cohort.get("nct") != TRIUMPH:
        raise ValueError(f"Expected a verified TRIUMPH-1 dossier ({TRIUMPH})")
    if not any("retatrutide" in (drug.get("name") or "").casefold()
               for drug in cohort.get("interventions", [])):
        raise ValueError("TRIUMPH-1 record does not identify retatrutide")
    program = next(row for row in batch["programs"] if row["molecule_id"] == RETATRUTIDE)
    program["curator_case"] = {"dossier": dossier, "competitors": competitors, "valuation": valuation}


def _href(url, label):
    href = url or ""
    if urlsplit(href).scheme not in {"http", "https"}:
        return escape(label)
    return f'<a href="{escape(href, quote=True)}" rel="noopener noreferrer">{escape(label)}</a>'


def _competitors(report):
    if not report:
        return ""
    stats = report["summary"]
    grls = report["grls"]
    out = [f'<p><b>Снимок ГРЛС от {escape(grls["as_of"])}.</b> Найдено записей по МНН семаглутид: {stats["grls_active_product_rows"]}. '
           f'Локальных снимков закупок: {stats["local_procurement_snapshots"]}, '
           f'строк по этому МНН: {stats["local_procurement_contract_lines"]}. '
           'Поиск по архиву не устанавливает общий объём закупок в РФ.</p>']
    prices = report["price_registry"]
    rows = prices.get("rows", [])
    if rows:
        selected = [row for row in rows if "велгия" in (row.get("brand") or "").casefold()
                    and "2.4 мг" in (row.get("presentation") or "").replace(",", ".")]
        if selected:
            out.append(f'<p><b>Ценовой ориентир по конкуренту.</b> Минздрав вернул '
                       f'{len(rows)} нормализованных строк по МНН из {prices["reported_count"] or "неизвестного числа"} '
                       'по счётчику реестра. Ниже — предельные цены за упаковку 2,4 мг без НДС. '
                       'Чистая цена ретатрутида неизвестна.</p><ul>')
            for price in selected:
                label = f'{price["brand"]} · {price["ceiling_rub_ex_vat"]} ₽ · {price["status_label"]}'
                out.append(f'<li>{_href(price["registry_url"], label)}. {escape(price["presentation"])}</li>')
            out.append('</ul>')
        else:
            out.append('<p>В проверенной выборке реестра цен нет цены для выбранного бренда Велгия.</p>')
    else:
        out.append('<p>Сопоставимая цена из реестра Минздрава не получена.</p>')
    return "".join(out)


def _scenario_calculator(custom_units=False):
    # The existing chronic-demand calculator supplies patient-to-dose conversion.
    # A single start is a unit coefficient here, not an estimate of patient demand.
    inputs = {key: {"value": value, "status": "scenario", "assumption": "Единица расчёта"}
              for key, value in {"existing_eligible": 1, "new_eligible_annual": 0,
                                 "access_fraction": 1, "share_fraction": 1, "duration_months": 12,
                                 "units_per_month": 52 / 12, "net_price_per_unit": 0}.items()}
    factor = calculate("chronic", inputs)["units_annual"]
    scenarios = ("Пессимистичный", "Базовый", "Оптимистичный")
    headings = "".join(f'<th scope="col">{label}</th>' for label in scenarios)
    inputs = (
        ("Начнут лечение за год", "1", ""), ("Цена нетто за дозу, ₽", "any", ""),
        ("Переменные затраты за дозу, ₽", "any", ""), ("Роялти, % выручки", "any", "max=100"),
        ("Постоянные затраты за год, ₽", "any", ""), ("Вес сценария, %", "any", "max=100"),
    )
    rows = [
        f'<tr><th scope="row">{name}</th>' + "".join(
            f'<td><input type="number" min="0" {maximum} step="{step}" '
            f'aria-label="{label}. {name}" style="width:8em;max-width:100%"></td>'
            for label in scenarios
        ) + '</tr>' for name, step, maximum in inputs
    ]
    rows.extend(
        f'<tr><th scope="row">{name}</th>' + '<td><output>—</output></td>' * 3 + '</tr>'
        for name in ("Выручка, ₽", "Операционные затраты, ₽", "Операционная прибыль, ₽",
                     "Начнут для окупаемости")
    )
    return (
        '<h4>Ожидаемая прибыль и риск убытка · три сценария</h4>'
        '<p>Введите значения и веса сценариев. Веса должны в сумме дать 100%. '
        'Оценка относится к первому году после запуска. В неё входят операционные расходы и роялти.</p>'
        + ('<p>Цена и переменные затраты должны быть указаны за одну и ту же единицу отпуска.</p>'
           if custom_units else '<p>Единица цены — одна доза. При равномерном старте и без выбывания '
           f'получается около {factor:.1f} доз в первый календарный год на начавшего.</p>')
        + f'<div id="threshold-calc" data-factor="{factor}">'
        + ('<p><label>Единиц отпуска на начавшего за первый год '
           '<input id="units-per-starter" type="number" min="0" step="any"></label></p>' if custom_units else '')
        +
        '<label><input id="infer-base" type="checkbox"> Оценивать пустые поля базового сценария '
        'как середину между крайними сценариями</label>'
        '<p><small>Середина — расчётное допущение. Веса сценариев и показатели без двух опорных значений '
        'остаются за аналитиком.</small></p>'
        '<div style="overflow-x:auto"><table><thead><tr><th scope="col">Параметр</th>'
        f'{headings}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        '<p id="imputation-note" aria-live="polite"></p>'
        '<p id="expected-finance" aria-live="polite">Для расчёта ожидания заполните веса и финансовые поля.</p>'
        '</div>'
        '''
        <script>
        (() => {
          const panel = document.getElementById("threshold-calc");
          const interpolate = panel.querySelector("#infer-base");
          const status = panel.querySelector("#expected-finance");
          const unitsField = panel.querySelector("#units-per-starter");
          const fmt = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 0});
          const pct = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 2});
          const money = value => value === null ? "—" : fmt.format(value) + " ₽";
          const inputRows = [...panel.querySelectorAll("tbody tr")].slice(0, 6)
            .map(row => [...row.querySelectorAll("input")]);
          const outputRows = [...panel.querySelectorAll("tbody tr")].slice(6)
            .map(row => [...row.querySelectorAll("output")]);

          function update() {
            const factor = unitsField
              ? (unitsField.validity.valid && Number(unitsField.value) > 0 ? Number(unitsField.value) : null)
              : Number(panel.dataset.factor);
            panel.dataset.ready = "false";
            let inferred = 0;
            const values = inputRows.map((row, i) => {
              const numbers = row.map(field => field.value !== "" && field.validity.valid
                ? Number(field.value) : null);
              const [low, base, high] = numbers;
              row[1].placeholder = "";
              if (i < 5 && interpolate.checked && base === null && row[1].value === ""
                  && low !== null && high !== null) {
                const midpoint = (low + high) / 2;
                numbers[1] = i === 0 ? Math.round(midpoint) : midpoint;
                row[1].placeholder = String(numbers[1]);
                inferred++;
              }
              return numbers;
            });
            panel.querySelector("#imputation-note").textContent = inferred
              ? "Пустые поля базового сценария с рассчитанным значением: " + inferred + "." : "";

            const outcomes = [0, 1, 2].map(index => {
              const [starts, price, unitCost, royalty, fixed, weight] = values.map(row => row[index]);
              const units = starts === null || factor === null ? null : starts * factor;
              const revenue = units === null || price === null ? null : units * price;
              const knownCosts = ![price, unitCost, royalty, fixed].includes(null);
              const costs = units === null || !knownCosts ? null : fixed + units * (unitCost + price * royalty / 100);
              const profit = costs === null || revenue === null ? null : revenue - costs;
              const margin = knownCosts ? price * (1 - royalty / 100) - unitCost : null;
              const threshold = margin === null || factor === null ? "—" : margin <= 0 ? "Маржа ≤ 0"
                : fmt.format(Math.ceil(fixed / (factor * margin)));
              [money(revenue), money(costs), money(profit), threshold].forEach((value, i) => {
                outputRows[i][index].textContent = value;
              });
              return {revenue, costs, profit, weight};
            });
            if (factor === null) {
              status.textContent = "Укажите положительное число единиц отпуска на начавшего лечение.";
              return;
            }
            if (outcomes.some(outcome => outcome.weight === null)
                || Math.abs(outcomes.reduce((sum, outcome) => sum + outcome.weight, 0) - 100) > 1e-8) {
              status.textContent = "Укажите вес каждого сценария. Сумма весов должна быть 100%.";
              return;
            }
            const included = outcomes.filter(outcome => outcome.weight > 0);
            if (included.some(outcome => outcome.profit === null)) {
              status.textContent = "Заполните финансовые поля в сценариях с положительным весом.";
              return;
            }
            const expected = key => included.reduce((sum, outcome) => sum + outcome[key] * outcome.weight / 100, 0);
            const lossRisk = included.reduce((sum, outcome) => sum + (outcome.profit < 0 ? outcome.weight : 0), 0);
            status.textContent = "Ожидаемая выручка " + money(expected("revenue"))
              + " · ожидаемые затраты " + money(expected("costs"))
              + " · ожидаемая операционная прибыль " + money(expected("profit"))
              + " · риск убытка по заданным сценариям " + pct.format(lossRisk) + "%.";
            panel.dataset.ready = "true";
          }

          panel.addEventListener("input", update);
          update();
        })();
        </script>
        '''
    )


def render_case(case):
    cohort = case["dossier"]["cohort"]
    searches = case["dossier"].get("searches", [])
    found = len(case["dossier"].get("evidence_candidates", []))
    # Rosstat: sums of five-year age groups 35–39 through 70–74, 1 January 2024.
    # The prevalence factors are the male/female observations in ESSE-RF3.
    obesity = 35_890_392 * 0.300 + 43_745_244 * 0.395
    return (
        '<h3>Разбор для куратора · ретатрутид при ожирении</h3>'
        f'<p><b>Факт.</b> Взрослые с ИМТ ≥30 либо ≥27 при наличии сопутствующего заболевания, связанного '
        f'с массой тела. Изученная популяция без диабета. {_href(cohort["source"]["url"], "TRIUMPH-1 · " + TRIUMPH)}</p>'
        f'<p><b>Факт.</b> ЭССЕ-РФ3, 15 регионов, 2020–2022 годы, 28 731 человек 35–74 лет. '
        'Ожирение по ИМТ — 30,0% мужчин и 39,5% женщин в обследованной возрастной группе. '
        f'{_href("https://doi.org/10.15829/1728-8800-2023-3793", "Первичная публикация ЭССЕ-РФ3")}</p>'
        f'<p><b>Оценка.</b> Около {obesity / 1e6:.0f} млн россиян 35–74 лет с ожирением по ИМТ. '
        'Расчёт переносит наблюдения ЭССЕ-РФ3 на 35,89 млн мужчин и 43,75 млн женщин того же возраста '
        'на начало 2024 года. Это ориентир распространённости при допущении переносимости региональных долей. '
        f'{_href("https://www.rosstat.gov.ru/storage/mediabank/Soc_pol_2025.pdf#page=30", "Росстат · распределение по полу и возрасту")}</p>'
        '<p><b>Неизвестно.</b> Число россиян, одновременно отвечающих критериям ИМТ, '
        'сопутствующих заболеваний и исключения диабета. Численность имеющих доступ и доля назначений также '
        'требуют отдельных данных. Распространённость в выборке не переводится в годовой приток.</p>'
        f'<p>Автоматический поиск по этому протоколу. Europe PMC ответил на '
        f'{sum(s.get("status") == "ok" for s in searches)} из {len(searches)} запросов. '
        f'Извлечено численных фрагментов для проверки: {found}.</p>'
        '<p>Рыночный ориентир — семаглутид 2,4 мг для контроля веса, включая Велгию. '
        f'{_href("https://grls.pharm-portal.ru/grls/db21549b-629b-4c6b-944a-c060062dce21", "Карточка РУ Велгии")}</p>'
        + _competitors(case.get("competitors")) + render_valuation(case.get("valuation")) + _scenario_calculator()
    )


def render_workbench():
    return (
        '''<!doctype html><html lang="ru"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>PharmaRadar · калькулятор</title>
        <style id="workbench-style">
        body{font:16px system-ui;color:#183148;background:#f3f7f7;margin:0}
        main{max-width:960px;margin:auto;padding:24px 16px}
        h1{margin:0 0 16px}h4{font-size:1.2rem;margin:0 0 8px}
        section{background:white;border:1px solid #cadce0;border-radius:12px;padding:16px;margin:14px 0}
        .fields{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
        .fields label{display:grid;gap:5px}input,textarea,button{font:inherit}
        input:not([type=checkbox]),textarea{border:1px solid #80959b;border-radius:5px;padding:5px;box-sizing:border-box}
        table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px;border-bottom:1px solid #dbe5e8}
        button{cursor:pointer;border:0;background:#175b63;color:white;padding:10px 15px;border-radius:6px}
        #expected-finance{background:#e8f4f4;padding:12px;border-radius:5px}
        #export-status{margin-left:8px} .report-notes{white-space:pre-wrap}
        @media print{body{background:white}main{padding:0}}
        </style></head><body><main>
        <h1>PharmaRadar · коммерческий калькулятор</h1>
        <section class="fields" aria-label="Программа">
          <label>Молекула или препарат<input id="asset" required></label>
          <label>Показание и когорта<input id="indication"></label>
          <label>Источники и допущения<textarea id="notes" rows="2"></textarea></label>
        </section><section>'''
        + _scenario_calculator(custom_units=True)
        + '''
        <button type="button" id="export-report">Сформировать и скачать отчёт</button>
        <span id="export-status" role="status"></span></section></main>
        <script>
        document.getElementById("export-report").addEventListener("click", () => {
          const asset = document.getElementById("asset");
          const label = asset.value.trim();
          const status = document.getElementById("export-status");
          const panel = document.getElementById("threshold-calc");
          if (!label) {
            status.textContent = "Введите название молекулы или препарата.";
            asset.focus();
            return;
          }
          if (panel.dataset.ready !== "true") {
            status.textContent = document.getElementById("expected-finance").textContent;
            return;
          }

          const doc = document.implementation.createHTMLDocument(label + " · коммерческий отчёт");
          doc.documentElement.lang = "ru";
          const charset = doc.createElement("meta");
          charset.setAttribute("charset", "utf-8");
          doc.head.prepend(charset);
          doc.head.append(document.getElementById("workbench-style").cloneNode(true));
          const main = doc.createElement("main");
          const add = (tag, value) => {
            const element = doc.createElement(tag);
            element.textContent = value;
            main.append(element);
            return element;
          };
          add("h1", label + " · коммерческий отчёт");
          add("p", "Показание и когорта: " + (document.getElementById("indication").value.trim() || "не указаны"));
          add("p", "Источники и допущения: " + (document.getElementById("notes").value.trim() || "не указаны"))
            .className = "report-notes";
          add("p", "Единиц отпуска на начавшего в первый год: " + document.getElementById("units-per-starter").value);
          const table = panel.querySelector("table").cloneNode(true);
          const original = [...panel.querySelectorAll("table input")];
          table.querySelectorAll("input").forEach((field, index) => {
            const source = original[index];
            const entered = source.validity.valid ? source.value : "";
            field.replaceWith(doc.createTextNode(entered || (source.placeholder
              ? source.placeholder + " (середина диапазона)" : "—")));
          });
          main.append(table);
          add("p", document.getElementById("expected-finance").textContent).id = "expected-finance";
          add("p", "Расчёт основан на введённых сценариях и их весах. Горизонт — первый год после запуска. "
            + "Затраты до запуска и вероятность выхода на рынок в расчёт не входят.");
          doc.body.append(main);
          const url = URL.createObjectURL(new Blob(["<!doctype html>", doc.documentElement.outerHTML],
            {type: "text/html;charset=utf-8"}));
          const link = document.createElement("a");
          link.href = url;
          link.download = "PharmaRadar-Report.html";
          document.body.append(link);
          link.click();
          link.remove();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
          status.textContent = "Отчёт сформирован.";
        });
        </script></body></html>'''
    )


def main():
    from .catboost import render_catboost

    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    metrics = sub.add_parser("metrics")
    metrics.add_argument("parquet", type=Path)
    metrics.add_argument("--out", type=Path, required=True)
    metrics.add_argument("--json", type=Path, required=True)
    render = sub.add_parser("report")
    render.add_argument("batch", type=Path)
    render.add_argument("--metrics", type=Path, required=True)
    render.add_argument("--case", type=Path)
    render.add_argument("--competitors", type=Path)
    render.add_argument("--valuation", type=Path, help="Risk-adjusted inputs and optional weighted scenarios")
    render.add_argument("--html", type=Path, required=True)
    workbench = sub.add_parser("calculator")
    workbench.add_argument("--html", type=Path, required=True)
    args = parser.parse_args()

    def read(path):
        return json.loads(path.read_text(encoding="utf-8"))

    if args.command == "metrics":
        data = validation_metrics(args.parquet)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown_metrics(data), encoding="utf-8")
        args.json.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif args.command == "calculator":
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_workbench(), encoding="utf-8")
    else:
        batch = read(args.batch)
        if args.valuation and not args.case:
            parser.error("--valuation requires --case")
        if args.case:
            attach_case(batch, read(args.case), read(args.competitors) if args.competitors else None,
                        read(args.valuation) if args.valuation else None)
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_catboost(batch, read(args.metrics)), encoding="utf-8")


if __name__ == "__main__":
    main()

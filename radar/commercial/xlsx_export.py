"""Traceable XLSX export for preliminary and approved commercial dossiers."""
from io import BytesIO
import json
import math
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

SCENARIO_SCHEMA = "pharmaradar.commercial.scenarios.v1"
ROUTE_SCHEMA = "pharmaradar.commercial.route_comparison.v1"
MAX_ROWS = 20000


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _cell(value):
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (dict, list, tuple)):
        value = _json(value)
    elif not isinstance(value, str):
        value = str(value)
    value = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", value)
    if value.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}:
        value = "'" + value
    return value if len(value) <= 32000 else value[:31980] + " [обрезано: лимит ячейки Excel]"


def _sheet(book, title, headers, rows):
    ws = book.create_sheet(title)
    ws.append(headers)
    for row in rows[:MAX_ROWS]:
        ws.append([_cell(v) for v in row])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="24445C")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        width = min(48, max(12, max((len(str(c.value or "")) for c in col[:120]), default=12) + 2))
        ws.column_dimensions[letter].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    return ws


def _cases(result):
    schema = result.get("schema")
    if schema == SCENARIO_SCHEMA:
        return [(name, None, case) for name, case in (result.get("cases") or {}).items() if isinstance(case, dict)]
    if schema == ROUTE_SCHEMA:
        out = []
        for route, envelope in (result.get("calculations") or {}).items():
            if isinstance(envelope, dict):
                for name, case in (envelope.get("cases") or {}).items():
                    if isinstance(case, dict):
                        out.append((name, route, case))
        return out
    return [("base", None, result)] if isinstance(result.get("candidate"), dict) else []


def _contracts(result):
    out = []
    for row in result.get("indication_dossiers") or []:
        if isinstance(row, dict):
            out.append((row.get("indication"), row.get("anchor_nct"), row.get("commercial_contract") or {}))
    labels = result.get("label_indication_dossiers") or {}
    for row in labels.get("dossiers") or []:
        if isinstance(row, dict):
            out.append((row.get("indication"), row.get("anchor_nct"), row.get("commercial_contract") or {}))
    return out


def _summary_rows(result, cases):
    rows = [
        ("Статус результата", result.get("status")),
        ("Путь доказательств", result.get("evidence_path")),
        ("Молекула", result.get("molecule") or result.get("query")),
        ("Схема", result.get("schema") or result.get("schema_version")),
        ("Предупреждение", "Предварительные и сценарные данные не являются подтверждёнными фактами."),
    ]
    for indication, nct, contract in _contracts(result):
        rows.extend([
            (f"Показание · {indication} · NCT", nct),
            (f"Коммерческий вывод · {indication}", (contract.get("commercial_conclusion") or {}).get("action")),
            (f"Статус вывода · {indication}", (contract.get("commercial_conclusion") or {}).get("status")),
            (f"Первый блокер · {indication}", contract.get("first_blocked_stage")),
            (f"Следующее действие · {indication}", contract.get("next_action")),
            (f"Пересмотреть при · {indication}", contract.get("reconsider_if")),
            (f"Подтверждения · {indication}", contract.get("review_gates")),
        ])
    for name, route, case in cases:
        candidate = case.get("candidate") or {}
        rows.extend([
            (f"Сценарий · {route or 'маршрут'} · {name}", case.get("status")),
            (f"Кандидат · {route or 'маршрут'} · {name}", candidate.get("label")),
            (f"Показание · {route or 'маршрут'} · {name}", candidate.get("indication")),
            (f"NCT · {route or 'маршрут'} · {name}", candidate.get("nct")),
        ])
    if result.get("schema") == ROUTE_SCHEMA:
        rows.extend([
            ("Решение по маршрутам", (result.get("decision") or {}).get("action")),
            ("Следующее действие по маршрутам", (result.get("decision") or {}).get("next_action")),
            ("Пересмотреть при", (result.get("decision") or {}).get("reconsider_if")),
            ("Отказ / no-project", result.get("refusal")),
            ("Ограничение сравнения", result.get("limitations")),
        ])
    return rows


def _flatten_funnel(value, path):
    out = []
    if isinstance(value, dict):
        if "value" in value and any(k in value for k in ("status", "unit", "source", "source_date", "assumption")):
            out.append((path, value.get("value"), value.get("unit"), value.get("status"),
                        value.get("source_date") or value.get("date") or value.get("observed_on"), value.get("source"), value.get("locator"),
                        value.get("method"), value.get("assumption"), value.get("missing_reason")))
            for key, child in value.items():
                if key not in {"value", "unit", "status", "source_date", "source", "locator", "method", "assumption", "missing_reason"}:
                    out.extend(_flatten_funnel(child, path + "." + str(key)))
        else:
            for key, child in value.items():
                out.extend(_flatten_funnel(child, path + "." + str(key)))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            out.extend(_flatten_funnel(child, f"{path}[{index}]"))
    else:
        out.append((path, value, None, None, None, None, None, None, None, None))
    return out


def _funnel_rows(result):
    rows = []
    for indication, nct, contract in _contracts(result):
        funnel = contract.get("funnel") or {}
        for section in ("actual", "scoped_market", "prices", "foreign_price_references",
                        "fixed_course", "regimen_exposure", "published_cohort_funnels"):
            value = funnel.get(section)
            if value is not None:
                rows.extend(_flatten_funnel(value, f"{indication} · {nct or 'без NCT'} · {section}"))
        for name, scenario in (contract.get("scenarios") or {}).items():
            scenario = scenario or {}
            rows.extend([
                (f"{indication} · {name} · status", scenario.get("status"), None, None, None, None, None, None, None, None),
                (f"{indication} · {name} · patient_forecast", scenario.get("patient_forecast"), None, None, None, None, None, None, None, None),
                (f"{indication} · {name} · cashflow", scenario.get("cashflow"), None, None, None, None, None, None, None, None),
            ])
    return rows


def _scenario_rows(cases):
    rows = []
    for name, route, case in cases:
        prefix = f"{route or 'dossier'} · {name}"
        cashflow = case.get("cashflow") or {}
        for owner, perspective in (cashflow.get("perspectives") or {}).items():
            metrics = perspective.get("metrics") or {}
            currency = (case.get("integration") or {}).get("currency") or (case.get("cashflow_model") or {}).get("currency")
            rows.append((prefix, case.get("status"), owner, perspective.get("status"),
                         perspective.get("route"), metrics.get("expected_npv"), currency,
                         metrics.get("expected_inflows_pv"), metrics.get("expected_outflows_pv"),
                         metrics.get("irr"), metrics.get("discounted_payback_year"),
                         metrics.get("peak_funding_expected"), metrics.get("peak_funding_p90"),
                         metrics.get("probability_positive_npv"), perspective.get("missing_inputs")))
    return rows


def _annual_rows(cases):
    rows = []
    for name, route, case in cases:
        prefix = f"{route or 'dossier'} · {name}"
        forecast = case.get("patient_forecast") or {}
        sku = case.get("sku_finance") or {}
        sku_years = {x.get("calendar_year"): x for x in sku.get("annual_schedule") or []}
        for year in forecast.get("annual_schedule") or []:
            sku_year = sku_years.get(year.get("calendar_year"), {})
            presentations = sku_year.get("presentations") or []
            if presentations:
                for p in presentations:
                    rows.append((prefix, year.get("calendar_year"), year.get("treatment_starts"),
                        year.get("patient_months"), year.get("active_patients_year_end"),
                        year.get("treatment_courses"), p.get("presentation_id"), p.get("forecast_packs"),
                        p.get("revenue"), p.get("variable_cogs"), p.get("manufacturing_fee"),
                        p.get("partner_variable_cogs"), p.get("contribution"), p.get("partner_contribution"),
                        "RUB", p.get("economic_evidence"), p.get("dispensing_trace")))
            else:
                rows.append((prefix, year.get("calendar_year"), year.get("treatment_starts"),
                    year.get("patient_months"), year.get("active_patients_year_end"),
                    year.get("treatment_courses"), None, year.get("treatment_units"),
                    year.get("gross_net_price_revenue"), year.get("variable_manufacturing_cost"),
                    None, None, year.get("operating_contribution"), None,
                    (case.get("integration") or {}).get("currency"), forecast.get("input_evidence")))
    return rows


def _cashflow_rows(cases):
    rows = []
    for name, route, case in cases:
        for flow in (case.get("cashflow_model") or {}).get("cash_flows") or []:
            amount = flow.get("amount") or {}
            rows.append((route, name, flow.get("id"), flow.get("owner"), flow.get("category"),
                         flow.get("year"), flow.get("direction"), amount.get("value"),
                         amount.get("status"), flow.get("currency"), amount.get("unit") or flow.get("currency"),
                         amount.get("source"), amount.get("source_date") or amount.get("date"), amount.get("method"),
                         amount.get("assumption"), amount.get("missing_reason"),
                         flow.get("conditional_on"), flow.get("internal_transfer"),
                         flow.get("transaction_id"), amount.get("input_trace")))
    return rows


def _approval_rows(result, cases):
    rows = []
    for indication, nct, contract in _contracts(result):
        gates = contract.get("review_gates") or {}
        label = f"предварительно · {indication} · {nct or 'без NCT'}"
        rows.extend([
            (None, label, "identity", gates.get("identity", "pending"), None, None, None,
             "Предварительное досье: подтверждение не выдано."),
            (None, label, "commercial", gates.get("commercial", "pending"), None, None, None,
             "Предварительное досье: подтверждение не выдано."),
        ])
    for name, route, case in cases:
        candidate = case.get("candidate") or {}
        identity = candidate.get("identity_review") or {}
        review = candidate.get("review") or {}
        rows.extend([
            (route, name, "identity", identity.get("status"), identity.get("reviewer"),
             identity.get("reviewed_at"), identity.get("approved_evidence_sha256"), identity.get("comment")),
            (route, name, "commercial", review.get("status"), review.get("reviewer"),
             review.get("reviewed_at"), review.get("approved_input_sha256"), review.get("comment")),
        ])
    return rows


def _evidence_rows(result):
    rows, sources, seen = [], [], set()
    def visit(value, path, depth=0):
        if depth > 24 or len(rows) + len(sources) >= MAX_ROWS:
            return
        if isinstance(value, dict):
            if "status" in value and any(k in value for k in (
                    "value", "unit", "source", "source_date", "assumption", "missing_reason")):
                rows.append((path, value.get("value"), value.get("unit"), value.get("status"),
                    value.get("source_date") or value.get("date") or value.get("observed_on"), value.get("source"), value.get("locator"),
                    value.get("method"), value.get("assumption"), value.get("missing_reason"),
                    value.get("sha256")))
            url = value.get("url") or value.get("source_url")
            if isinstance(url, str) and url.startswith("https://"):
                signature = (path, url, value.get("sha256"), value.get("observed_on"))
                if signature not in seen:
                    seen.add(signature)
                    sources.append((path, url, value.get("status"), value.get("source_date"),
                        value.get("observed_on"), value.get("retrieved_at"), value.get("as_of"),
                        value.get("sha256"), value.get("locator"), value.get("title")))
            for key, child in value.items():
                visit(child, path + "." + str(key), depth + 1)
        elif isinstance(value, list):
            for i, child in enumerate(value):
                visit(child, f"{path}[{i}]", depth + 1)
    visit(result, "result")
    return rows, sources


def render(result):
    if not isinstance(result, dict):
        raise ValueError("A completed commercial result is required")
    cases = _cases(result)
    book = Workbook()
    book.remove(book.active)
    book.properties.title = "PharmaRadar · коммерческое досье"
    book.properties.subject = "Evidence-labelled preliminary and reviewed commercial analysis"
    book.properties.creator = "PharmaRadar"
    _sheet(book, "Итог", ["Показатель", "Значение"], _summary_rows(result, cases))
    _sheet(book, "Воронка", ["Путь показателя", "Значение", "Единица", "Статус",
        "Дата источника", "Источник", "Локатор", "Метод", "Допущение", "Причина пропуска"], _funnel_rows(result))
    _sheet(book, "Сценарии", ["Сценарий / маршрут", "Статус досье", "Владелец", "Статус расчёта",
        "Маршрут", "Ожидаемый NPV", "Валюта NPV", "PV поступлений", "PV расходов", "IRR (доля)",
        "Окупаемость, год", "Пиковое финансирование", "P90 финансирование",
        "Вероятность NPV > 0", "Пропущенные входы"], _scenario_rows(cases))
    _sheet(book, "Годовой прогноз", ["Сценарий / маршрут", "Год", "Начала терапии", "Пациенто-месяцы",
        "Активные пациенты на конец года", "Курсы", "SKU / упаковка", "Упаковок / единиц",
        "Выручка", "Переменные затраты Изварино", "Плата производителю",
        "Затраты производителя", "Вклад Изварино", "Вклад производителя", "Валюта",
        "Экономические предпосылки", "План отпуска / возрастные когорты"], _annual_rows(cases))
    _sheet(book, "Денежные потоки", ["Маршрут", "Сценарий", "ID", "Владелец", "Категория", "Год",
        "Направление", "Сумма", "Статус", "Валюта", "Единица", "Источник", "Дата источника",
        "Метод", "Допущение", "Причина пропуска", "Условие", "Внутренний перевод",
        "ID парного перевода", "Трассировка входов"], _cashflow_rows(cases))
    _sheet(book, "Подтверждения", ["Маршрут", "Сценарий", "Проверка", "Статус", "Проверяющий",
        "Дата", "SHA-256", "Комментарий"], _approval_rows(result, cases))
    evidence, sources = _evidence_rows(result)
    _sheet(book, "Доказательства", ["Путь", "Значение", "Единица", "Статус", "Дата источника",
        "Источник", "Локатор", "Метод", "Допущение", "Причина пропуска", "SHA-256"], evidence)
    _sheet(book, "Источники", ["Путь", "URL", "Статус", "Дата источника", "Наблюдалось",
        "Получено", "Дата снимка", "SHA-256", "Локатор", "Название"], sources)
    output = BytesIO()
    book.save(output)
    return output.getvalue()

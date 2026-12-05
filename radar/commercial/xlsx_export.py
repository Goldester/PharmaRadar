"""Traceable XLSX export for preliminary and approved commercial dossiers."""
from io import BytesIO
import json
import math
import re

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

SCENARIO_SCHEMA = "pharmaradar.commercial.scenarios.v1"
ROUTE_SCHEMA = "pharmaradar.commercial.route_comparison.v1"
MAX_ROWS = 20000
ROUTE_NAMES = {
    "development": "Разработка",
    "licensing": "Лицензирование",
    "localization": "Локализация",
    "rights_acquisition": "Покупка прав",
    "no_project": "Отказ / no-project",
}
SCENARIO_NAMES = ("pessimistic", "base", "optimistic")
SCENARIO_LABELS = {
    "pessimistic": "Пессимистичный",
    "base": "Базовый",
    "optimistic": "Оптимистичный",
}
OWNERS = ("izvarino", "manufacturing_partner")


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


def _dossier_rows(result):
    """Normalize registry- and label-indication dossier containers."""
    for key in ("indication_dossiers", "label_indication_dossiers"):
        container = result.get(key) or []
        if isinstance(container, dict):
            rows = container.get("dossiers") or []
        else:
            rows = container
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    yield row


def _contracts(result):
    out = []
    for row in _dossier_rows(result):
        contract = row.get("commercial_contract") or {}
        out.append((row.get("indication"), row.get("anchor_nct"),
                    contract if isinstance(contract, dict) else {}))
    return out


def _revenue_contracts(result):
    for dossier in _dossier_rows(result):
        preliminary = dossier.get("preliminary_potential") or {}
        commercial = dossier.get("commercial_contract") or {}
        if not isinstance(preliminary, dict):
            preliminary = {}
        if not isinstance(commercial, dict):
            commercial = {}
        preliminary_funnel = preliminary.get("funnel") or preliminary.get("indication_funnel") or {}
        commercial_funnel = commercial.get("funnel") or {}
        candidates = (
            dossier.get("revenue_contract"),
            preliminary.get("revenue_contract"),
            preliminary_funnel.get("revenue_contract") if isinstance(preliminary_funnel, dict) else None,
            commercial.get("revenue_contract"),
            commercial_funnel.get("revenue_contract") if isinstance(commercial_funnel, dict) else None,
        )
        revenue_contract = next((value for value in candidates if isinstance(value, dict) and value), None)
        if revenue_contract is not None:
            scope = revenue_contract.get("scope") or {}
            if not isinstance(scope, dict):
                scope = {}
            yield (dossier.get("indication") or scope.get("indication"),
                   dossier.get("anchor_nct") or scope.get("anchor_nct"),
                   revenue_contract)


def _scenario_revenue_rows(result):
    rows = []
    new_contracts = list(_revenue_contracts(result))
    new_contract_keys = {
        (indication, nct) for indication, nct, contract in new_contracts
        if contract.get("revenue_scenarios")
    }
    for indication, nct, revenue_contract in new_contracts:
        scope = revenue_contract.get("scope") or {}
        if not isinstance(scope, dict):
            scope = {}
        group_label = " · ".join(str(part) for part in (
            scope.get("population_id") or scope.get("indication") or "RU cohort",
            scope.get("period"),
        ) if part not in (None, ""))
        for scenario in revenue_contract.get("revenue_scenarios") or []:
            if not isinstance(scenario, dict):
                continue
            revenue = scenario.get("manufacturer_revenue") or {}
            if not isinstance(revenue, dict):
                revenue = {}
            rows.append((
                indication, nct, group_label, scenario.get("scenario_id"),
                revenue.get("value"), revenue.get("unit"), revenue.get("status"),
                revenue.get("method") or revenue.get("assumption"),
                revenue.get("source"), revenue.get("reason"),
            ))
    for indication, nct, contract in _contracts(result):
        if (indication, nct) in new_contract_keys:
            continue
        for index, group in enumerate(contract.get("reference_scenario_groups") or []):
            if not isinstance(group, dict):
                continue
            group_label = group.get("inn") or group.get("regimen_id") or group.get("basis") or f"group-{index + 1}"
            for scenario in group.get("scenarios") or []:
                if not isinstance(scenario, dict):
                    continue
                stage = next((item for item in scenario.get("stages") or []
                              if isinstance(item, dict) and item.get("id") == "manufacturer_revenue"), {})
                rows.append((
                    indication, nct, group_label, scenario.get("scenario_id"),
                    stage.get("value"), stage.get("unit"), stage.get("status"),
                    stage.get("method") or stage.get("assumption"),
                    stage.get("source"), stage.get("reason") or scenario.get("reason"),
                ))
    return rows


def _route_matrix_rows(result):
    if result.get("schema") != ROUTE_SCHEMA:
        return []
    routes = result.get("routes") or {}
    if not isinstance(routes, dict):
        routes = {}
    rows = []
    for route in ("development", "licensing", "localization", "rights_acquisition"):
        item = routes.get(route) or {}
        if not isinstance(item, dict):
            item = {}
        scenarios = item.get("scenarios") or {}
        if not isinstance(scenarios, dict):
            scenarios = {}
        values = []
        for scenario in SCENARIO_NAMES:
            scenario_result = scenarios.get(scenario) or {}
            if not isinstance(scenario_result, dict):
                scenario_result = {}
            perspectives = scenario_result.get("perspectives") or {}
            if not isinstance(perspectives, dict):
                perspectives = {}
            for owner in OWNERS:
                metric = perspectives.get(owner) or {}
                if not isinstance(metric, dict):
                    metric = {}
                values.append(metric.get("expected_npv") if metric.get("status") == "complete" else None)
        rows.append((ROUTE_NAMES[route], item.get("status"), *values))
    refusal = result.get("refusal") or {}
    if not isinstance(refusal, dict):
        refusal = {}
    baseline = refusal.get("expected_npv") if refusal.get("status") == "scenario_assumption" else None
    rows.append(("Отказ от проекта · no-project baseline", refusal.get("status"),
                 *[baseline if owner == "izvarino" else None
                   for _scenario in SCENARIO_NAMES for owner in OWNERS]))
    return rows


def _summary_rows(result, cases):
    rows = [
        ("Статус результата", result.get("status")),
        ("Путь доказательств", result.get("evidence_path")),
        ("Молекула", result.get("molecule") or result.get("query")),
        ("Схема", result.get("schema") or result.get("schema_version")),
        ("Предупреждение", "Предварительные и сценарные данные не являются подтверждёнными фактами."),
    ]
    new_revenue_contracts = list(_revenue_contracts(result))
    new_revenue_keys = {(indication, nct) for indication, nct, contract in new_revenue_contracts
                         if contract.get("revenue_scenarios")}
    for indication, nct, contract in _contracts(result):
        funnel = contract.get("funnel") or {}
        if not isinstance(funnel, dict):
            funnel = {}
        scoped = funnel.get("scoped_market") or {}
        if not isinstance(scoped, dict):
            scoped = {}
        scoped_inputs = scoped.get("inputs") or {}
        if not isinstance(scoped_inputs, dict):
            scoped_inputs = {}
        actual = funnel.get("actual") or {}
        if not isinstance(actual, dict):
            actual = {}
        actual_inputs = actual.get("inputs") or {}
        if not isinstance(actual_inputs, dict):
            actual_inputs = {}
        eligible = scoped_inputs.get("eligible") or actual_inputs.get("eligible_patients") or {}
        if not isinstance(eligible, dict):
            eligible = {}
        if (indication, nct) not in new_revenue_keys:
            rows.extend([
                (f"Когорта · определение · {indication}", {
                    "scope": scoped.get("scope") or contract.get("scope"),
                    "eligible_evidence": eligible,
                    "historical_estimates": contract.get("historical_cohort_estimates"),
                }),
                (f"Когорта · численность eligible · {indication}", eligible.get("value")),
            ])
        conclusion = contract.get("commercial_conclusion") or {}
        if not isinstance(conclusion, dict):
            conclusion = {}
        rows.extend([
            (f"Показание · {indication} · NCT", nct),
            (f"Коммерческий вывод · {indication}", conclusion.get("action")),
            (f"Статус вывода · {indication}", conclusion.get("status")),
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
    for indication, nct, revenue_contract in new_revenue_contracts:
        scope = revenue_contract.get("scope") or {}
        if not isinstance(scope, dict):
            scope = {}
        actual = revenue_contract.get("actual_estimate") or {}
        if not isinstance(actual, dict):
            actual = {}
        eligible = actual.get("eligible_patients") or {}
        if not isinstance(eligible, dict):
            eligible = {}
        annual = actual.get("annual_manufacturer_revenue") or {}
        if not isinstance(annual, dict):
            annual = {}
        benchmarks = revenue_contract.get("benchmarks") or {}
        if not isinstance(benchmarks, dict):
            benchmarks = {}
        scenario_assumptions = revenue_contract.get("scenario_assumptions") or {}
        if not isinstance(scenario_assumptions, dict):
            scenario_assumptions = {}
        protocol = revenue_contract.get("protocol_applicability") or {}
        if not isinstance(protocol, dict):
            protocol = {}
        rows.extend([
            (f"Когорта · scope revenue_contract · {indication}", scope),
            (f"Когорта · численность eligible · {indication}", eligible.get("value")),
            (f"Оценка выручки досье · {scope.get('period') or 'период не указан'} · не NPV · {indication}", annual.get("value")),
            (f"Подтверждённые входы и оценка revenue_contract · {indication}", actual),
            (f"Benchmark · зарегистрированный ceiling · {indication}",
             benchmarks.get("registered_ceiling")),
            (f"Revenue contract используется в NPV? · {indication}", revenue_contract.get("usable_in_financial_model")),
            (f"Применимость критериев протокола · {indication}", protocol),
            (f"Допущения сценариев revenue_contract · {indication}", scenario_assumptions),
            (f"Ограничение revenue_contract · {indication}", revenue_contract.get("limitation")),
            (f"Первый недостающий элемент выручки · {indication}", revenue_contract.get("first_missing_link")),
        ])
        protocol_candidate = benchmarks.get("protocol_unverified_cohort")
        if isinstance(protocol_candidate, dict) and protocol_candidate.get("value") is not None:
            rows.append((f"Непроверенный кандидат когорты · benchmark · не eligible · {indication}", protocol_candidate))
    for indication, nct, revenue_contract in new_revenue_contracts:
        for revenue in _scenario_revenue_rows({
            "indication_dossiers": [{
                "indication": indication, "anchor_nct": nct,
                "preliminary_potential": {"revenue_contract": revenue_contract},
            }]
        }):
            rows.append((
                f"Сценарная выручка досье · {indication} · {revenue[2]} · {revenue[3]} · не NPV",
                revenue[4],
            ))
    for indication, nct, contract in _contracts(result):
        if (indication, nct) in new_revenue_keys:
            continue
        for revenue in _scenario_revenue_rows({
            "indication_dossiers": [{"indication": indication, "anchor_nct": nct,
                                     "commercial_contract": contract}]
        }):
            rows.append((
                f"Сценарная выручка досье · {indication} · {revenue[2]} · {revenue[3]} · не NPV",
                revenue[4],
            ))
    if result.get("demo_profile") is True:
        rows.append(("Демо-предупреждение", result.get("demo_disclaimer")))
    if result.get("schema") == ROUTE_SCHEMA:
        rows.extend([
            ("Решение по маршрутам", (result.get("decision") or {}).get("action")),
            ("Маршрут для первого изучения", (result.get("decision") or {}).get("first_route_to_study")),
            ("Почему этот маршрут изучать первым", (result.get("decision") or {}).get("first_route_reason")),
            ("Приоритет по сценариям", (result.get("decision") or {}).get("scenario_priority")),
            ("Параметры, меняющиеся между сценариями", (result.get("decision") or {}).get("sensitivity_drivers")),
            ("Пороги цены и когорты", (result.get("decision") or {}).get("break_even")),
            ("Блокеры маршрутов", (result.get("decision") or {}).get("route_blockers")),
            ("Следующее действие по маршрутам", (result.get("decision") or {}).get("next_action")),
            ("Пересмотреть при", (result.get("decision") or {}).get("reconsider_if")),
            ("Отказ / no-project", result.get("refusal")),
            ("Ограничение сравнения", result.get("limitations")),
        ])
    return rows



def _decision_rows(result):
    decision = result.get("decision") or {}
    break_even = decision.get("break_even") or {}
    first_route = decision.get("first_route_to_study")
    currency = (result.get("basis") or {}).get("currency")
    sensitivity = decision.get("sensitivity_drivers") or {}
    rows = []
    for route in ("development", "licensing", "localization", "rights_acquisition", "no_project"):
        item = break_even.get(route) or {"status": "not_modelled"}
        populations = item.get("break_even_population_inputs") or [{}]
        for population in populations:
            if not isinstance(population, dict):
                population = {}
            rows.append((
                ROUTE_NAMES[route], item.get("status"), route == first_route,
                item.get("expected_npv"), currency,
                item.get("current_net_price_per_unit"), item.get("break_even_net_price_per_unit"),
                item.get("price_unit"), population.get("field"), population.get("current_value"),
                population.get("break_even_value"), population.get("unit"),
                item.get("cohort_scale_factor"), item.get("blockers"), item.get("next_action"),
                decision.get("scenario_priority"), sensitivity.get(route),
            ))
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
    for indication, nct, revenue_contract in _revenue_contracts(result):
        for section in ("actual_estimate", "benchmarks"):
            values = revenue_contract.get(section) or {}
            if not isinstance(values, dict):
                continue
            for field, fact in values.items():
                if not isinstance(fact, dict):
                    continue
                source = fact.get("source")
                locator = None
                if isinstance(source, dict):
                    locator = source.get("locator") or source.get("reference")
                elif isinstance(source, list):
                    locator = "; ".join(str(item.get("locator") or item.get("reference") or "")
                                        for item in source if isinstance(item, dict))
                rows.append((
                    f"{indication} · revenue_contract.{section}.{field}",
                    fact.get("value"), fact.get("unit"), fact.get("status"), fact.get("date"),
                    source, locator, fact.get("method"), fact.get("assumption"), fact.get("reason"),
                ))
        scenario_assumptions = revenue_contract.get("scenario_assumptions") or {}
        if isinstance(scenario_assumptions, dict):
            for field, value in scenario_assumptions.items():
                rows.append((
                    f"{indication} · revenue_contract.scenario_assumptions.{field}",
                    value, None, "scenario_assumption", None, None, None,
                    "Explicit scenario sensitivity basis", value, None,
                ))
        protocol = revenue_contract.get("protocol_applicability") or {}
        if isinstance(protocol, dict) and protocol:
            source = protocol.get("source")
            locator = source.get("locator") or source.get("reference") if isinstance(source, dict) else None
            rows.append((
                f"{indication} · revenue_contract.protocol_applicability",
                protocol.get("status"), None, protocol.get("status"), protocol.get("date"),
                source, locator, protocol.get("method"), protocol.get("assumption"),
                protocol.get("reason"),
            ))
        missing = revenue_contract.get("first_missing_link")
        if isinstance(missing, dict):
            rows.append((
                f"{indication} · revenue_contract.first_missing_link",
                missing.get("field"), missing.get("unit") or missing.get("stage"), "missing",
                missing.get("date"), missing.get("source"), None, missing.get("method"),
                None, missing.get("reason"), missing.get("required_evidence"), missing.get("next_action"),
            ))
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
    return [(*row, None, None) if len(row) == 10 else row for row in rows]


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
                         metrics.get("probability_positive_npv"), perspective.get("missing_inputs"),
                         metrics.get("probabilistic_model_specified"), metrics.get("npv_basis")))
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
                    value.get("source_date") or value.get("date") or value.get("observed_on"),
                    value.get("country"), value.get("date_precision"), value.get("source"), value.get("locator"),
                    value.get("method"), value.get("assumption"), value.get("missing_reason") or value.get("reason"),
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
    summary = _sheet(book, "Итог", ["Показатель", "Значение"], _summary_rows(result, cases))
    revenue_rows = _scenario_revenue_rows(result)
    if revenue_rows:
        start = summary.max_row + 2
        summary.cell(start, 1, "Сценарная выручка из досье · не NPV")
        headers = ["Показание", "NCT", "Группа / режим", "Сценарий", "Выручка", "Единица",
                   "Статус", "Метод / допущение", "Источник", "Причина пропуска", "Метка графика"]
        for column, header in enumerate(headers, 1):
            cell = summary.cell(start + 1, column, header)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="24445C")
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for row_index, row in enumerate(revenue_rows, start + 2):
            chart_label = " · ".join(str(part) for part in (row[0], row[2], row[3]) if part not in (None, ""))
            for column, value in enumerate((*row, chart_label), 1):
                summary.cell(row_index, column, _cell(value))
        numeric_end = start + 1 + len(revenue_rows)
        numeric_rows = [
            row for row in revenue_rows
            if isinstance(row[4], (int, float)) and not isinstance(row[4], bool)
        ]
        if numeric_rows:
            chart = BarChart()
            chart.type = "col"
            chart.style = 10
            chart.title = "Сценарная выручка досье · не NPV"
            chart.y_axis.title = "Выручка"
            chart.x_axis.title = "Сценарий"
            chart.height = 7
            chart.width = 15
            chart.add_data(Reference(summary, min_col=5, min_row=start + 1, max_row=numeric_end),
                           titles_from_data=True)
            chart.set_categories(Reference(summary, min_col=11, min_row=start + 2, max_row=numeric_end))
            summary.add_chart(chart, "L2")
        summary.auto_filter.ref = summary.dimensions
    if result.get("schema") == ROUTE_SCHEMA:
        route_headers = ["Маршрут", "Статус"]
        for scenario in SCENARIO_NAMES:
            route_headers.extend([
                f"{SCENARIO_LABELS[scenario]} · NPV Изварино",
                f"{SCENARIO_LABELS[scenario]} · NPV производителя",
            ])
        _sheet(book, "Матрица маршрутов", route_headers, _route_matrix_rows(result))
        _sheet(book, "Приоритет и пороги", [
            "Маршрут", "Статус порога", "Первым изучать", "NPV Изварино", "Валюта",
            "Текущая цена нетто", "Цена безубыточности", "Единица цены",
            "Поле когорты", "Текущая когорта", "Когорта безубыточности", "Единица когорты",
            "Множитель когорты", "Блокеры", "Следующее действие",
            "Приоритет по сценариям", "Параметры чувствительности",
        ], _decision_rows(result))
    _sheet(book, "Воронка", ["Путь показателя", "Значение", "Единица", "Статус",
        "Дата источника", "Источник", "Локатор", "Метод", "Допущение", "Причина пропуска",
        "Требуемое доказательство", "Следующее действие"], _funnel_rows(result))
    _sheet(book, "Сценарии", ["Сценарий / маршрут", "Статус досье", "Владелец", "Статус расчёта",
        "Маршрут", "Ожидаемый NPV", "Валюта NPV", "PV поступлений", "PV расходов", "IRR (доля)",
        "Окупаемость, год", "Пиковое финансирование", "P90 финансирование",
        "Вероятность NPV > 0", "Пропущенные входы",
        "Вероятностная модель задана", "Основа NPV"], _scenario_rows(cases))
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
        "Страна", "Точность даты", "Источник", "Локатор", "Метод", "Допущение", "Причина пропуска", "SHA-256"], evidence)
    _sheet(book, "Источники", ["Путь", "URL", "Статус", "Дата источника", "Наблюдалось",
        "Получено", "Дата снимка", "SHA-256", "Локатор", "Название"], sources)
    output = BytesIO()
    book.save(output)
    return output.getvalue()

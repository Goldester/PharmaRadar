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
ALT_ROW_FILL = PatternFill("solid", fgColor="F2F8FC")
ROUTE_NAMES = {
    "development": "Разработка",
    "licensing": "Лицензирование",
    "localization": "Локализация",
    "rights_acquisition": "Покупка прав",
    "no_project": "Отказ от проекта",
}
SCENARIO_NAMES = ("pessimistic", "base", "optimistic")
SCENARIO_LABELS = {
    "pessimistic": "Пессимистичный",
    "base": "Базовый",
    "optimistic": "Оптимистичный",
}
OWNERS = ("izvarino", "manufacturing_partner")


STATUS_LABELS = {
    "preliminary_not_approved": "Предварительное досье · не подтверждено",
    "reviewed_comparison_not_decision": "Сравнение маршрутов · требуется экспертное решение",
    "reviewed_scenarios": "Сценарии рассчитаны", "partial_scenarios": "Частичные сценарии",
    "complete": "Полные данные", "incomplete": "Неполные данные", "partial": "Частичные данные",
    "draft": "Черновик", "scenario_only": "Сценарное значение · не подтверждено",
    "scenario_assumption": "Сценарное допущение", "scenario": "Сценарное допущение",
    "estimate": "Оценка", "verified": "Подтверждено источником", "reviewed": "Проверено", "observed": "Наблюдаемое значение",
    "benchmark": "Ориентир · не подтверждённый факт", "missing": "Нет данных",
    "not_modelled": "Не моделируется", "not_calculated": "Не рассчитано", "calculated": "Рассчитано",
    "conditional_calculated": "Условно рассчитано · стресс-допущения",
    "blocked": "Заблокировано", "modelled": "Смоделировано", "available": "Доступно для сравнения",
    "needs_evidence": "Нужны доказательства", "reviewed_positive": "Проверено · блокеров не выявлено",
    "pending": "Ожидает подтверждения", "approved": "Подтверждено", "lower_bound": "Нижняя оценка",
    "source_unavailable": "Источник недоступен",
    "not_found_in_checked_search": "Не найдено в проверенном поиске", "unresolved": "Не разрешено",
    "unknown": "Неизвестно / не подтверждено", "not_requested": "Не запрашивалось",
    "no_matches": "Совпадений не найдено", "found": "Найдено",
    "found_metadata_only": "Найдены только метаданные",
    "indexed_verified": "Рекомендация проверена",
    "source_checked_needs_clinical_review": "Сверено с источником · нужна клиническая проверка",
    "manual_source_checked_directive": "Положение сверено с источником",
    "needs_manual_review": "Требует ручной проверки",
    "missing_eligible_denominator": "Нет подтверждённого знаменателя целевой когорты",
    "not_verified_in_source_bundle": "Не подтверждено в наборе источников",
    "not_applicable": "Не применимо", "not_comparable": "Нет сопоставимых маршрутов",
    "scenario_sensitive": "Результат зависит от сценария",
    "stable_within_supplied_cases": "Приоритет устойчив в проверенных сценариях",
}
OWNER_LABELS = {"izvarino": "Изварино", "manufacturing_partner": "Производитель / партнёр"}
DIRECTION_LABELS = {"inflow": "Поступление", "outflow": "Выплата"}
CATEGORY_LABELS = {
    "sales_revenue": "Выручка от продаж", "manufacturing_revenue": "Выручка от производства",
    "technology_transfer_revenue": "Выручка от технологического трансфера",
    "clinical_development": "Клиническая разработка", "regulatory": "Регуляторные расходы",
    "cmc": "CMC и трансфер", "technology_transfer_fee": "Плата за технологический трансфер",
    "manufacturing_service": "Услуги контрактного производства", "product_cogs": "Себестоимость продукта",
    "commercialization": "Коммерциализация", "license_upfront": "Авансовый платёж по лицензии",
    "license_milestone": "Этапный платёж по лицензии", "rights_acquisition": "Покупка прав",
    "acquisition_milestone": "Этапный платёж за права", "royalty": "Роялти", "tax": "Налог",
    "technology_transfer": "Технологический трансфер", "capex": "Капитальные затраты (CAPEX)",
    "materials": "Материалы", "labor": "Труд", "utilities": "Коммунальные расходы",
    "quality_release": "Контроль и выпуск качества", "production_cogs": "Себестоимость производства",
}
UNIT_LABELS = {
    "RUB": "руб.", "USD": "долл. США", "EUR": "евро", "RUB/year": "руб./год",
    "RUB/pack": "руб./упаковку", "RUB_per_pack": "руб./упаковку",
    "RUB/scenario_pack_equivalent": "руб./эквивалент сценарной упаковки",
    "RUB_per_pack_manufacturer_net": "руб./упаковку (нетто производителя)",
    "RUB_per_52_week_equivalent_year": "руб./52-недельный эквивалент года",
    "RUB_per_patient_month": "руб./пациенто-месяц", "patients_RU": "пациентов (Россия)",
    "patients": "пациентов", "persons": "человек", "persons/year": "человек в год",
    "patients/year": "пациентов в год", "months": "месяцев", "fraction": "доля",
    "packs": "упаковок", "pack": "упаковка", "rights_status": "статус прав",
}
FIELD_LABELS = {
    "identity": "Идентичность", "commercial": "Коммерческие предпосылки",
    "result": "Результат", "indication_dossiers": "Досье по показаниям",
    "label_indication_dossiers": "Досье по инструкции", "preliminary_potential": "Предварительная оценка",
    "commercial_contract": "Коммерческие предпосылки", "funnel": "Воронка", "inputs": "Входные данные",
    "candidate": "Кандидат", "patient_forecast": "Прогноз пациентов", "annual_schedule": "Годовой прогноз",
    "field": "Поле", "stage": "Этап", "population": "Популяция", "evidence_candidates": "Кандидаты доказательств",
    "discovery": "Поиск доказательств", "cashflow": "Денежный поток", "cases": "Сценарии",
    "commercial_launch": "Коммерческий запуск", "license_in": "Входящая лицензия",
    "own_development": "Собственная разработка", "contract_manufacturing": "Контрактное производство",
    "pre_tax": "До налогообложения",
    "status": "Статус", "value": "Значение", "unit": "Единица измерения",
    "source": "Источник", "source_snapshot": "Снимок источника", "source_date": "Дата источника",
    "observed_on": "Дата наблюдения", "retrieved_at": "Дата получения",
    "locator": "Локатор источника", "reference": "Ссылка на источник", "sha256": "SHA-256",
    "method": "Метод", "assumption": "Допущение", "reason": "Причина",
    "missing_reason": "Причина отсутствия данных", "required_evidence": "Требуемое доказательство",
    "next_action": "Следующее действие", "reconsider_if": "Условия пересмотра",
    "reviewer": "Проверяющий", "reviewed_at": "Дата проверки", "review_gates": "Подтверждения",
    "scope": "Область оценки", "revenue_contract": "Оценка выручки", "territory": "Территория", "period": "Период",
    "population_id": "Идентификатор популяции", "population_definition": "Определение популяции",
    "eligible_patients": "Целевая когорта", "existing_eligible": "Исходная целевая когорта",
    "new_eligible_annual": "Новая когорта за год", "access_fraction": "Доля доступа к терапии",
    "share_fraction": "Доля охвата лечением", "eligible_population_basis": "Основа численности когорты",
    "access_basis": "Основа доли доступа", "share_basis": "Основа доли охвата", "price_basis": "Основа цены",
    "manufacturer_net_rub_per_pack": "Чистая цена производителя за упаковку",
    "annual_manufacturer_revenue": "Годовая выручка производителя",
    "registered_ceiling": "Зарегистрированный предельный уровень цены",
    "protocol_applicability": "Применимость критериев протокола",
    "trial_eligibility": "Соответствие критериям исследования",
    "first_missing_link": "Первое недостающее звено", "missing_criteria": "Неподтверждённые критерии",
    "scenario_assumptions": "Допущения сценариев", "scenario_order": "Порядок сценариев",
    "break_even": "Порог безубыточности", "break_even_net_price_per_unit": "Цена нетто для безубыточности",
    "break_even_population_inputs": "Когорта для безубыточности",
    "current_net_price_per_unit": "Текущая цена нетто", "expected_npv": "Ожидаемый NPV",
    "expected_inflows_pv": "Дисконтированные поступления", "expected_outflows_pv": "Дисконтированные выплаты",
    "irr": "Внутренняя норма доходности (IRR)", "discounted_payback_year": "Дисконтированный срок окупаемости, лет",
    "peak_funding_expected": "Ожидаемая пиковая потребность в финансировании",
    "peak_funding_p90": "Пиковое финансирование P90", "probability_positive_npv": "Вероятность положительного NPV",
    "npv_p10": "NPV P10", "npv_p50": "NPV P50", "npv_p90": "NPV P90",
    "scenario_priority": "Приоритет по сценариям", "sensitivity_drivers": "Факторы чувствительности",
    "route_blockers": "Блокеры маршрутов", "first_route_to_study": "Маршрут для первого изучения",
    "first_route_reason": "Причина приоритета", "cashflow_model": "Модель денежных потоков",
    "cash_flows": "Денежные потоки", "cashflow_coverage": "Полнота денежных потоков",
    "amount": "Сумма", "currency": "Валюта", "owner": "Владелец экономики",
    "category": "Категория потока", "direction": "Направление", "year": "Год",
    "calendar_year": "Календарный год", "year": "год", "eligible": "Целевая когорта", "rights": "Права",
    "protocol_unverified_cohort": "Непроверенный кандидат когорты", "conditional_on": "Условие",
    "internal_transfer": "Внутренний перевод", "transaction_id": "ID парного перевода",
    "input_trace": "Трассировка входов", "treatment_starts": "Начала терапии",
    "patient_months": "Пациенто-месяцы", "active_patients_year_end": "Активные пациенты на конец года",
    "treatment_courses": "Курсы лечения", "treatment_units": "Единицы терапии",
    "forecast_packs": "Прогноз упаковок", "revenue": "Выручка", "variable_cogs": "Переменные затраты",
    "manufacturing_fee": "Плата производителю", "partner_variable_cogs": "Переменные затраты производителя",
    "contribution": "Вклад Изварино", "partner_contribution": "Вклад производителя",
    "presentation_id": "Товарная позиция", "economic_evidence": "Экономические предпосылки",
    "dispensing_trace": "План отпуска", "date_precision": "Точность даты",
    "match_status": "Статус сопоставления", "geography": "География", "denominator": "Знаменатель",
    "cohort_evidence": "Доказательство когорты", "geography_evidence": "Доказательство географии",
    "period_evidence": "Доказательство периода", "npv_basis": "Основа расчёта NPV",
    "probabilistic_model_specified": "Вероятностная модель задана",
    "deterministic_cash_flows": "Детерминированные денежные потоки",
    "probability_weighted_event_paths": "Вероятностно-взвешенные сценарии событий",
    "incomplete_probability_model": "Неполная вероятностная модель",
    "eligible_cohort": "Подтверждение целевой когорты", "clinical_evidence": "Клинические доказательства",
    "resolve_eligible": "Подтвердить целевую когорту",
    "resolve_trial_eligibility": "Подтвердить применимость критериев исследования",
    "resolve_manufacturer_price": "Подтвердить чистую цену производителя",
    "resolve_market_access": "Подтвердить доступ к терапии",
    "resolve_market_share": "Подтвердить долю охвата",
    "market_access": "Доступ к терапии", "market_share": "Охват рынка",
    "regimen_exposure": "Схема и длительность терапии", "manufacturer_price": "Чистая цена производителя",
    "severity": "Тяжесть заболевания", "treatment_line": "Линия терапии",
    "route_evidence": "Доказательства по маршруту", "manufacturing_rights": "Права на производство",
    "site_qualification": "Квалификация производственной площадки",
    "transfer_requirements": "Требования к трансферу технологии", "contract_terms": "Условия контракта",
    "territorial_rights": "Территориальные права", "acquisition_terms": "Условия приобретения прав",
    "freedom_to_operate": "Свобода действий / патентные ограничения",
    "clinical_benefit": "Клиническая польза", "development_budget": "Бюджет разработки",
    "development_capability": "Возможности разработки", "license_terms": "Условия лицензии",
    "discount_rate": "Ставка дисконтирования", "net_price_per_unit": "Чистая цена за единицу терапии",
    "actual": "Фактические данные", "actual_estimate": "Фактическая оценка",
    "benchmarks": "Справочные ориентиры", "route": "Маршрут", "action": "Решение", "outcome": "Исход",
}
ACTION_LABELS = {
    "defer_investment_decision": "Отложить инвестиционное решение до подтверждения данных",
    "repair_clinical_evidence": "Устранить пробелы клинических доказательств",
    "prepare_review": "Подготовить экспертную проверку",
    "review_alternatives": "Изучить альтернативные коммерческие маршруты",
}
EVIDENCE_PATH_LABELS = {
    "registry_indication_dossier": "Досье по реестру исследований",
    "label_indication_dossier": "Досье по инструкции",
    "label_context_only": "Контекст по инструкции · показание не подтверждено",
    "no_confirmed_indication_in_checked_sources": "В проверенных источниках нет подтверждённого показания",
}
SCHEMA_LABELS = {
    "pharmaradar.commercial.molecule_dossier.v1": "Досье молекулы",
    "pharmaradar.commercial.indication_funnel.v1": "Воронка по показанию",
    "pharmaradar.commercial.route_comparison.v1": "Финансовое сравнение коммерческих маршрутов",
    "pharmaradar.commercial.scenarios.v1": "Финансовые сценарии",
    "pharmaradar.commercial.interface.v1": "Коммерческое досье",
    "pharmaradar.commercial.revenue_contract.v1": "Оценка сценарной выручки",
}
NPV_BASIS_LABELS = {
    "deterministic_cash_flows": "Детерминированные денежные потоки",
    "probability_weighted_event_paths": "Вероятностно-взвешенные сценарии событий",
    "incomplete_probability_model": "Неполная вероятностная модель",
}
PROVENANCE_LABELS = {
    "direct": "Прямой источник",
    "analog": "Сопоставимый аналог",
    "benchmark": "Широкий отраслевой ориентир",
    "stress": "Стресс-допущение",
    "manual_scenario": "Ручное сценарное допущение",
}
CONFIDENCE_LABELS = {
    "very_low": "Очень низкая", "low": "Низкая",
    "medium": "Средняя", "high": "Высокая",
}
TOKEN_LABELS = {
    **STATUS_LABELS, **OWNER_LABELS, **DIRECTION_LABELS, **CATEGORY_LABELS,
    **UNIT_LABELS, **FIELD_LABELS, **ACTION_LABELS, **EVIDENCE_PATH_LABELS,
    **SCHEMA_LABELS, **NPV_BASIS_LABELS, **CONFIDENCE_LABELS,
    **ROUTE_NAMES, **SCENARIO_LABELS,
}


def _provenance_label(value):
    if not isinstance(value, str) or not value:
        return ""
    return PROVENANCE_LABELS.get(value, value.replace("_", " "))


def _label_token(value):
    if not isinstance(value, str):
        return str(value)
    if value in TOKEN_LABELS:
        return TOKEN_LABELS[value]
    if value.startswith("resolve_"):
        target = _label_token(value[len("resolve_"):])
        return "Подтвердить " + target[:1].lower() + target[1:]
    if value.startswith("pharmaradar."):
        return "Формат коммерческой выгрузки"
    if re.fullmatch(r"[a-z][a-z0-9_]*", value):
        return value.replace("_", " ")
    return value


def _display_text(value):
    value = value.replace(
        "manufacturing_partner cash-flow schedule",
        "график денежных потоков производителя / партнёра",
    ).replace("cash-flow schedule", "график денежных потоков")
    if value in TOKEN_LABELS or value.startswith("pharmaradar.") or re.fullmatch(r"[a-z][a-z0-9_]*", value):
        return _label_token(value)
    if (re.search(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", value) or
            re.search(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b", value)) and "://" not in value:
        return re.sub(
            r"(?<![A-Za-z0-9])([a-z][a-z0-9_]*)(?![A-Za-z0-9])",
            lambda match: _label_token(match.group(1)),
            value,
        )
    return value


def _source_text(source):
    if isinstance(source, list):
        values = [_source_text(item) for item in source[:4]]
        if len(source) > 4:
            values.append(f"и ещё {len(source) - 4}")
        return "; ".join(item for item in values if item)
    if isinstance(source, dict):
        parts = []
        title = source.get("title") or source.get("publication") or source.get("name")
        url = source.get("url") or source.get("source_url") or source.get("publication_url")
        locator = source.get("locator") or source.get("reference")
        if title:
            parts.append(str(title))
        if url and url != title:
            parts.append(str(url))
        if locator:
            parts.append("локатор: " + str(locator))
        if source.get("sha256"):
            parts.append("SHA-256: " + str(source["sha256"]))
        return " · ".join(parts) or "Источник описан на листе «Источники»"
    return _display_text(str(source)) if source is not None else ""


def _readable(value, depth=0):
    if value is None:
        return "Нет данных"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return _display_text(value)
    if isinstance(value, (list, tuple)):
        parts = [_readable(item, depth + 1) for item in value[:6] if item is not None]
        if len(value) > 6:
            parts.append(f"и ещё {len(value) - 6}")
        return "; ".join(parts) or "Нет данных"
    if isinstance(value, dict):
        if depth >= 4:
            return "Подробности — на профильном листе"
        if "value" in value and any(key in value for key in (
            "status", "unit", "source", "reason", "missing_reason", "assumption"
        )):
            parts = []
            raw = value.get("value")
            unit = _label_token(value.get("unit")) if value.get("unit") else None
            if raw is None:
                parts.append("Значение не указано")
            else:
                parts.append("Значение: " + str(raw) + ((" " + unit) if unit else ""))
            if value.get("status"):
                parts.append("Статус: " + _label_token(value["status"]))
            date_value = value.get("source_date") or value.get("date") or value.get("observed_on")
            if date_value:
                parts.append("Дата: " + str(date_value))
            if value.get("reason") or value.get("missing_reason"):
                parts.append("Причина: " + str(value.get("reason") or value.get("missing_reason")))
            if value.get("method"):
                parts.append("Метод: " + str(value["method"]))
            if value.get("assumption"):
                parts.append("Допущение: " + str(value["assumption"]))
            if value.get("source"):
                parts.append("Источник: " + _source_text(value["source"]))
            if value.get("locator"):
                parts.append("Локатор: " + str(value["locator"]))
            return " · ".join(parts)
        parts = []
        for key, child in value.items():
            if child is None or child == "" or child == [] or child == {}:
                continue
            label = _label_token(key)
            rendered = _source_text(child) if key in {"source", "source_snapshot"} else _readable(child, depth + 1)
            parts.append(label + ": " + rendered)
        return "; ".join(parts) or "Нет данных"
    return _display_text(str(value))


MONEY_FORMAT = '#,##0.00;[Red]-#,##0.00;"—"'
COUNT_FORMAT = '#,##0.##;[Red]-#,##0.##;"—"'
PERCENT_FORMAT = '0.0%;[Red]-0.0%;"—"'
YEAR_FORMAT = "0"
MULTIPLE_FORMAT = '0.00"×"'


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _cell(value):
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (dict, list, tuple)):
        value = _readable(value)
    elif isinstance(value, str):
        value = _display_text(value)
    else:
        value = str(value)
    value = re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F]", "", value)
    if value.lstrip(" \t\r\n")[:1] in {"=", "+", "-", "@"}:
        value = "'" + value
    return value if len(value) <= 32000 else value[:31980] + " [обрезано: лимит ячейки Excel]"


def _fit_columns(ws, min_col=1, max_col=None, min_row=1, max_row=None):
    """Fit a bounded worksheet slice, including tables appended after sheet creation."""
    max_col = ws.max_column if max_col is None else max_col
    max_row = ws.max_row if max_row is None else max_row
    sample_end = min(max_row, min_row + 119)
    for column in range(min_col, max_col + 1):
        width = min(48, max(12, max((
            len(str(ws.cell(row_index, column).value or ""))
            for row_index in range(min_row, sample_end + 1)
        ), default=12) + 2))
        ws.column_dimensions[get_column_letter(column)].width = width


def _stripe_rows(ws, start_row=2, end_row=None, min_col=1, max_col=None):
    """Apply a very light blue fill to every other data row, never to headers."""
    end_row = ws.max_row if end_row is None else end_row
    max_col = ws.max_column if max_col is None else max_col
    for row_index in range(start_row, end_row + 1, 2):
        for column in range(min_col, max_col + 1):
            ws.cell(row_index, column).fill = ALT_ROW_FILL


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
    _fit_columns(ws)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    _stripe_rows(ws)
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
    rows.append(("Отказ от проекта · базовый сценарий", refusal.get("status"),
                 *[baseline if owner == "izvarino" else None
                   for _scenario in SCENARIO_NAMES for owner in OWNERS]))
    return rows


def _summary_rows(result, cases):
    schema = result.get("schema")
    analysis_type = SCHEMA_LABELS.get(schema, "Коммерческое досье" if isinstance(result.get("candidate"), dict)
                                     else "Коммерческий аналитический отчёт")
    rows = [
        ("Статус результата", result.get("status")),
        ("Путь доказательств", result.get("evidence_path")),
        ("Молекула", result.get("molecule") or result.get("query")),
        ("Тип выгрузки", analysis_type),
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
                (f"Когорта · численность целевой группы · {indication} · {_label_token(eligible.get('unit')) if eligible.get('unit') else 'единица не указана'}", eligible.get("value")),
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
        route_label = ROUTE_NAMES.get(route, "Досье" if route is None else _label_token(route))
        scenario_label = SCENARIO_LABELS.get(name, _label_token(name))
        rows.extend([
            (f"Сценарий · {route_label} · {scenario_label}", case.get("status")),
            (f"Кандидат · {route_label} · {scenario_label}", candidate.get("label")),
            (f"Показание · {route_label} · {scenario_label}", candidate.get("indication")),
            (f"NCT · {route_label} · {scenario_label}", candidate.get("nct")),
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
            (f"Когорта · область оценки · {indication}", scope),
            (f"Когорта · численность целевой группы · {indication} · {_label_token(eligible.get('unit')) if eligible.get('unit') else 'единица не указана'}", eligible.get("value")),
            (f"Оценка выручки досье · {scope.get('period') or 'период не указан'} · {_label_token(annual.get('unit')) if annual.get('unit') else 'единица не указана'} · не NPV · {indication}", annual.get("value")),
            (f"Проверенные входы и оценка выручки · {indication}", actual),
            (f"Справочный ориентир · зарегистрированная предельная цена · {indication}",
             benchmarks.get("registered_ceiling")),
            (f"Сценарная выручка включена в NPV? · {indication}", "Да" if revenue_contract.get("usable_in_financial_model") is True else "Нет"),
            (f"Применимость критериев протокола · {indication}", protocol),
            (f"Допущения сценариев выручки · {indication}", scenario_assumptions),
            (f"Ограничение оценки выручки · {indication}", revenue_contract.get("limitation")),
            (f"Первый недостающий элемент выручки · {indication}", revenue_contract.get("first_missing_link")),
        ])
        protocol_candidate = benchmarks.get("protocol_unverified_cohort")
        if isinstance(protocol_candidate, dict) and protocol_candidate.get("value") is not None:
            rows.append((f"Непроверенный кандидат когорты · справочный ориентир · не целевая группа · {indication}", protocol_candidate))
    for indication, nct, revenue_contract in new_revenue_contracts:
        for revenue in _scenario_revenue_rows({
            "indication_dossiers": [{
                "indication": indication, "anchor_nct": nct,
                "preliminary_potential": {"revenue_contract": revenue_contract},
            }]
        }):
            scenario_label = SCENARIO_LABELS.get(revenue[3], _label_token(revenue[3]))
            rows.append((
                f"Сценарная выручка досье · {indication} · {revenue[2]} · {scenario_label} · не NPV",
                revenue[4],
            ))
    for indication, nct, contract in _contracts(result):
        if (indication, nct) in new_revenue_keys:
            continue
        for revenue in _scenario_revenue_rows({
            "indication_dossiers": [{"indication": indication, "anchor_nct": nct,
                                     "commercial_contract": contract}]
        }):
            scenario_label = SCENARIO_LABELS.get(revenue[3], _label_token(revenue[3]))
            rows.append((
                f"Сценарная выручка досье · {indication} · {revenue[2]} · {scenario_label} · не NPV",
                revenue[4],
            ))
    if result.get("demo_profile") is True:
        rows.append(("Демо-предупреждение", result.get("demo_disclaimer")))
    if result.get("schema") == ROUTE_SCHEMA:
        if result.get("conditional_policy"):
            rows.extend([("Условная модель · ограничение", result.get("conditional_notice")),
                         ("Условный экономический приоритет", (result.get("decision") or {}).get("conditional_scenario_priority"))])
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
            ("Отказ от проекта", result.get("refusal")),
            ("Ограничение сравнения", result.get("limitations")),
        ])
    return rows



def _decision_rows(result):
    decision = result.get("decision") or {}
    break_even = decision.get("break_even") or {}
    decision_route_blockers = decision.get("route_blockers") or {}
    first_route = decision.get("first_route_to_study")
    currency = (result.get("basis") or {}).get("currency")
    sensitivity = decision.get("sensitivity_drivers") or {}
    rows = []
    for route in ("development", "licensing", "localization", "rights_acquisition", "no_project"):
        item = break_even.get(route) or {"status": "not_modelled"}
        route_record = (result.get("routes") or {}).get(route) or {}
        route_scenarios = route_record.get("scenarios") or {}
        base_feasibility = ((route_scenarios.get("base") or {}).get("feasibility") or {})
        route_decision = decision_route_blockers.get(route) or {}
        raw_blockers = item.get("blockers") or []
        route_blockers = list(raw_blockers) if isinstance(raw_blockers, list) else [raw_blockers]
        evidence_blockers = (
            list(base_feasibility.get("missing_evidence") or [])
            + list(base_feasibility.get("blocking_evidence") or [])
        )
        if base_feasibility.get("status"):
            route_blockers.append(
                "Статус осуществимости маршрута: " + _label_token(str(base_feasibility["status"]))
            )
        if route_decision.get("status"):
            decision_status = "Статус полного допуска маршрута: " + _label_token(str(route_decision["status"]))
            if decision_status not in route_blockers:
                route_blockers.append(decision_status)
        for evidence in evidence_blockers:
            if evidence not in route_blockers:
                route_blockers.append(evidence)
        for evidence in route_decision.get("blockers") or []:
            if isinstance(evidence, str) and evidence.startswith("route_evidence."):
                if evidence.removeprefix("route_evidence.") in evidence_blockers:
                    continue
            if evidence not in route_blockers:
                route_blockers.append(evidence)
        blocker_text = "; ".join(_readable(value) for value in dict.fromkeys(route_blockers))
        actions = [item.get("next_action"), route_decision.get("next_action")]
        next_action = "; ".join(dict.fromkeys(
            str(action).strip() for action in actions
            if isinstance(action, str) and action.strip()
        ))
        populations = item.get("break_even_population_inputs") or [{}]
        for population in populations:
            if not isinstance(population, dict):
                population = {}
            rows.append((
                ROUTE_NAMES[route], item.get("status"), route == first_route,
                item.get("expected_npv"), currency,
                item.get("current_net_price_per_unit"), item.get("break_even_net_price_per_unit"),
                item.get("price_unit"), item.get("basis"), item.get("limitation"), item.get("npv_basis"),
                population.get("field"), population.get("current_value"),
                population.get("break_even_value"), population.get("unit"),
                item.get("cohort_scale_factor"), blocker_text or None, next_action,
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


def _case_prefix(name, route):
    route_label = ROUTE_NAMES.get(route, "Досье" if route is None else _label_token(route))
    scenario_label = SCENARIO_LABELS.get(name, _label_token(name))
    return f"{route_label} · {scenario_label}"


def _scenario_rows(cases):
    rows = []
    for name, route, case in cases:
        prefix = _case_prefix(name, route)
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
        prefix = _case_prefix(name, route)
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
                         flow.get("transaction_id"), amount.get("input_trace"),
                          amount.get("provenance_tier"), amount.get("confidence"),
                          _provenance_label(amount.get("provenance_tier")),
                          _label_token(amount.get("confidence")) if amount.get("confidence") else ""))
    return rows


def _approval_record_type(record):
    if not record:
        return "Подтверждение отсутствует"
    reviewer = str(record.get("reviewer") or "").casefold()
    comment = str(record.get("comment") or record.get("rationale") or "").casefold()
    if "synthetic" in reviewer or "synthetic" in comment or "qa only" in comment:
        return "Тестовое подтверждение · QA ONLY · не экспертное"
    return "Запись подтверждения · полномочия проверяющего требуют проверки"


def _approval_rows(result, cases):
    rows = []
    for indication, nct, contract in _contracts(result):
        gates = contract.get("review_gates") or {}
        label = f"предварительно · {indication} · {nct or 'без NCT'}"
        rows.extend([
            (None, label, "identity", gates.get("identity", "pending"), None, None, None,
             "Предварительное досье: подтверждение не выдано.", "Подтверждение отсутствует"),
            (None, label, "commercial", gates.get("commercial", "pending"), None, None, None,
             "Предварительное досье: подтверждение не выдано.", "Подтверждение отсутствует"),
        ])
    for name, route, case in cases:
        candidate = case.get("candidate") or {}
        identity = candidate.get("identity_review") or {}
        review = candidate.get("review") or {}
        rows.extend([
            (route, name, "identity", identity.get("status"), identity.get("reviewer"),
             identity.get("reviewed_at"), identity.get("approved_evidence_sha256"), identity.get("comment"),
             _approval_record_type(identity)),
            (route, name, "commercial", review.get("status"), review.get("reviewer"),
             review.get("reviewed_at"), review.get("approved_input_sha256"), review.get("comment"),
             _approval_record_type(review)),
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
                    value.get("sha256"), value.get("provenance_tier"), value.get("confidence"),
                    _provenance_label(value.get("provenance_tier")),
                    _label_token(value.get("confidence")) if value.get("confidence") else ""))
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



def _format_columns(ws, columns, number_format):
    for column in columns:
        for row in ws.iter_rows(min_row=2, min_col=column, max_col=column):
            cell = row[0]
            if isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                cell.number_format = number_format


def _format_by_unit(ws, value_column, unit_column):
    for row_index in range(2, ws.max_row + 1):
        cell = ws.cell(row_index, value_column)
        if not isinstance(cell.value, (int, float)) or isinstance(cell.value, bool):
            continue
        unit = str(ws.cell(row_index, unit_column).value or "").casefold()
        if "доля" in unit or "%" in unit or "fraction" in unit:
            cell.number_format = PERCENT_FORMAT
        elif any(token in unit for token in ("руб", "долл", "евро", "usd", "eur")):
            cell.number_format = MONEY_FORMAT
        else:
            cell.number_format = COUNT_FORMAT


def _format_summary(summary):
    for row_index in range(2, summary.max_row + 1):
        label = str(summary.cell(row_index, 1).value or "").casefold()
        cell = summary.cell(row_index, 2)
        if not isinstance(cell.value, (int, float)) or isinstance(cell.value, bool):
            continue
        if "численность" in label or "когорта" in label or "пациент" in label:
            cell.number_format = COUNT_FORMAT
        elif any(token in label for token in ("выручка", "npv", "цена", "денеж", "поступлен", "выплат")):
            cell.number_format = MONEY_FORMAT
        elif any(token in label for token in ("доля", "процент", "вероятность")):
            cell.number_format = PERCENT_FORMAT
    revenue_header = next((
        row for row in range(1, summary.max_row + 1)
        if summary.cell(row, 5).value == "Выручка" and summary.cell(row, 6).value == "Единица"
    ), None)
    if revenue_header is not None:
        _format_columns(summary, [5], MONEY_FORMAT)


def _format_workbook(book, summary):
    _format_summary(summary)
    if "Матрица маршрутов" in book.sheetnames:
        _format_columns(book["Матрица маршрутов"], range(3, 9), MONEY_FORMAT)
    if "Приоритет и пороги" in book.sheetnames:
        sheet = book["Приоритет и пороги"]
        _format_columns(sheet, [4, 6, 7], MONEY_FORMAT)
        _format_columns(sheet, [13, 14], COUNT_FORMAT)
        _format_columns(sheet, [16], MULTIPLE_FORMAT)
    if "Воронка" in book.sheetnames:
        _format_by_unit(book["Воронка"], 2, 3)
    if "Сценарии" in book.sheetnames:
        sheet = book["Сценарии"]
        _format_columns(sheet, [6, 8, 9, 12, 13], MONEY_FORMAT)
        _format_columns(sheet, [10, 14], PERCENT_FORMAT)
        _format_columns(sheet, [11], '0.0')
    if "Годовой прогноз" in book.sheetnames:
        sheet = book["Годовой прогноз"]
        _format_columns(sheet, [2], YEAR_FORMAT)
        _format_columns(sheet, [3, 4, 5, 6, 8], COUNT_FORMAT)
        _format_columns(sheet, [9, 10, 11, 12, 13, 14], MONEY_FORMAT)
    if "Денежные потоки" in book.sheetnames:
        sheet = book["Денежные потоки"]
        _format_columns(sheet, [6], YEAR_FORMAT)
        _format_columns(sheet, [8], MONEY_FORMAT)
    if "Доказательства" in book.sheetnames:
        _format_by_unit(book["Доказательства"], 2, 3)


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
            scenario_label = SCENARIO_LABELS.get(row[3], _label_token(row[3]))
            chart_label = " · ".join(str(part) for part in (row[0], row[2], scenario_label) if part not in (None, ""))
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
            summary.add_chart(chart, "C2")
        # The revenue table is appended after _sheet() has sized the summary's
        # original two columns. Fit its own columns and attach AutoFilter to its
        # actual header row rather than the worksheet's first summary row.
        _fit_columns(summary, min_col=3, max_col=11, min_row=start + 1, max_row=summary.max_row)
        _stripe_rows(summary, start_row=start + 2, end_row=summary.max_row, min_col=1, max_col=11)
        summary.auto_filter.ref = f"A{start + 1}:K{summary.max_row}"
    if result.get("schema") == ROUTE_SCHEMA:
        currency = (result.get("basis") or {}).get("currency")
        if not currency:
            currency = next((
                (case.get("integration") or {}).get("currency") or
                (case.get("cashflow_model") or {}).get("currency")
                for _, _, case in cases
                if (case.get("integration") or {}).get("currency") or
                   (case.get("cashflow_model") or {}).get("currency")
            ), None)
        currency_label = _label_token(currency) if currency else "валюта не указана"
        route_headers = ["Маршрут", "Статус"]
        for scenario in SCENARIO_NAMES:
            route_headers.extend([
                f"{SCENARIO_LABELS[scenario]} · NPV Изварино · {currency_label}",
                f"{SCENARIO_LABELS[scenario]} · NPV производителя · {currency_label}",
            ])
        _sheet(book, "Матрица маршрутов", route_headers, _route_matrix_rows(result))
        _sheet(book, "Приоритет и пороги", [
            "Маршрут", "Статус порога", "Первым изучать", "NPV Изварино", "Валюта",
            "Текущая цена нетто", "Цена безубыточности", "Единица цены",
            "Базис порога", "Ограничение порога", "Основа NPV",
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
        "ID парного перевода", "Трассировка входов", "Происхождение", "Уверенность",
        "Происхождение · метка", "Уверенность · метка"], _cashflow_rows(cases))
    _sheet(book, "Подтверждения", ["Маршрут", "Сценарий", "Проверка", "Статус", "Проверяющий",
        "Дата", "SHA-256", "Комментарий", "Тип записи"], _approval_rows(result, cases))
    evidence, sources = _evidence_rows(result)
    _sheet(book, "Доказательства", ["Путь", "Значение", "Единица", "Статус", "Дата источника",
        "Страна", "Точность даты", "Источник", "Локатор", "Метод", "Допущение", "Причина пропуска", "SHA-256",
        "Происхождение", "Уверенность", "Происхождение · метка", "Уверенность · метка"], evidence)
    _sheet(book, "Источники", ["Путь", "URL", "Статус", "Дата источника", "Наблюдалось",
        "Получено", "Дата снимка", "SHA-256", "Локатор", "Название"], sources)
    _format_workbook(book, summary)
    for sheet in book.worksheets:
        sheet.sheet_view.showGridLines = False
    output = BytesIO()
    book.save(output)
    return output.getvalue()

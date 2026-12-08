"""Explicit adapter from patient/revenue forecasts to Izvarino cash-flow sales."""
from copy import deepcopy
from math import isclose, isfinite
import re


_REVENUE_INPUTS = {
    "chronic": ("existing_eligible", "new_eligible_annual"),
    "staged": ("existing_eligible", "new_eligible_annual"),
    "one_time": ("existing_eligible", "new_eligible_annual"),
    "acute": None,
    "prevention": None,
}
_LONGITUDINAL = {"chronic", "staged"}


def _integer(value, name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name}: expected an integer")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: a non-empty string is required")
    return value.strip()


def _input_evidence(forecast, field, year_index):
    evidence = forecast.get("input_evidence", {})
    profile = f"{field}_by_year"
    if field in {"access_fraction", "share_fraction"} and profile in evidence:
        rows = evidence[profile]
        if not isinstance(rows, list) or year_index >= len(rows):
            raise ValueError(f"forecast.input_evidence.{profile}: missing year {year_index}")
        return f"{profile}[{year_index}]", rows[year_index]
    return field, evidence.get(field)


_PROVENANCE_RANK = {
    "direct": 0, "analog": 1, "benchmark": 2, "stress": 3, "manual_scenario": 4,
}
_CONFIDENCE_RANK = {"high": 0, "medium": 1, "low": 2, "very_low": 3}


def _weakest_evidence_label(trace, field, ranking):
    values = [item.get(field) for item in trace]
    if not values or any(not isinstance(value, str) or value not in ranking for value in values):
        return None
    return max(values, key=ranking.__getitem__)


def _revenue_trace(forecast, year_index):
    kind = forecast.get("kind")
    if kind not in _REVENUE_INPUTS:
        raise ValueError("forecast.kind: unsupported demand model")
    metadata = forecast.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError("forecast.metadata: expected an object")
    population_fields = metadata.get("population_input_fields")
    if not isinstance(population_fields, list) or not population_fields:
        raise ValueError("forecast.metadata.population_input_fields: expected a non-empty list")
    fields = list(population_fields) + [
        "access_fraction", "share_fraction", "units_per_month",
        "duration_months", "net_price_per_unit",
    ]
    if kind in _LONGITUDINAL:
        fields.append("monthly_discontinuation_fraction")

    trace, missing, scenarios = [], [], []
    for field in fields:
        name, raw = _input_evidence(forecast, field, year_index)
        if not isinstance(raw, dict):
            status, value = "missing", None
            raw = {}
        else:
            status, value = raw.get("status"), raw.get("value")
        if status not in {"verified", "estimate", "scenario", "missing"}:
            raise ValueError(f"forecast input evidence {name}: unsupported status {status!r}")
        item = {"field": name, "status": status, "value": value}
        for key in ("unit", "source", "method", "assumption", "missing_reason", "provenance_tier", "confidence"):
            if key in raw:
                item[key] = raw[key]
        trace.append(item)
        if status == "missing" or value is None:
            missing.append(name)
        elif status == "scenario":
            scenarios.append(name)
    return trace, missing, scenarios


def attach_patient_forecast_sales(
    cashflow_model,
    forecast,
    *,
    currency,
    treatment_unit,
    price_basis,
    launch_event_id,
):
    """Return a copied cash-flow model with launch-conditioned Izvarino sales lines.

    The patient forecast supplies conditional-on-launch product sales only.
    Manufacturing costs, CMO fees, royalties and fixed costs are deliberately
    not mapped because their economic owner/route is not encoded by that model.
    """
    if not isinstance(cashflow_model, dict) or not isinstance(forecast, dict):
        raise ValueError("cashflow_model and forecast must be objects")
    currency = _text(currency, "currency")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency: use a three-letter ISO currency code")
    if cashflow_model.get("currency") != currency:
        raise ValueError("currency: must match cashflow_model.currency; FX is not implicit")
    treatment_unit = _text(treatment_unit, "treatment_unit")
    if price_basis != "per_treatment_unit":
        raise ValueError("price_basis: patient forecast revenue requires per_treatment_unit")
    launch_event_id = _text(launch_event_id, "launch_event_id")

    cashflow_base = _integer(cashflow_model.get("base_year"), "cashflow_model.base_year")
    cashflow_horizon = _integer(cashflow_model.get("horizon_years"), "cashflow_model.horizon_years")
    routes = cashflow_model.get("routes")
    if not isinstance(routes, dict) or routes.get("izvarino") not in {
        "own_development", "license_in", "rights_acquisition",
    }:
        raise ValueError("cashflow_model.routes.izvarino: a valid Izvarino route is required")
    events = cashflow_model.get("events")
    if not isinstance(events, list):
        raise ValueError("cashflow_model.events: expected a list")
    launch_event = next(
        (event for event in events if isinstance(event, dict) and event.get("id") == launch_event_id),
        None,
    )
    if launch_event is None:
        raise ValueError(f"launch_event_id: event {launch_event_id!r} does not exist")
    launch_year_index = _integer(launch_event.get("year"), f"events[{launch_event_id}].year")
    if not 0 <= launch_year_index <= cashflow_horizon:
        raise ValueError("launch event year must fall inside the cash-flow horizon")
    launch_calendar_year = cashflow_base + launch_year_index

    if forecast.get("schema_version") != 1 or forecast.get("status") not in {"complete", "partial"}:
        raise ValueError("forecast: unsupported schema version or status")
    metadata = forecast.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError("forecast.metadata: expected an object")
    forecast_base = _integer(metadata.get("base_year"), "forecast.metadata.base_year")
    schedule = forecast.get("annual_schedule")
    if not isinstance(schedule, list) or not schedule:
        raise ValueError("forecast.annual_schedule: a non-empty annual schedule is required")

    existing_flows = cashflow_model.get("cash_flows")
    if not isinstance(existing_flows, list):
        raise ValueError("cashflow_model.cash_flows: expected a list")
    if any(
        isinstance(flow, dict) and flow.get("owner") == "izvarino"
        and flow.get("category") == "sales_revenue"
        for flow in existing_flows
    ):
        raise ValueError("cashflow_model already contains Izvarino sales_revenue; refusing to double-count")

    ids = {flow.get("id") for flow in existing_flows if isinstance(flow, dict)}
    generated = []
    for expected_index, row in enumerate(schedule):
        if not isinstance(row, dict):
            raise ValueError(f"forecast.annual_schedule[{expected_index}]: expected an object")
        year_index = _integer(row.get("year_index"), f"annual_schedule[{expected_index}].year_index")
        calendar_year = _integer(row.get("calendar_year"), f"annual_schedule[{expected_index}].calendar_year")
        if year_index != expected_index or calendar_year != forecast_base + year_index:
            raise ValueError("forecast schedule must have contiguous zero-based indexes and matching calendar years")
        if calendar_year < launch_calendar_year:
            raise ValueError(
                f"forecast year {calendar_year} precedes launch event year {launch_calendar_year}"
            )
        cashflow_year = calendar_year - cashflow_base
        if not 0 <= cashflow_year <= cashflow_horizon:
            raise ValueError(
                f"forecast calendar year {calendar_year} maps outside cash-flow horizon "
                f"({cashflow_base}..{cashflow_base + cashflow_horizon})"
            )

        flow_id = f"patient_forecast_sales_{calendar_year}"
        if flow_id in ids:
            raise ValueError(f"duplicate cash-flow id: {flow_id}")
        ids.add(flow_id)
        revenue = row.get("gross_net_price_revenue")
        trace, missing_inputs, scenario_inputs = _revenue_trace(forecast, year_index)
        if revenue is None:
            # Only revenue-driving inputs belong in this explanation. Missing
            # optional COGS/royalty/fixed-cost fields do not explain missing sales.
            reasons = list(missing_inputs)
            reason = (
                f"Patient forecast revenue is unavailable for {calendar_year}; "
                f"missing or unresolved inputs: {', '.join(reasons)}"
                if reasons else
                f"Patient forecast revenue is unavailable for {calendar_year}; inspect forecast provenance."
            )
            amount = {"value": None, "status": "missing", "missing_reason": reason, "input_trace": trace}
        else:
            if isinstance(revenue, bool) or not isinstance(revenue, (int, float)) or not isfinite(revenue) or revenue < 0:
                raise ValueError(f"forecast revenue for {calendar_year}: expected a finite non-negative amount")
            if missing_inputs:
                raise ValueError(
                    f"forecast revenue for {calendar_year} is populated despite missing revenue inputs: "
                    + ", ".join(missing_inputs)
                )
            unit_count = row.get("treatment_units")
            price = next(item["value"] for item in trace if item["field"] == "net_price_per_unit")
            if (
                isinstance(unit_count, bool) or not isinstance(unit_count, (int, float))
                or not isfinite(unit_count) or unit_count < 0
                or isinstance(price, bool) or not isinstance(price, (int, float))
                or not isfinite(price) or price < 0
                or not isclose(revenue, unit_count * price, rel_tol=1e-9, abs_tol=1e-6)
            ):
                raise ValueError(
                    f"forecast revenue for {calendar_year} does not reconcile to treatment_units × net_price_per_unit"
                )
            method = (
                f"gross_net_price_revenue = treatment_units × net_price_per_unit; "
                f"treatment_unit={treatment_unit}; price_basis={price_basis}; "
                f"calendar_year={calendar_year}; inputs="
                + ", ".join(f"{item['field']}:{item['status']}" for item in trace)
            )
            if scenario_inputs:
                amount = {
                    "value": revenue, "status": "scenario",
                    "assumption": "Derived from the patient forecast using scenario inputs: "
                    + ", ".join(scenario_inputs) + ". " + method,
                    "input_trace": trace,
                }
            else:
                amount = {
                    "value": revenue, "status": "estimate",
                    "source": "PharmaRadar patient_forecast.calculate_forecast",
                    "method": method,
                    "input_trace": trace,
                }

        provenance_tier = _weakest_evidence_label(trace, "provenance_tier", _PROVENANCE_RANK)
        confidence = _weakest_evidence_label(trace, "confidence", _CONFIDENCE_RANK)
        if provenance_tier is not None:
            amount["provenance_tier"] = provenance_tier
        if confidence is not None:
            amount["confidence"] = confidence

        generated.append({
            "id": flow_id,
            "owner": "izvarino",
            "category": "sales_revenue",
            "year": cashflow_year,
            "direction": "inflow",
            "amount": amount,
            "currency": currency,
            "conditional_on": {"event_id": launch_event_id, "outcome": "success"},
            "internal_transfer": False,
            "transaction_id": None,
        })

    result = deepcopy(cashflow_model)
    result["cash_flows"] = [*result["cash_flows"], *generated]
    return result

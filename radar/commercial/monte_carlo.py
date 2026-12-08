"""Conditional Monte Carlo overlay for the existing PharmaRadar finance engines.

This module does not infer distributions from pessimistic/base/optimistic cases.
It samples explicit, provenance-labelled input distributions, then reuses
patient_forecast, patient_cashflow_adapter and cashflow_engine for every draw.
"""
from copy import deepcopy
from hashlib import sha256
from math import ceil, isfinite, sqrt
from random import Random
from statistics import fmean, stdev
from time import perf_counter

from .cashflow_engine import (
    IZVARINO_ROUTES, MAX_EVENTS, PARTNER_ROUTE, PERSPECTIVES,
    calculate as calculate_cashflow,
)
from .patient_cashflow_adapter import attach_patient_forecast_sales
from .patient_forecast import calculate_forecast


SCHEMA = "pharmaradar.commercial.monte_carlo.v1"
MAX_SIMULATIONS = 100_000
DISTRIBUTIONS = {"constant", "uniform", "triangular", "discrete"}
TARGETS = {"forecast_input", "discount_rate", "cashflow_amount", "event_probability"}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: a non-empty string is required")
    return value.strip()


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name}: expected a finite number")
    return float(value)


def _usable(record, name):
    if not isinstance(record, dict):
        raise ValueError(f"Monte Carlo blocked: {name} must be an evidence object")
    value = record.get("value")
    if record.get("status") not in {"verified", "estimate", "scenario"} or value is None:
        raise ValueError(f"Monte Carlo blocked: {name} is missing or not usable")
    _number(value, name + ".value")
    if record.get("usable_in_financial_model") is not True:
        raise ValueError(f"Monte Carlo blocked: {name}.usable_in_financial_model must be true")
    if record["status"] in {"verified", "estimate"}:
        _text(record.get("source"), name + ".source")
        _text(record.get("method"), name + ".method")
    else:
        _text(record.get("assumption"), name + ".assumption")
    return float(value)


def _probability(value, name):
    number = _number(value, name)
    if not 0 <= number <= 1:
        raise ValueError(f"{name}: probability must be between 0 and 1")
    return number


def _evidence_items(value, name):
    if isinstance(value, list):
        for index, item in enumerate(value):
            _usable(item, f"{name}[{index}]")
    else:
        _usable(value, name)


def _target_record(route, target, route_id):
    kind = target.get("kind")
    if kind == "forecast_input":
        field = _text(target.get("field"), "target.field")
        record = (route.get("forecast_inputs") or {}).get(field)
        name = f"{route_id}.forecast_inputs.{field}"
    elif kind == "discount_rate":
        owner = _text(target.get("owner"), "target.owner")
        record = ((route.get("cashflow_model") or {}).get("discount_rate") or {}).get(owner)
        name = f"{route_id}.cashflow_model.discount_rate.{owner}"
    elif kind == "cashflow_amount":
        flow_id = _text(target.get("flow_id"), "target.flow_id")
        flow = next((item for item in (route.get("cashflow_model") or {}).get("cash_flows", [])
                     if isinstance(item, dict) and item.get("id") == flow_id), None)
        record = flow.get("amount") if flow else None
        name = f"{route_id}.cashflow_model.cash_flows.{flow_id}.amount"
    elif kind == "event_probability":
        event_id = _text(target.get("event_id"), "target.event_id")
        event = next((item for item in (route.get("cashflow_model") or {}).get("events", [])
                      if isinstance(item, dict) and item.get("id") == event_id), None)
        record = event.get("conditional_probability") if event else None
        name = f"{route_id}.cashflow_model.events.{event_id}.conditional_probability"
    else:
        raise ValueError(f"Unsupported Monte Carlo target kind: {kind!r}")
    if not isinstance(record, dict):
        raise ValueError(f"{name}: target does not resolve to an evidence object")
    return record, name


def _validate_source_reference(source, name):
    """Reject empty provenance labels that would otherwise be reported as sources."""
    if source is None:
        return
    if isinstance(source, str):
        _text(source, name)
        return
    if not isinstance(source, dict) or not source:
        raise ValueError(f"{name}: expected a non-empty source reference object or label")
    if "kind" in source:
        _text(source.get("kind"), name + ".kind")
    if source.get("kind") in {"synthetic", "analyst_assumption"}:
        _text(source.get("label") or source.get("title"), name + ".label")
        return
    locator_fields = ("url", "locator", "reference", "title", "label")
    if not any(isinstance(source.get(field), str) and source[field].strip()
               for field in locator_fields):
        raise ValueError(
            f"{name}: source object requires a non-empty url, locator, reference, title or label"
        )


def _validate_distribution(spec, index):
    name = f"variables[{index}]"
    _text(spec.get("id"), name + ".id")
    _text(spec.get("unit"), name + ".unit")
    _text(spec.get("assumption"), name + ".assumption")
    if spec.get("source") is None and not spec.get("assumption"):
        raise ValueError(f"{name}: source or analytical assumption is required")
    _validate_source_reference(spec.get("source"), name + ".source")
    distribution = spec.get("distribution")
    if distribution not in DISTRIBUTIONS:
        raise ValueError(f"{name}.distribution: supported values are {sorted(DISTRIBUTIONS)}")
    parameters = spec.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError(f"{name}.parameters: expected an object")
    bounds = spec.get("bounds")
    if not isinstance(bounds, list) or len(bounds) != 2:
        raise ValueError(f"{name}.bounds: explicit [minimum, maximum] required")
    low_bound, high_bound = (_number(bounds[0], name + ".bounds[0]"),
                             _number(bounds[1], name + ".bounds[1]"))
    if low_bound > high_bound:
        raise ValueError(f"{name}.bounds: minimum exceeds maximum")

    if distribution == "constant":
        value = _number(parameters.get("value"), name + ".parameters.value")
        values = [value]
        expected = {"value"}
    elif distribution == "uniform":
        low = _number(parameters.get("low"), name + ".parameters.low")
        high = _number(parameters.get("high"), name + ".parameters.high")
        if low > high:
            raise ValueError(f"{name}: uniform low exceeds high")
        values, expected = [low, high], {"low", "high"}
    elif distribution == "triangular":
        low = _number(parameters.get("low"), name + ".parameters.low")
        mode = _number(parameters.get("mode"), name + ".parameters.mode")
        high = _number(parameters.get("high"), name + ".parameters.high")
        if not low <= mode <= high:
            raise ValueError(f"{name}: triangular parameters must satisfy low <= mode <= high")
        values, expected = [low, mode, high], {"low", "mode", "high"}
    else:
        raw = parameters.get("values")
        if not isinstance(raw, list) or not raw:
            raise ValueError(f"{name}.parameters.values: a non-empty list is required")
        values = [_number(value, name + ".parameters.values") for value in raw]
        expected = {"values"}
    if set(parameters) != expected:
        raise ValueError(f"{name}.parameters: expected exactly {sorted(expected)}")
    if any(value < low_bound or value > high_bound for value in values):
        raise ValueError(f"{name}: distribution parameters must lie inside explicit bounds")

    target = spec.get("target")
    if not isinstance(target, dict) or target.get("kind") not in TARGETS:
        raise ValueError(f"{name}.target: unsupported or missing target")
    target_kind = target["kind"]
    if target_kind == "event_probability":
        if low_bound < 0 or high_bound > 1 or any(not 0 <= value <= 1 for value in values):
            raise ValueError(f"{name}: event-probability distribution and bounds must stay within [0, 1]")
    elif target_kind == "discount_rate" and (low_bound <= -1 or any(value <= -1 for value in values)):
        raise ValueError(f"{name}: discount-rate distribution and bounds must stay above -100%")
    elif target_kind == "cashflow_amount" and (low_bound < 0 or any(value < 0 for value in values)):
        raise ValueError(f"{name}: cash-flow amount distribution and bounds cannot be negative")
    routes = spec.get("routes", ["*"])
    if routes != "*":
        if (not isinstance(routes, list) or not routes
                or any(not isinstance(route, str) or not route.strip() or route == "*" for route in routes)):
            raise ValueError(f"{name}.routes: expected '*' or a non-empty list of route IDs")
        if len(set(routes)) != len(routes):
            raise ValueError(f"{name}.routes: duplicate route IDs are not allowed")
    dependence = spec.get("dependence")
    if not isinstance(dependence, dict):
        raise ValueError(f"{name}.dependence: explicit dependence declaration required")
    dep_type = dependence.get("type")
    _text(dependence.get("rationale"), name + ".dependence.rationale")
    if dep_type == "shared_uniform":
        if set(dependence) != {"type", "group", "rationale"}:
            raise ValueError(f"{name}.dependence: shared_uniform requires exactly type, group and rationale")
        _text(dependence.get("group"), name + ".dependence.group")
    elif dep_type == "independent":
        if set(dependence) != {"type", "independent_of", "rationale"}:
            raise ValueError(f"{name}.dependence: independent requires exactly type, independent_of and rationale")
        peers = dependence.get("independent_of")
        if not isinstance(peers, list) or not peers or any(not isinstance(x, str) or not x.strip() for x in peers):
            raise ValueError(f"{name}.dependence.independent_of: list the inputs assumed independent")
    else:
        raise ValueError(f"{name}.dependence.type: expected independent or shared_uniform")
    return low_bound, high_bound


def _quantile_draw(distribution, parameters, uniform):
    if distribution == "constant":
        return float(parameters["value"])
    if distribution == "uniform":
        return parameters["low"] + uniform * (parameters["high"] - parameters["low"])
    if distribution == "triangular":
        low, mode, high = parameters["low"], parameters["mode"], parameters["high"]
        if low == high:
            return float(low)
        split = (mode - low) / (high - low)
        if uniform < split:
            return low + sqrt(uniform * (high - low) * (mode - low))
        return high - sqrt((1 - uniform) * (high - low) * (high - mode))
    values = parameters["values"]
    return float(values[min(int(uniform * len(values)), len(values) - 1)])


def _rng(seed, key):
    digest = sha256(f"{seed}:{key}".encode("utf-8")).digest()
    return Random(int.from_bytes(digest[:8], "big"))


def _event_order(events, horizon):
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise ValueError(f"Monte Carlo blocked: events must be a list of at most {MAX_EVENTS} entries")
    if isinstance(horizon, bool) or not isinstance(horizon, int) or horizon < 0:
        raise ValueError("Monte Carlo blocked: cash-flow horizon must be a non-negative integer")
    by_id, order = {}, []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise ValueError(f"Monte Carlo blocked: events[{index}] must be an object")
        event_id = _text(event.get("id"), f"events[{index}].id")
        if event_id in by_id:
            raise ValueError(f"Monte Carlo blocked: duplicate event ID {event_id}")
        parent = event.get("parent_event_id")
        if parent is not None:
            _text(parent, f"events[{index}].parent_event_id")
        year = event.get("year")
        if isinstance(year, bool) or not isinstance(year, int) or not 0 <= year <= horizon:
            raise ValueError(f"Monte Carlo blocked: events[{index}].year must be an integer within the cash-flow horizon")
        probability = _usable(
            event.get("conditional_probability"),
            f"event.{event_id}.conditional_probability",
        )
        _probability(probability, f"event.{event_id}.conditional_probability.value")
        by_id[event_id] = event

    state = {}

    def visit(event_id):
        if state.get(event_id) == 1:
            raise ValueError("Monte Carlo blocked: event graph contains a cycle")
        if state.get(event_id) == 2:
            return
        state[event_id] = 1
        parent = by_id[event_id].get("parent_event_id")
        if parent is not None:
            if parent not in by_id:
                raise ValueError(f"Monte Carlo blocked: event {event_id} has unknown parent {parent}")
            if by_id[parent]["year"] > by_id[event_id]["year"]:
                raise ValueError(f"Monte Carlo blocked: event {event_id} occurs before its parent {parent}")
            visit(parent)
        state[event_id] = 2
        order.append(event_id)

    for event_id in by_id:
        visit(event_id)
    return by_id, order

def _validate_route(route_id, route):
    if not isinstance(route, dict):
        raise ValueError(f"Monte Carlo blocked: route {route_id} must be an object")
    kind = _text(route.get("forecast_kind"), f"{route_id}.forecast_kind")
    inputs = route.get("forecast_inputs")
    if not isinstance(inputs, dict):
        raise ValueError(f"Monte Carlo blocked: {route_id}.forecast_inputs is required")
    for field, value in inputs.items():
        _evidence_items(value, f"{route_id}.forecast_inputs.{field}")
    forecast = calculate_forecast(kind, deepcopy(inputs))
    if forecast.get("status") != "complete" or forecast.get("missing_inputs"):
        raise ValueError(f"Monte Carlo blocked: {route_id} forecast is incomplete: {forecast.get('missing_inputs')}")

    integration = route.get("integration")
    if not isinstance(integration, dict):
        raise ValueError(f"Monte Carlo blocked: {route_id}.integration is required")
    for key in ("currency", "treatment_unit", "price_basis", "launch_event_id"):
        _text(integration.get(key), f"{route_id}.integration.{key}")
    if integration.get("price_basis") != "per_treatment_unit":
        raise ValueError(f"Monte Carlo blocked: {route_id}: only per_treatment_unit integration is supported")

    model = route.get("cashflow_model")
    if not isinstance(model, dict):
        raise ValueError(f"Monte Carlo blocked: {route_id}.cashflow_model is required")
    if model.get("currency") != integration.get("currency"):
        raise ValueError(f"Monte Carlo blocked: {route_id}: forecast and cash-flow currencies differ")
    route_map = model.get("routes")
    if not isinstance(route_map, dict) or not route_map:
        raise ValueError(f"Monte Carlo blocked: {route_id}.cashflow_model.routes is required")
    unknown_owners = set(route_map) - set(PERSPECTIVES)
    if unknown_owners:
        raise ValueError(
            f"Monte Carlo blocked: {route_id} has unsupported owners "
            f"{sorted(str(owner) for owner in unknown_owners)}"
        )
    if route_map.get("izvarino") not in IZVARINO_ROUTES:
        raise ValueError(f"Monte Carlo blocked: {route_id} requires a supported Izvarino route")
    if route_map.get("manufacturing_partner") not in (None, PARTNER_ROUTE):
        raise ValueError(f"Monte Carlo blocked: {route_id} has an unsupported manufacturing-partner route")
    rates = model.get("discount_rate")
    if not isinstance(rates, dict):
        raise ValueError(f"Monte Carlo blocked: {route_id}.cashflow_model.discount_rate is required")
    for owner, route_name in route_map.items():
        if route_name is not None:
            rate = _usable(rates.get(owner), f"{route_id}.discount_rate.{owner}")
            if rate <= -1:
                raise ValueError(f"Monte Carlo blocked: {route_id}.discount_rate.{owner} must be greater than -100%")
    event_graph = _event_order(model.get("events"), model.get("horizon_years"))
    if integration["launch_event_id"] not in event_graph[0]:
        raise ValueError(f"Monte Carlo blocked: {route_id} launch event {integration['launch_event_id']} is not defined")
    for flow in model.get("cash_flows") or []:
        if not isinstance(flow, dict):
            raise ValueError(f"Monte Carlo blocked: {route_id}.cash_flows entries must be objects")
        _usable(flow.get("amount"), f"{route_id}.cash_flow.{flow.get('id')}.amount")

    integrated = attach_patient_forecast_sales(
        model, forecast, currency=integration["currency"],
        treatment_unit=integration["treatment_unit"],
        price_basis=integration["price_basis"],
        launch_event_id=integration["launch_event_id"],
    )
    result = calculate_cashflow(integrated)
    for owner, route_name in (model.get("routes") or {}).items():
        if route_name is not None and result["perspectives"][owner]["status"] != "complete":
            raise ValueError(
                f"Monte Carlo blocked: {route_id}/{owner} cash flow is "
                f"{result['perspectives'][owner]['status']}: "
                f"{result['perspectives'][owner].get('missing_inputs')}"
            )
    return forecast, result, event_graph


def _validate_model(model):
    if not isinstance(model, dict) or model.get("schema") != SCHEMA:
        raise ValueError(f"Expected {SCHEMA} input")
    label = _text(model.get("model_label"), "model_label")
    classification = model.get("data_classification")
    if classification not in {"synthetic", "analyst_assumptions", "mixed"}:
        raise ValueError("data_classification must be synthetic, analyst_assumptions or mixed")
    seed = model.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    simulations = model.get("simulations")
    if isinstance(simulations, bool) or not isinstance(simulations, int) or not 1 <= simulations <= MAX_SIMULATIONS:
        raise ValueError(f"simulations must be an integer in 1..{MAX_SIMULATIONS}")
    gate = model.get("gate")
    required_gate = ("can_calculate_npv", "identity_approved", "commercial_approved", "input_digest_valid")
    if not isinstance(gate, dict) or any(gate.get(key) is not True for key in required_gate):
        raise ValueError("Monte Carlo blocked: can_calculate_npv, both approvals and a current input digest are required")
    event_sampling = model.get("event_sampling")
    if (not isinstance(event_sampling, dict) or event_sampling.get("type") != "independent_uniforms"
            or not isinstance(event_sampling.get("rationale"), str) or not event_sampling["rationale"].strip()):
        raise ValueError("event_sampling must declare independent_uniforms and its rationale")

    routes = model.get("routes")
    if not isinstance(routes, dict) or not routes:
        raise ValueError("At least one route is required")
    if any(not isinstance(key, str) or not key.strip() for key in routes):
        raise ValueError("Route identifiers must be non-empty strings")
    route_ids = sorted(routes)
    base_signatures = []
    route_event_graphs = {}
    event_signatures = {}
    for route_id in route_ids:
        route = routes[route_id]
        _, _, event_graph = _validate_route(route_id, route)
        route_event_graphs[route_id] = event_graph
        for event_id, event in event_graph[0].items():
            signature = (event.get("parent_event_id"), event.get("year"))
            if event_id in event_signatures and event_signatures[event_id] != signature:
                raise ValueError(
                    f"Monte Carlo blocked: shared event {event_id} has inconsistent parent/year across routes"
                )
            event_signatures[event_id] = signature
        cash = route["cashflow_model"]
        integration = route["integration"]
        if not isinstance(cash.get("tax_treatment"), dict):
            raise ValueError(f"Monte Carlo blocked: {route_id}.tax_treatment must be an object")
        base_signatures.append((
            route["forecast_kind"],
            route["forecast_inputs"]["base_year"]["value"],
            route["forecast_inputs"]["horizon_years"]["value"],
            cash["currency"], cash["base_year"], cash["horizon_years"],
            cash["money_basis"], cash["discount_rate_basis"],
            tuple(sorted(cash["tax_treatment"].items())),
            integration["currency"], integration["treatment_unit"],
            integration["price_basis"], integration["launch_event_id"],
        ))
    if any(signature != base_signatures[0] for signature in base_signatures[1:]):
        raise ValueError("Routes must share demand, currency, horizon, tax and treatment-unit bases")

    variables = model.get("variables")
    if not isinstance(variables, list) or not variables:
        raise ValueError("At least one explicit probabilistic input variable is required")
    ids, targets = set(), set()
    specs_by_id = {}
    for index, spec in enumerate(variables):
        if not isinstance(spec, dict):
            raise ValueError(f"variables[{index}] must be an object")
        _validate_distribution(spec, index)
        variable_id = spec["id"]
        if variable_id in ids:
            raise ValueError(f"Duplicate Monte Carlo variable id: {variable_id}")
        ids.add(variable_id)
        specs_by_id[variable_id] = spec
        scope = route_ids if spec.get("routes", ["*"]) == "*" else spec.get("routes", ["*"])
        unknown = set(scope) - set(route_ids)
        if unknown:
            raise ValueError(f"{variable_id}: unknown route scope {sorted(unknown)}")
        for route_id in scope:
            record, name = _target_record(routes[route_id], spec["target"], route_id)
            _usable(record, name)
            if record.get("unit") and record["unit"] != spec["unit"]:
                raise ValueError(f"{variable_id}: unit {spec['unit']} conflicts with {name}.unit={record['unit']}")
            signature = (route_id, tuple(sorted(spec["target"].items())))
            if signature in targets:
                raise ValueError(f"Multiple variables target the same input: {name}")
            targets.add(signature)

    shared_groups = {}
    for variable_id, spec in specs_by_id.items():
        dependence = spec["dependence"]
        if dependence["type"] == "shared_uniform":
            group = dependence["group"]
            shared_groups.setdefault(group, set()).add(variable_id)
        else:
            peers = dependence["independent_of"]
            if len(set(peers)) != len(peers):
                raise ValueError(f"{variable_id}: dependence.independent_of contains duplicate variable IDs")
            if variable_id in peers:
                raise ValueError(f"{variable_id}: a variable cannot be independent of itself")
            unknown_peers = set(peers) - ids
            if unknown_peers:
                raise ValueError(f"{variable_id}: independent_of references unknown variables {sorted(unknown_peers)}")

    for group, members in shared_groups.items():
        if len(members) < 2:
            raise ValueError(f"shared_uniform group {group} must contain at least two variables")
    return label, classification, seed, simulations, route_ids, variables, route_event_graphs


def _provenance_tier(source):
    if source is None:
        return "analyst_assumption"
    if isinstance(source, dict) and source.get("kind") == "synthetic":
        return "synthetic"
    if isinstance(source, dict) and source.get("kind") == "analyst_assumption":
        return "analyst_assumption"
    return "source"


def _apply_variable(route, route_id, spec, value):
    record, name = _target_record(route, spec["target"], route_id)
    record["value"] = value
    record["status"] = "scenario"
    record["assumption"] = (
        spec["assumption"] + " Sampled from " + spec["distribution"] +
        " with parameters " + repr(spec["parameters"]) + "."
    )
    record["unit"] = spec["unit"]
    record["usable_in_financial_model"] = True
    source = spec.get("source")
    record["provenance_tier"] = _provenance_tier(source)
    record["confidence"] = spec.get("confidence", "very_low")
    if source is not None:
        record["source"] = deepcopy(source)
    else:
        record.pop("source", None)
        record.pop("method", None)
    _usable(record, name)


def _sample_events(model, event_graph, route_id, event_uniforms, iteration, counts):
    _, order = event_graph
    # Bind the prevalidated order to this iteration's copied cash-flow model.
    # Never mutate the caller's source model or a previous simulation's event evidence.
    events = model.get("events") or []
    by_id = {event["id"]: event for event in events}
    outcomes, attempted = {}, {}
    for event_id in order:
        event = by_id[event_id]
        parent = event.get("parent_event_id")
        if parent is not None and not outcomes[parent]:
            success, was_attempted = False, False
        else:
            probability = _usable(
                event.get("conditional_probability"),
                f"{route_id}.event.{event_id}.conditional_probability",
            )
            success = event_uniforms[event_id][iteration] < probability
            was_attempted = True
        outcomes[event_id], attempted[event_id] = success, was_attempted
        stat = counts.setdefault(event_id, {
            "attempted": 0, "not_attempted": 0, "successes": 0, "failures": 0,
        })
        if was_attempted:
            stat["attempted"] += 1
            stat["successes"] += int(success)
            stat["failures"] += int(not success)
        else:
            stat["not_attempted"] += 1
        record = event["conditional_probability"]
        record["value"] = 1.0 if success else 0.0
        record["status"] = "scenario"
        record["assumption"] = (
            f"Monte Carlo Bernoulli outcome sampled once for event {event_id}; "
            f"attempted={was_attempted}, success={success}."
        )
        record["usable_in_financial_model"] = True
    return outcomes, attempted


def _nearest_rank(values, probability):
    ordered = sorted(values)
    return ordered[max(0, ceil(probability * len(ordered)) - 1)]


def _mean_confidence_interval(values, z=1.959963984540054):
    if len(values) < 2:
        return None, None
    standard_error = stdev(values) / sqrt(len(values))
    mean = fmean(values)
    return standard_error, [mean - z * standard_error, mean + z * standard_error]


def _wilson_interval(successes, trials, z=1.959963984540054):
    if trials < 1:
        return None
    proportion = successes / trials
    z2 = z * z
    denominator = 1 + z2 / trials
    center = (proportion + z2 / (2 * trials)) / denominator
    margin = z * sqrt((proportion * (1 - proportion) / trials) + z2 / (4 * trials * trials)) / denominator
    return [max(0.0, center - margin), min(1.0, center + margin)]


def _summarize(values):
    successes = sum(value > 0 for value in values)
    standard_error, mean_ci = _mean_confidence_interval(values)
    return {
        "expected_npv": fmean(values),
        "expected_npv_standard_error": standard_error,
        "expected_npv_ci95_normal_approx": mean_ci,
        "probability_positive_npv": successes / len(values),
        "probability_positive_npv_ci95_wilson": _wilson_interval(successes, len(values)),
        "npv_p10": _nearest_rank(values, 0.10),
        "npv_p50": _nearest_rank(values, 0.50),
        "npv_p90": _nearest_rank(values, 0.90),
        "successful_simulations": len(values),
    }


def _ranks(values):
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    result = [0.0] * len(values)
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and ordered[end][1] == ordered[start][1]:
            end += 1
        average_rank = ((start + 1) + end) / 2
        for index in range(start, end):
            result[ordered[index][0]] = average_rank
        start = end
    return result


def _spearman_rank_correlation(left, right):
    if len(left) != len(right) or len(left) < 2:
        return None
    left_ranks, right_ranks = _ranks(left), _ranks(right)
    left_mean, right_mean = fmean(left_ranks), fmean(right_ranks)
    numerator = sum((x - left_mean) * (y - right_mean) for x, y in zip(left_ranks, right_ranks))
    left_sum = sum((x - left_mean) ** 2 for x in left_ranks)
    right_sum = sum((y - right_mean) ** 2 for y in right_ranks)
    denominator = sqrt(left_sum * right_sum)
    return numerator / denominator if denominator else None


def run_monte_carlo(model):
    """Run explicit Monte Carlo assumptions through the existing forecast and cash-flow engines.

    Common random numbers are used for shared route inputs and event IDs. Each
    event probability is sampled once as a Bernoulli outcome, then passed to
    cashflow_engine as 0/1 so that the engine does not probability-weight it a
    second time. No scenario weights are inferred from commercial scenarios.
    """
    started = perf_counter()
    label, classification, seed, simulations, route_ids, variables, event_graphs = _validate_model(model)

    groups = {}
    for spec in variables:
        dependence = spec["dependence"]
        key = ("group:" + dependence["group"] if dependence["type"] == "shared_uniform"
               else "variable:" + spec["id"])
        groups.setdefault(key, None)
    for key in groups:
        rng = _rng(seed, key)
        groups[key] = [rng.random() for _ in range(simulations)]
    variable_draws = {}
    for spec in variables:
        dependence = spec["dependence"]
        key = ("group:" + dependence["group"] if dependence["type"] == "shared_uniform"
               else "variable:" + spec["id"])
        uniforms = groups[key]
        variable_draws[spec["id"]] = [
            _quantile_draw(spec["distribution"], spec["parameters"], u) for u in uniforms
        ]

    event_ids = sorted({
        event_id
        for by_id, _ in event_graphs.values()
        for event_id in by_id
    })
    event_uniforms = {}
    for event_id in event_ids:
        event_rng = _rng(seed, "event:" + event_id)
        event_uniforms[event_id] = [event_rng.random() for _ in range(simulations)]

    npvs = {
        route_id: {
            owner: [] for owner, route_name in (model["routes"][route_id]["cashflow_model"]["routes"] or {}).items()
            if route_name is not None
        }
        for route_id in route_ids
    }
    event_counts = {route_id: {} for route_id in route_ids}

    for iteration in range(simulations):
        for route_id in route_ids:
            route = deepcopy(model["routes"][route_id])
            for spec in variables:
                scope = route_ids if spec.get("routes", ["*"]) == "*" else spec.get("routes", ["*"])
                if route_id in scope:
                    _apply_variable(route, route_id, spec, variable_draws[spec["id"]][iteration])
            forecast = calculate_forecast(route["forecast_kind"], route["forecast_inputs"])
            if forecast.get("status") != "complete" or forecast.get("missing_inputs"):
                raise ValueError(f"Monte Carlo blocked during simulation {iteration}: {route_id} forecast incomplete")
            integration = route["integration"]
            integrated = attach_patient_forecast_sales(
                route["cashflow_model"], forecast,
                currency=integration["currency"], treatment_unit=integration["treatment_unit"],
                price_basis=integration["price_basis"], launch_event_id=integration["launch_event_id"],
            )
            _sample_events(integrated, event_graphs[route_id], route_id, event_uniforms, iteration, event_counts[route_id])
            cashflow = calculate_cashflow(integrated)
            for owner in npvs[route_id]:
                perspective = cashflow["perspectives"][owner]
                if perspective["status"] != "complete":
                    raise ValueError(
                        f"Monte Carlo blocked during simulation {iteration}: "
                        f"{route_id}/{owner} is {perspective['status']}"
                    )
                value = perspective["metrics"].get("expected_npv")
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                    raise ValueError(f"Monte Carlo produced no finite NPV for {route_id}/{owner}")
                npvs[route_id][owner].append(float(value))

    route_results = {}
    for route_id in route_ids:
        perspective_results = {}
        for owner, values in npvs[route_id].items():
            summary = _summarize(values)
            scope_variables = [
                spec for spec in variables
                if spec.get("routes", ["*"]) == "*" or route_id in spec.get("routes", ["*"])
            ]
            summary["input_sensitivity"] = [
                {
                    "variable_id": spec["id"],
                    "method": "spearman_rank_correlation",
                    "coefficient": _spearman_rank_correlation(variable_draws[spec["id"]], values),
                    "sample_count": len(values),
                    "interpretation": "Monotonic rank association in this simulation design; not a causal effect. Correlated inputs can share explanatory variation.",
                }
                for spec in scope_variables
            ]
            perspective_results[owner] = summary
        route_results[route_id] = {
            "feasibility_status": model["routes"][route_id].get("feasibility_status", "not_evaluated"),
            "perspectives": perspective_results,
            "event_outcomes": {
                event_id: {
                    **stats,
                    "success_rate_when_attempted": (
                        stats["successes"] / stats["attempted"] if stats["attempted"] else None
                    ),
                    "success_rate_when_attempted_ci95_wilson": _wilson_interval(
                        stats["successes"], stats["attempted"]
                    ),
                }
                for event_id, stats in event_counts[route_id].items()
            },
        }

    paired = []
    for left_index, left in enumerate(route_ids):
        for right in route_ids[left_index + 1:]:
            common_owners = sorted(set(npvs[left]) & set(npvs[right]))
            for owner in common_owners:
                differences = [
                    a - b for a, b in zip(npvs[left][owner], npvs[right][owner])
                ]
                difference_summary = _summarize(differences)
                paired.append({
                    "route_a": left, "route_b": right, "perspective": owner,
                    "expected_npv_difference": difference_summary["expected_npv"],
                    "expected_npv_difference_standard_error": difference_summary["expected_npv_standard_error"],
                    "expected_npv_difference_ci95_normal_approx": difference_summary["expected_npv_ci95_normal_approx"],
                    "probability_route_a_beats_route_b": difference_summary["probability_positive_npv"],
                    "probability_route_a_beats_route_b_ci95_wilson": difference_summary["probability_positive_npv_ci95_wilson"],
                    "difference_p10": difference_summary["npv_p10"],
                    "difference_p50": difference_summary["npv_p50"],
                    "difference_p90": difference_summary["npv_p90"],
                    "successful_simulations": len(differences),
                    "common_random_numbers": True,
                })

    variable_metadata = []
    for spec in variables:
        values = variable_draws[spec["id"]]
        variable_metadata.append({
            "id": spec["id"], "target": deepcopy(spec["target"]),
            "routes": deepcopy(spec.get("routes", ["*"])),
            "distribution": spec["distribution"], "parameters": deepcopy(spec["parameters"]),
            "unit": spec["unit"], "bounds": deepcopy(spec["bounds"]),
            "source": deepcopy(spec.get("source")), "assumption": spec["assumption"],
            "provenance_tier": _provenance_tier(spec.get("source")),
            "dependence": deepcopy(spec["dependence"]),
            "sample_summary": {"minimum": min(values), "mean": fmean(values), "maximum": max(values)},
        })

    return {
        "schema": SCHEMA,
        "status": "conditional_monte_carlo",
        "model_label": label,
        "data_classification": classification,
        "conditional_on_analyst_model": classification != "synthetic",
        "qa_only": classification == "synthetic",
        "seed": seed,
        "simulations": simulations,
        "successful_simulations": simulations,
        "routes": route_results,
        "paired_route_comparisons": paired,
        "variables": variable_metadata,
        "event_sampling": deepcopy(model["event_sampling"]),
        "methodology": [
            "The existing patient forecast, patient-sales adapter and cash-flow engine calculate every sampled case.",
            "Shared route variables use the same draw in each iteration; shared_uniform variables use one common percentile and therefore perfect rank dependence.",
            "Independent variables use separate seeded streams only where the declared analytical rationale says so; every independent_of reference must resolve to a distinct declared variable.",
            "Each route event graph is validated and topologically ordered once before simulation; duplicate IDs, unknown parents, cycles and invalid probabilities are rejected before sampling.",
            "Each event is sampled once per iteration using a Bernoulli draw; the resulting 0/1 outcome is passed to the cash-flow engine to prevent double probability weighting.",
            "P10/P50/P90 use empirical nearest-rank quantiles; expected NPV is the arithmetic mean across successful simulation paths.",
            "Expected-NPV confidence intervals use a normal approximation to the sample mean; probability-positive intervals use the Wilson score interval.",
            "Input sensitivity uses Spearman rank association within the simulated design. It is descriptive, not causal, and shared dependent inputs can share explanatory variation.",
            "All outputs are conditional on the specified distributions, bounds, dependence assumptions and event model; they are not inferred from pessimistic/base/optimistic scenarios.",
            "Route feasibility, legal rights and expert approval are not decided by Monte Carlo; the caller must supply current approval and can_calculate_npv gates.",
        ],
        "runtime_seconds": perf_counter() - started,
    }

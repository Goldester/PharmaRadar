"""Evidence-labelled multi-year cash-flow engine for PharmaRadar.

Izvarino and a non-owning manufacturing partner are modelled separately.
Paired internal transfers appear only in the cash flow of their owner.
"""
from collections import defaultdict
from math import fsum, isfinite
import re


PERSPECTIVES = ("izvarino", "manufacturing_partner")
IZVARINO_ROUTES = ("own_development", "license_in", "rights_acquisition")
PARTNER_ROUTE = "contract_manufacturing"
STATUSES = {"verified", "estimate", "scenario", "missing"}
BASE_IZVARINO_CATEGORIES = {
    "clinical_development", "regulatory", "cmc", "technology_transfer_fee",
    "manufacturing_service", "commercialization", "sales_revenue", "product_cogs", "tax",
    "working_capital", "other",
}
ROUTE_CATEGORIES = {
    "own_development": BASE_IZVARINO_CATEGORIES,
    "license_in": BASE_IZVARINO_CATEGORIES | {
        "license_upfront", "license_milestone", "royalty",
    },
    "rights_acquisition": BASE_IZVARINO_CATEGORIES | {
        "rights_acquisition", "acquisition_milestone",
    },
}
PARTNER_CATEGORIES = {
    "technology_transfer", "technology_transfer_revenue", "capex",
    "materials", "labor", "utilities", "quality_release", "production_cogs",
    "manufacturing_revenue", "tax", "working_capital", "other",
}
INTERNAL_TRANSFER_PAIRS = {
    ("manufacturing_service", "manufacturing_revenue"),
    ("technology_transfer_fee", "technology_transfer_revenue"),
}
MAX_EVENTS = 16


def _integer(value, name, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name}: expected an integer in {minimum}..{maximum}")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: a non-empty string is required")
    return value.strip()


def _evidence(item, name, *, allow_missing=False, fraction=False, discount=False):
    if not isinstance(item, dict):
        raise ValueError(f"{name}: expected an evidence object")
    status, value = item.get("status"), item.get("value")
    if status not in STATUSES:
        raise ValueError(f"{name}: unsupported status; benchmarks cannot be used as model inputs")
    if status == "missing":
        if not allow_missing or value is not None or not item.get("missing_reason"):
            raise ValueError(f"{name}: missing values require null and missing_reason")
        return None
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name}: value must be a finite number")
    if fraction and not 0 <= value <= 1:
        raise ValueError(f"{name}: probability must be between 0 and 1")
    if discount and value <= -1:
        raise ValueError(f"{name}: discount rate must be greater than -100%")
    if not fraction and not discount and value < 0:
        raise ValueError(f"{name}: amount cannot be negative")
    if status in {"verified", "estimate"}:
        _text(item.get("source"), f"{name}.source")
        _text(item.get("method"), f"{name}.method")
    elif status == "scenario":
        _text(item.get("assumption"), f"{name}.assumption")
    return float(value)


def _condition(value, events, name):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{name}: expected null or an event condition object")
    event_id = _text(value.get("event_id"), f"{name}.event_id")
    outcome = value.get("outcome")
    if event_id not in events:
        raise ValueError(f"{name}: unknown event {event_id}")
    if outcome not in {"success", "failure"}:
        raise ValueError(f"{name}.outcome: expected success or failure")
    return {"event_id": event_id, "outcome": outcome}


def _validate_events(raw_events, horizon):
    if not isinstance(raw_events, list) or len(raw_events) > MAX_EVENTS:
        raise ValueError(f"events: expected a list of at most {MAX_EVENTS} events")
    events = {}
    for index, row in enumerate(raw_events):
        name = f"events[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{name}: expected an object")
        event_id = _text(row.get("id"), f"{name}.id")
        if event_id in events:
            raise ValueError(f"Duplicate event id: {event_id}")
        parent = row.get("parent_event_id")
        if parent is not None:
            parent = _text(parent, f"{name}.parent_event_id")
        year = _integer(row.get("year"), f"{name}.year", 0, horizon)
        probability = _evidence(
            row.get("conditional_probability"), f"{name}.conditional_probability",
            allow_missing=True, fraction=True,
        )
        events[event_id] = {
            "id": event_id, "parent_event_id": parent, "year": year,
            "conditional_probability": probability,
            "probability_evidence": row["conditional_probability"],
        }
    children = {event_id: [] for event_id in events}
    roots = []
    for event_id, event in events.items():
        parent = event["parent_event_id"]
        if parent is None:
            roots.append(event_id)
        else:
            if parent not in events:
                raise ValueError(f"Event {event_id}: unknown parent {parent}")
            if events[parent]["year"] > event["year"]:
                raise ValueError(f"Event {event_id}: cannot occur before its parent")
            children[parent].append(event_id)
    order, state = [], {}

    def visit(event_id):
        if state.get(event_id) == 1:
            raise ValueError("Event graph contains a cycle")
        if state.get(event_id) == 2:
            return
        state[event_id] = 1
        parent = events[event_id]["parent_event_id"]
        if parent is not None:
            visit(parent)
        state[event_id] = 2
        order.append(event_id)

    for event_id in events:
        visit(event_id)
    return events, children, roots, order


def _event_summaries(events, order):
    summary = {}
    for event_id in order:
        event = events[event_id]
        parent = event["parent_event_id"]
        attempt = 1.0 if parent is None else summary[parent]["success_probability"]
        probability = event["conditional_probability"]
        success = None if attempt is None or probability is None else attempt * probability
        failure = None if attempt is None or probability is None else attempt * (1 - probability)
        summary[event_id] = {
            "year": event["year"], "parent_event_id": parent,
            "conditional_probability": probability, "attempt_probability": attempt,
            "success_probability": success, "failure_probability": failure,
            "status": event["probability_evidence"]["status"],
            "evidence": event["probability_evidence"],
        }
    return summary


def _relevant_events(events, cash_flows):
    relevant = set()
    for flow in cash_flows:
        condition = flow["conditional_on"]
        if condition is None:
            continue
        event_id = condition["event_id"]
        while event_id is not None and event_id not in relevant:
            relevant.add(event_id)
            event_id = events[event_id]["parent_event_id"]
    return relevant


def _event_outcomes(events, children, roots):
    """Enumerate event paths; sibling events are independent conditional on parent success."""
    def node_outcomes(event_id):
        probability = events[event_id]["conditional_probability"]
        if probability is None:
            raise ValueError(f"Missing probability for relevant event {event_id}")
        outcomes = []
        if probability < 1:
            outcomes.append((1 - probability, frozenset(), frozenset({event_id})))
        if probability > 0:
            successful = [(probability, frozenset({event_id}), frozenset({event_id}))]
            for child in children[event_id]:
                child_outcomes = node_outcomes(child)
                combined = []
                for p_left, success_left, attempted_left in successful:
                    for p_right, success_right, attempted_right in child_outcomes:
                        weight = p_left * p_right
                        if weight > 0:
                            combined.append((
                                weight, success_left | success_right,
                                attempted_left | attempted_right,
                            ))
                successful = combined
            outcomes.extend(successful)
        return outcomes

    combined = [(1.0, frozenset(), frozenset())]
    for root in roots:
        next_states = []
        for p_left, success_left, attempted_left in combined:
            for p_right, success_right, attempted_right in node_outcomes(root):
                weight = p_left * p_right
                if weight > 0:
                    next_states.append((
                        weight, success_left | success_right,
                        attempted_left | attempted_right,
                    ))
        combined = next_states
    total = fsum(item[0] for item in combined)
    if not isfinite(total) or abs(total - 1) > 1e-8:
        raise ValueError("Event-path probabilities do not sum to 1")
    return combined


def _condition_matches(condition, successes, attempted):
    if condition is None:
        return True
    event_id = condition["event_id"]
    if event_id not in attempted:
        return False
    succeeded = event_id in successes
    return succeeded if condition["outcome"] == "success" else not succeeded


def _flow_probability(condition, summary):
    if condition is None:
        return 1.0
    item = summary[condition["event_id"]]
    key = "success_probability" if condition["outcome"] == "success" else "failure_probability"
    return item[key]


def _weighted_quantile(pairs, quantile):
    ordered = sorted((value, weight) for value, weight in pairs if weight > 0)
    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative + 1e-12 >= quantile:
            return value
    return ordered[-1][0] if ordered else None


def _peak_funding(cash_flows):
    balance, peak = 0.0, 0.0
    for flow in cash_flows:
        balance += flow
        peak = max(peak, -balance)
    return peak


def _payback(cash_flows):
    balance, had_deficit = 0.0, False
    for year, flow in enumerate(cash_flows):
        previous = balance
        balance += flow
        if balance < 0:
            had_deficit = True
        if had_deficit and previous < 0 <= balance and flow > 0:
            return (year - 1) + (-previous / flow)
    return None


def _npv(rate, cash_flows):
    return fsum(flow / ((1 + rate) ** year) for year, flow in enumerate(cash_flows))


def _irr(cash_flows):
    signs = [1 if value > 0 else -1 for value in cash_flows if value != 0]
    if not signs or signs[0] >= 0 or signs[-1] <= 0:
        return None, "IRR requires an initial net outflow followed by a net inflow"
    if sum(left != right for left, right in zip(signs, signs[1:])) != 1:
        return None, "IRR is not reported for non-conventional cash flows with multiple sign changes"
    low, high = -0.999999, 0.1
    low_value, high_value = _npv(low, cash_flows), _npv(high, cash_flows)
    while low_value * high_value > 0 and high < 1_000_000:
        high = high * 2 + 0.1
        high_value = _npv(high, cash_flows)
    if low_value * high_value > 0:
        return None, "No IRR root found in the supported search interval"
    for _ in range(180):
        middle = (low + high) / 2
        middle_value = _npv(middle, cash_flows)
        if abs(middle_value) < 1e-9:
            return middle, None
        if low_value * middle_value > 0:
            low, low_value = middle, middle_value
        else:
            high, high_value = middle, middle_value
    return (low + high) / 2, None


def _validate_model(data):
    if not isinstance(data, dict):
        raise ValueError("Cash-flow model must be an object")
    currency = _text(data.get("currency"), "currency")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("currency: use a three-letter ISO currency code")
    base_year = _integer(data.get("base_year"), "base_year", 1900, 2200)
    horizon = _integer(data.get("horizon_years"), "horizon_years", 1, 30)
    money_basis, discount_basis = data.get("money_basis"), data.get("discount_rate_basis")
    if money_basis not in {"nominal", "real"} or discount_basis not in {"nominal", "real"}:
        raise ValueError("money_basis and discount_rate_basis must be nominal or real")
    if money_basis != discount_basis:
        raise ValueError("Cash flows and discount rate must use the same nominal/real basis")
    tax_treatment = data.get("tax_treatment")
    if not isinstance(tax_treatment, dict):
        raise ValueError("tax_treatment must be declared separately for both perspectives")
    for perspective in PERSPECTIVES:
        if tax_treatment.get(perspective) not in {"pre_tax", "tax_cash_flows_included"}:
            raise ValueError(f"tax_treatment.{perspective}: invalid or missing")
    discount_raw = data.get("discount_rate")
    if not isinstance(discount_raw, dict):
        raise ValueError("discount_rate must contain a separate evidence value for each perspective")
    discount_rates = {
        perspective: _evidence(
            discount_raw.get(perspective), f"discount_rate.{perspective}",
            allow_missing=True, discount=True,
        )
        for perspective in PERSPECTIVES
    }
    routes = data.get("routes")
    if not isinstance(routes, dict):
        raise ValueError("routes must define Izvarino and optional manufacturing partner routes")
    izvarino_route = routes.get("izvarino")
    if izvarino_route not in IZVARINO_ROUTES:
        raise ValueError("routes.izvarino must be own_development, license_in or rights_acquisition")
    partner_route = routes.get("manufacturing_partner")
    if partner_route not in {None, PARTNER_ROUTE}:
        raise ValueError("routes.manufacturing_partner must be contract_manufacturing or null")
    events, children, roots, order = _validate_events(data.get("events", []), horizon)
    raw_flows = data.get("cash_flows")
    if not isinstance(raw_flows, list) or not raw_flows:
        raise ValueError("cash_flows must contain at least one explicitly owned cash-flow item")
    flows, flow_ids = [], set()
    for index, row in enumerate(raw_flows):
        name = f"cash_flows[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{name}: expected an object")
        flow_id = _text(row.get("id"), f"{name}.id")
        if flow_id in flow_ids:
            raise ValueError(f"Duplicate cash-flow id: {flow_id}")
        flow_ids.add(flow_id)
        owner = row.get("owner")
        if owner not in PERSPECTIVES:
            raise ValueError(f"{name}.owner: unsupported economic perspective")
        route = routes.get(owner)
        if owner == "manufacturing_partner" and route != PARTNER_ROUTE:
            raise ValueError(f"{name}: manufacturing partner route must be explicitly enabled")
        category = row.get("category")
        allowed = ROUTE_CATEGORIES[izvarino_route] if owner == "izvarino" else PARTNER_CATEGORIES
        if category not in allowed:
            raise ValueError(f"{name}.category: {category!r} is not allowed for {owner}/{route}")
        direction = row.get("direction")
        if direction not in {"inflow", "outflow"}:
            raise ValueError(f"{name}.direction: expected inflow or outflow")
        inflow_categories = {"sales_revenue", "manufacturing_revenue", "technology_transfer_revenue"}
        outflow_categories = {
            "clinical_development", "regulatory", "cmc", "technology_transfer_fee",
            "manufacturing_service", "product_cogs", "commercialization", "license_upfront",
            "license_milestone", "rights_acquisition", "acquisition_milestone",
            "royalty", "tax", "technology_transfer", "capex", "materials",
            "labor", "utilities", "quality_release", "production_cogs",
        }
        if category in inflow_categories and direction != "inflow":
            raise ValueError(f"{name}.direction: {category} must be an inflow")
        if category in outflow_categories and direction != "outflow":
            raise ValueError(f"{name}.direction: {category} must be an outflow")
        year = _integer(row.get("year"), f"{name}.year", 0, horizon)
        if row.get("currency") != currency:
            raise ValueError(f"{name}.currency: all amounts must use model currency {currency}; FX conversion is not implicit")
        amount = _evidence(row.get("amount"), f"{name}.amount", allow_missing=True)
        conditional_on = _condition(row.get("conditional_on"), events, f"{name}.conditional_on")
        if conditional_on and year < events[conditional_on["event_id"]]["year"]:
            raise ValueError(f"{name}: conditional cash flow cannot precede its event")
        internal = row.get("internal_transfer")
        if not isinstance(internal, bool):
            raise ValueError(f"{name}.internal_transfer: explicit boolean required")
        transaction_id = row.get("transaction_id")
        if internal:
            transaction_id = _text(transaction_id, f"{name}.transaction_id")
        elif transaction_id is not None:
            raise ValueError(f"{name}: transaction_id is only valid for an internal transfer")
        flows.append({
            "id": flow_id, "owner": owner, "category": category, "direction": direction,
            "year": year, "currency": currency, "amount": amount,
            "amount_evidence": row["amount"], "conditional_on": conditional_on,
            "internal_transfer": internal, "transaction_id": transaction_id,
        })
    for perspective in PERSPECTIVES:
        if tax_treatment[perspective] == "tax_cash_flows_included" and not any(
            flow["owner"] == perspective and flow["category"] == "tax" for flow in flows
        ):
            raise ValueError(f"tax_treatment.{perspective} requires an explicit tax cash-flow item")
    transfers = defaultdict(list)
    for flow in flows:
        if flow["internal_transfer"]:
            transfers[flow["transaction_id"]].append(flow)
    transfer_summary = []
    for transaction_id, pair in transfers.items():
        if len(pair) != 2:
            raise ValueError(f"Internal transfer {transaction_id} must have exactly two owner-side entries")
        by_owner = {flow["owner"]: flow for flow in pair}
        if set(by_owner) != set(PERSPECTIVES):
            raise ValueError(f"Internal transfer {transaction_id} must pair Izvarino and manufacturing partner")
        iz, partner = by_owner["izvarino"], by_owner["manufacturing_partner"]
        expected_pair = (iz["category"], partner["category"])
        if not (
            expected_pair in INTERNAL_TRANSFER_PAIRS
            and iz["direction"] == "outflow" and partner["direction"] == "inflow"
            and iz["year"] == partner["year"] and iz["currency"] == partner["currency"]
            and iz["amount"] == partner["amount"]
            and iz["amount_evidence"]["status"] == partner["amount_evidence"]["status"]
            and iz["conditional_on"] == partner["conditional_on"]
        ):
            raise ValueError(f"Internal transfer {transaction_id} has mismatched counterpart entries")
        transfer_summary.append({
            "transaction_id": transaction_id, "year": iz["year"],
            "amount": iz["amount"], "amount_evidence": iz["amount_evidence"],
            "currency": currency,
            "note": "Расход Изварино и выручка партнёра отражаются раздельно; в одной перспективе не суммируются.",
        })
    return {
        "currency": currency, "base_year": base_year, "horizon_years": horizon,
        "money_basis": money_basis, "discount_rate_basis": discount_basis,
        "tax_treatment": tax_treatment, "discount_rates": discount_rates,
        "discount_rate_evidence": discount_raw,
        "routes": {"izvarino": izvarino_route, "manufacturing_partner": partner_route},
        "events": events, "children": children, "roots": roots, "event_order": order,
        "cash_flows": flows, "internal_transfers": transfer_summary,
    }


def _perspective_result(model, perspective, event_summary):
    route = model["routes"][perspective]
    flows = [flow for flow in model["cash_flows"] if flow["owner"] == perspective]
    if route is None or not flows:
        return {
            "status": "not_modelled", "route": route,
            "missing_inputs": ["route and owned cash-flow schedule have not been supplied"],
            "expected_cash_flow_by_year": [], "metrics": {},
        }
    events = model["events"]
    relevant = _relevant_events(events, flows)
    missing = []
    rate = model["discount_rates"][perspective]
    if rate is None:
        missing.append(f"discount_rate.{perspective}")
    for flow in flows:
        if flow["amount"] is None:
            missing.append(f"cash_flows[{flow['id']}].amount")
    for event_id in sorted(relevant):
        if events[event_id]["conditional_probability"] is None:
            missing.append(f"events[{event_id}].conditional_probability")
    missing = sorted(set(missing))
    cashflow_incomplete = (
        any(flow["amount"] is None for flow in flows)
        or any(events[event_id]["conditional_probability"] is None for event_id in relevant)
    )
    horizon = model["horizon_years"]
    inflows, outflows = [0.0] * (horizon + 1), [0.0] * (horizon + 1)
    for flow in flows:
        amount = flow["amount"]
        probability = _flow_probability(flow["conditional_on"], event_summary)
        if amount is None or probability is None:
            continue
        target = inflows if flow["direction"] == "inflow" else outflows
        target[flow["year"]] += amount * probability
    schedule, cumulative, cumulative_discounted = [], 0.0, 0.0
    for year in range(horizon + 1):
        net = inflows[year] - outflows[year]
        cumulative += net
        factor = None if rate is None else (1 + rate) ** -year
        discounted = None if factor is None else net * factor
        if discounted is not None:
            cumulative_discounted += discounted
        schedule.append({
            "year_index": year, "calendar_year": model["base_year"] + year,
            "expected_inflows": inflows[year], "expected_outflows": outflows[year],
            "expected_net_cash_flow": net, "discount_factor": factor,
            "discounted_expected_net_cash_flow": discounted,
            "cumulative_expected_net_cash_flow": cumulative,
            "cumulative_discounted_expected_net_cash_flow": (
                None if rate is None else cumulative_discounted
            ),
            "known_components_only": cashflow_incomplete,
            "discounting_available": rate is not None,
        })
    metrics = {
        "expected_npv": None, "expected_inflows_pv": None, "expected_outflows_pv": None,
        "irr": None, "irr_note": None, "simple_payback_year": None,
        "discounted_payback_year": None, "peak_funding_expected": None,
        "probabilistic_model_specified": False, "npv_basis": None,
        "probability_positive_npv": None, "npv_p10": None, "npv_p50": None,
        "npv_p90": None, "peak_funding_p90": None, "scenario_count": None,
    }
    probabilistic_model_specified = bool(relevant) and all(
        events[event_id]["conditional_probability"] is not None for event_id in relevant
    )
    metrics["probabilistic_model_specified"] = probabilistic_model_specified
    metrics["npv_basis"] = (
        "probability_weighted_event_paths" if probabilistic_model_specified else
        "incomplete_probability_model" if relevant else "deterministic_cash_flows"
    )
    if missing:
        return {
            "status": "incomplete", "route": route, "missing_inputs": missing,
            "expected_cash_flow_by_year": schedule, "metrics": metrics,
        }
    relevant_events = {key: events[key] for key in relevant}
    relevant_children = {
        key: [child for child in model["children"][key] if child in relevant]
        for key in relevant
    }
    relevant_roots = [root for root in model["roots"] if root in relevant]
    scenario_npvs, scenario_funding, paths = [], [], []
    if probabilistic_model_specified:
        paths = _event_outcomes(relevant_events, relevant_children, relevant_roots)
        for probability, successes, attempted in paths:
            yearly = [0.0] * (horizon + 1)
            for flow in flows:
                if _condition_matches(flow["conditional_on"], successes, attempted):
                    sign = 1 if flow["direction"] == "inflow" else -1
                    yearly[flow["year"]] += sign * flow["amount"]
            scenario_npvs.append((_npv(rate, yearly), probability))
            scenario_funding.append((_peak_funding(yearly), probability))
    discounted_inflows = fsum(inflows[year] / ((1 + rate) ** year) for year in range(horizon + 1))
    discounted_outflows = fsum(outflows[year] / ((1 + rate) ** year) for year in range(horizon + 1))
    expected_net = [row["expected_net_cash_flow"] for row in schedule]
    discounted_net = [row["discounted_expected_net_cash_flow"] for row in schedule]
    expected_npv = (
        fsum(value * probability for value, probability in scenario_npvs)
        if probabilistic_model_specified else fsum(discounted_net)
    )
    irr, irr_note = _irr(expected_net)
    metrics = {
        "expected_npv": expected_npv,
        "expected_inflows_pv": discounted_inflows,
        "expected_outflows_pv": discounted_outflows,
        "irr": irr, "irr_note": irr_note,
        "simple_payback_year": _payback(expected_net),
        "discounted_payback_year": _payback(discounted_net),
        "peak_funding_expected": _peak_funding(expected_net),
        "probabilistic_model_specified": probabilistic_model_specified,
        "npv_basis": "probability_weighted_event_paths" if probabilistic_model_specified else "deterministic_cash_flows",
        "probability_positive_npv": (
            fsum(probability for value, probability in scenario_npvs if value > 0)
            if probabilistic_model_specified else None
        ),
        "npv_p10": _weighted_quantile(scenario_npvs, 0.10) if probabilistic_model_specified else None,
        "npv_p50": _weighted_quantile(scenario_npvs, 0.50) if probabilistic_model_specified else None,
        "npv_p90": _weighted_quantile(scenario_npvs, 0.90) if probabilistic_model_specified else None,
        "peak_funding_p90": _weighted_quantile(scenario_funding, 0.90) if probabilistic_model_specified else None,
        "scenario_count": len(paths) if probabilistic_model_specified else None,
    }
    return {
        "status": "complete", "route": route, "missing_inputs": [],
        "expected_cash_flow_by_year": schedule, "metrics": metrics,
    }


def calculate(data):
    """Validate and calculate Izvarino and manufacturing-partner cash economics."""
    model = _validate_model(data)
    event_summary = _event_summaries(model["events"], model["event_order"])
    return {
        "schema_version": "1.0",
        "metadata": {
            "currency": model["currency"], "base_year": model["base_year"],
            "horizon_years": model["horizon_years"], "money_basis": model["money_basis"],
            "discount_rate_basis": model["discount_rate_basis"],
            "tax_treatment": model["tax_treatment"],
            "discount_rates": model["discount_rates"],
            "discount_rate_evidence": model["discount_rate_evidence"],
        },
        "routes": model["routes"],
        "event_probabilities": event_summary,
        "internal_transfers": model["internal_transfers"],
        "cash_flow_ledger": [
            {
                "id": flow["id"], "owner": flow["owner"], "category": flow["category"],
                "year": flow["year"], "direction": flow["direction"],
                "amount_evidence": flow["amount_evidence"], "currency": flow["currency"],
                "conditional_on": flow["conditional_on"],
                "internal_transfer": flow["internal_transfer"],
                "transaction_id": flow["transaction_id"],
            }
            for flow in model["cash_flows"]
        ],
        "perspectives": {
            perspective: _perspective_result(model, perspective, event_summary)
            for perspective in PERSPECTIVES
        },
        "methodology": [
            "Year 0 is the valuation date; cash flows in year t are discounted by (1 + rate)^t.",
            "Root events are treated as independent; sibling events are conditionally independent given parent-event success.",
            "A cash flow conditioned on an event occurs only if that event is attempted and its stated outcome occurs.",
            "Expected NPV is probability-weighted only when every cash-flow-relevant event has an explicit conditional probability; otherwise NPV is deterministic or unavailable.",
            "P(NPV>0), NPV quantiles and P90 funding are emitted only for a complete relevant event-probability model.",
            "IRR is reported only for conventional expected cash flows with one sign change from outflow to inflow.",
            "Peak funding is the maximum cumulative deficit in expected cash flows; P90 is the 90th percentile of path-level peak deficits.",
            "Taxes are not calculated. Include explicit tax cash flows and select tax_cash_flows_included, or label the result pre_tax.",
            "All amounts use one currency and a consistent nominal or real basis. FX, inflation, price escalation and terminal value are not inferred.",
            "Industry benchmarks are not accepted as probabilities; an analyst must explicitly convert a benchmark into a sourced estimate or scenario.",
            "Izvarino and manufacturing-partner views use separate discount rates and tax treatment. Paired internal transfers are not added to a combined project NPV.",
        ],
    }

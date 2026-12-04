"""Reviewed per-presentation full-course economics; no ceiling-to-net conversion."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from math import isfinite
from .multi_pack import calculate as allocate
from .market_reference import concept
from .regimen_exposure import key, stamp, text

SCHEMA = "pharmaradar.commercial.sku_finance.v1"


def amount(item, unit, as_of):
    if not isinstance(item, dict) or item.get("unit") != unit:
        raise ValueError("Explicit economic evidence and matching unit required: " + unit)
    status = item.get("status")
    if status == "missing":
        if item.get("value") is not None or not str(item.get("missing_reason") or "").strip():
            raise ValueError("Missing economic value requires null and reason")
        return None
    if status not in {"estimate", "verified", "scenario"} or not stamp(item.get("source_date"), as_of):
        raise ValueError("Dated economic evidence or dated scenario required")
    if status == "scenario":
        text(item, "assumption")
    else:
        text(item, "source"); text(item, "method")
    raw = item.get("value")
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        raise ValueError("Invalid economic value")
    try:
        v = Decimal(str(raw))
    except InvalidOperation as exc:
        raise ValueError("Invalid economic value") from exc
    if not v.is_finite() or not 0 <= v <= Decimal("1e15") or v.as_tuple().exponent < -12:
        raise ValueError("Economic value outside supported range/precision")
    return v


def annual_rows(config, forecast, candidate, *, as_of):
    """Replay the reviewed allocation; price and cost inputs are independent of reference ceilings."""
    if not isinstance(config, dict) or config.get("schema") != SCHEMA or config.get("scope_confirmed") is not True:
        raise ValueError("Reviewed SKU scope and schema required")
    record = config.get("allocation_record")
    if not isinstance(record, dict) or record.get("kind") != "regimen_multi_pack" or record.get("basis") != "single_course":
        raise ValueError("Only explicit reviewed single-course allocation supported")
    identity = candidate.get("identity_resolution") or {}
    names = [candidate.get("label"), identity.get("russian_inn_candidate"), *identity.get("clinical_search_terms", [])]
    if (key(record.get("inn")) not in {key(n) for n in names if n}
            or record.get("territory") != "RU" or concept(record.get("indication")) != concept(candidate.get("indication"))
            or not record.get("population_id") or not isinstance(record.get("criteria"), dict)):
        raise ValueError("Allocation must match approved identity, indication and defined Russian population")
    if forecast.get("kind") not in {"acute", "one_time", "prevention"}:
        raise ValueError("SKU full-course adapter cannot extrapolate chronic/staged treatment months")
    if config.get("exposure_basis") != "full_treatment_courses" or config.get("course_completion_confirmed") is not True:
        raise ValueError("Explicit full-course dispensing assumption required")
    if config.get("population_id") != record["population_id"]:
        raise ValueError("Forecast population does not match reviewed allocation")
    allocation = allocate(record, as_of, config.get("reference_anchors") or [])
    chosen = allocation["allocation"]
    if config.get("approved_phase_allocations") != chosen["phase_allocations"]:
        raise ValueError("Replayed phase allocation changed or was not approved")
    quantities = {p["presentation_id"]:p["whole_packs"] for p in chosen["presentations"] if p["whole_packs"] > 0}
    terms = config.get("annual_terms")
    schedule = forecast.get("annual_schedule")
    if not isinstance(schedule, list) or not schedule or not isinstance(terms, list) or len(terms) != len(schedule):
        raise ValueError("One SKU terms schedule row per forecast year required")
    if config.get("currency") != "RUB" or config.get("cost_basis") != "izvarino_external_variable_cogs":
        raise ValueError("Explicit RUB external variable cost paid by Izvarino required")
    result = []
    with localcontext() as ctx:
        ctx.prec = 50
        for i,(y,t) in enumerate(zip(schedule,terms)):
            year = y.get("calendar_year")
            if (not isinstance(year,int) or isinstance(year,bool) or y.get("year_index") != i
                    or not isinstance(t,dict) or t.get("calendar_year") != year
                    or t.get("money_basis") != config.get("money_basis")):
                raise ValueError("SKU terms year/basis mismatch")
            data = t.get("presentations")
            if not isinstance(data,dict) or set(data) != set(quantities):
                raise ValueError("Terms must cover exactly the consumed presentation IDs")
            courses = y.get("treatment_courses")
            if courses is not None and (isinstance(courses,bool) or not isinstance(courses,(int,float)) or not isfinite(courses) or courses < 0):
                raise ValueError("Invalid forecast course volume")
            courses = Decimal(str(courses)) if courses is not None else None
            rows = []
            for ident, packs in quantities.items():
                term = data[ident]
                if not isinstance(term,dict) or term.get("price_basis") != "manufacturer_net" or term.get("cost_basis") != config["cost_basis"]:
                    raise ValueError("No registered ceiling, retail or unowned cost may enter SKU cash flow")
                price = amount(term.get("net_price_per_pack"), "RUB_per_pack_manufacturer_net", as_of)
                cost = amount(term.get("variable_cost_per_pack"), "RUB_per_pack_external_variable_cogs", as_of)
                units = courses*packs if courses is not None else None
                revenue = units*price if units is not None and price is not None else None
                cogs = units*cost if units is not None and cost is not None else None
                def numeric(x):
                    if x is None: return None
                    v=float(x)
                    if not isfinite(v): raise ValueError("Financial amount outside supported range")
                    return v
                rows.append(dict(presentation_id=ident, packs_per_course=packs, forecast_packs=numeric(units),
                    revenue=numeric(revenue), variable_cogs=numeric(cogs),
                    contribution=numeric(revenue-cogs) if revenue is not None and cogs is not None else None,
                    economic_evidence=deepcopy(term)))
            def total(field):
                return sum(r[field] for r in rows) if all(r[field] is not None for r in rows) else None
            result.append(dict(calendar_year=year, treatment_courses=numeric(courses), presentations=rows,
                revenue=total("revenue"), variable_cogs=total("variable_cogs"), contribution=total("contribution")))
    return dict(schema=SCHEMA, status="partial" if any(y["contribution"] is None for y in result) else "complete",
                allocation=allocation, annual_schedule=result, currency="RUB", money_basis=config.get("money_basis"),
                limitation="Conditional full-course sales and Izvarino external variable COGS only; no automatic fixed costs, tax, partner margin or net price from ceilings.")


def attach(model, sku, launch_id):
    """Map explicit SKU revenue and external COGS to the existing launch-conditioned ledger."""
    if (model.get("currency") != sku["currency"] or model.get("money_basis") != sku["money_basis"]
            or (model.get("routes") or {}).get("manufacturing_partner") is not None):
        raise ValueError("SKU external cost mode requires same currency/basis and no modelled manufacturing partner")
    flows = model.get("cash_flows")
    if not isinstance(flows,list) or any(f.get("category") in {"sales_revenue", "product_cogs", "manufacturing_service"} for f in flows):
        raise ValueError("Refusing duplicate sales, product COGS or manufacturing service")
    events = [e for e in model.get("events",[]) if e.get("id") == launch_id]
    base, horizon = model.get("base_year"), model.get("horizon_years")
    if not launch_id or len(events)!=1 or not isinstance(base,int) or not isinstance(horizon,int):
        raise ValueError("Explicit unique launch event and valuation horizon required")
    generated = []
    for y in sku["annual_schedule"]:
        year = y["calendar_year"]-base
        if not events[0]["year"] <= year <= horizon:
            raise ValueError("SKU year outside launch-conditioned horizon")
        for i,r in enumerate(y["presentations"]):
            for field,category,direction in (("revenue","sales_revenue","inflow"),("variable_cogs","product_cogs","outflow")):
                value = r[field]
                # Demand is a conditional forecast, never a verified actual sale.
                trace = dict(presentation_id=r["presentation_id"], packs_per_course=r["packs_per_course"],
                             forecast_packs=r["forecast_packs"], evidence=r["economic_evidence"])
                a = dict(value=value,status="scenario",assumption="Reviewed conditional forecast of full courses multiplied by exact SKU packs and independent unit economics",input_trace=trace) if value is not None else dict(value=None,status="missing",missing_reason="SKU volume or unit economics unresolved",input_trace=trace)
                generated.append(dict(id=f"sku_{year}_{i}_{field}",owner="izvarino",category=category,year=year,direction=direction,
                                      amount=a,currency=sku["currency"],conditional_on=dict(event_id=launch_id,outcome="success"),internal_transfer=False,transaction_id=None))
    result=deepcopy(model); result["cash_flows"]+=generated
    return result

"""Reviewed per-presentation full-course economics; no ceiling-to-net conversion."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from math import isfinite
from .multi_pack import calculate as allocate
from .market_reference import concept
from .regimen_exposure import key, stamp, text

SCHEMA = "pharmaradar.commercial.sku_finance.v1"
EXTERNAL = "izvarino_external_variable_cogs"
CONTRACT = "contract_manufacturing_per_pack"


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
    from .chronic_sku import BASIS as MONTHLY, volumes
    monthly = config.get("exposure_basis") == MONTHLY
    if monthly:
        ids, monthly_rows, plan = volumes(config, forecast, candidate, as_of)
        allocation, quantities = None, dict.fromkeys(ids)
    else:
        if "dispensing_plan" in config:
            raise ValueError("Full-course mode cannot ignore a monthly dispensing plan")
        monthly_rows, plan = None, None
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
    basis = config.get("cost_basis")
    if config.get("currency") != "RUB" or basis not in {EXTERNAL, CONTRACT} or config.get("money_basis") not in {"nominal", "real"}:
        raise ValueError("Explicit RUB cost ownership and money basis required")
    contract = basis == CONTRACT
    if contract and not all(config.get(k) is True for k in ("contract_terms_confirmed", "costs_nonoverlap_confirmed")):
        raise ValueError("Reviewed contract terms and nonoverlapping costs required")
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
            monthly_row = monthly_rows[i] if monthly else None
            courses = None if monthly else y.get("treatment_courses")
            if courses is not None and (isinstance(courses,bool) or not isinstance(courses,(int,float)) or not isfinite(courses) or courses < 0):
                raise ValueError("Invalid forecast course volume")
            courses = Decimal(str(courses)) if courses is not None else None
            rows = []
            for ident, packs in quantities.items():
                term = data[ident]
                if not isinstance(term,dict) or term.get("price_basis") != "manufacturer_net" or term.get("cost_basis") != config["cost_basis"]:
                    raise ValueError("No registered ceiling, retail or unowned cost may enter SKU cash flow")
                price = amount(term.get("net_price_per_pack"), "RUB_per_pack_manufacturer_net", as_of)
                partner_fields = ("manufacturing_fee_per_pack", "partner_variable_cost_per_pack", "izvarino_nonmanufacturing_cost_per_pack")
                if contract:
                    if "variable_cost_per_pack" in term:
                        raise ValueError("Contract mode forbids ambiguous legacy variable cost")
                    fee = amount(term.get(partner_fields[0]), "RUB_per_pack_contract_manufacturing_fee", as_of)
                    partner_cost = amount(term.get(partner_fields[1]), "RUB_per_pack_partner_variable_cogs", as_of)
                    cost = amount(term.get(partner_fields[2]), "RUB_per_pack_izvarino_nonmanufacturing_variable_cost", as_of)
                else:
                    if any(k in term for k in partner_fields):
                        raise ValueError("External cost mode cannot silently ignore contract terms")
                    cost = amount(term.get("variable_cost_per_pack"), "RUB_per_pack_external_variable_cogs", as_of)
                units = monthly_row["pack_volumes"][ident] if monthly else courses*packs if courses is not None else None
                def multiply(v):
                    return units*v if units is not None and v is not None else None
                revenue = multiply(price)
                cogs = multiply(cost)
                fee_total = multiply(fee) if contract else Decimal(0)
                partner_cogs = multiply(partner_cost) if contract else None
                def numeric(x):
                    if x is None: return None
                    v=float(x)
                    if not isfinite(v): raise ValueError("Financial amount outside supported range")
                    return v
                rows.append(dict(presentation_id=ident, packs_per_course=packs, forecast_packs=numeric(units),
                    revenue=numeric(revenue), variable_cogs=numeric(cogs),
                    contribution=numeric(revenue-cogs-fee_total) if all(v is not None for v in (revenue,cogs,fee_total)) else None,
                    economic_evidence=deepcopy(term)))
                if monthly:
                    rows[-1].update(dispensing_basis=MONTHLY, dispensing_trace=monthly_row["age_band_exposures"])
                if contract:
                    rows[-1].update(manufacturing_fee=numeric(fee_total), partner_variable_cogs=numeric(partner_cogs),
                        partner_contribution=numeric(fee_total-partner_cogs) if fee_total is not None and partner_cogs is not None else None)
            def total(field):
                return sum(r[field] for r in rows) if all(r[field] is not None for r in rows) else None
            result.append(dict(calendar_year=year, treatment_courses=numeric(courses), presentations=rows,
                revenue=total("revenue"), variable_cogs=total("variable_cogs"), contribution=total("contribution")))
            if monthly:
                result[-1].update({k:monthly_row[k] for k in ("patient_months", "treatment_starts", "active_patients_year_end", "age_band_exposures")})
            if contract:
                result[-1].update(manufacturing_fee=total("manufacturing_fee"), partner_variable_cogs=total("partner_variable_cogs"),
                                  partner_contribution=total("partner_contribution"))
    partial = any(y["contribution"] is None or (contract and y["partner_contribution"] is None) for y in result)
    return dict(schema=SCHEMA, status="partial" if partial else "complete", cost_basis=basis,
                allocation=allocation, dispensing_plan=plan, exposure_basis=config["exposure_basis"],
                annual_schedule=result, currency="RUB", money_basis=config.get("money_basis"),
                limitation="Conditional course or reviewed active-month sales and explicit variable costs; no automatic fixed costs, tax, or net price from ceilings.")


def attach(model, sku, launch_id):
    """Map SKU economics to owned flows; contract fees are paired internal transfers."""
    basis = sku.get("cost_basis")
    contract = basis == CONTRACT
    partner_route = (model.get("routes") or {}).get("manufacturing_partner")
    if (basis not in {EXTERNAL, CONTRACT} or model.get("currency") != sku["currency"] or model.get("money_basis") != sku["money_basis"]
            or partner_route != ("contract_manufacturing" if contract else None)):
        raise ValueError("SKU cost mode requires matching currency/basis and partner route")
    flows = model.get("cash_flows")
    duplicate = {"sales_revenue", "product_cogs", "manufacturing_service", "manufacturing_revenue", "production_cogs"}
    if contract:
        duplicate.update({"materials", "labor", "utilities", "quality_release"})
    if not isinstance(flows,list) or any(not isinstance(f,dict) or f.get("category") in duplicate for f in flows):
        raise ValueError("Refusing duplicate sales, service or variable production costs")
    events = [e for e in model.get("events",[]) if e.get("id") == launch_id]
    base, horizon = model.get("base_year"), model.get("horizon_years")
    if not launch_id or len(events)!=1 or any(isinstance(v,bool) or not isinstance(v,int) for v in (base,horizon,events[0].get("year"))):
        raise ValueError("Explicit unique launch event and valuation horizon required")
    launch = events[0]["year"]
    if not 1 <= horizon <= 30 or not 0 <= launch <= horizon or [y.get("calendar_year") for y in sku["annual_schedule"]] != list(range(base+launch,base+horizon+1)):
        raise ValueError("SKU forecast must cover every year from launch through valuation horizon")
    generated = []
    for y in sku["annual_schedule"]:
        year = y["calendar_year"]-base
        if not events[0]["year"] <= year <= horizon:
            raise ValueError("SKU year outside launch-conditioned horizon")
        for i,r in enumerate(y["presentations"]):
            entries = [("revenue","izvarino","sales_revenue","inflow",None),
                       ("variable_cogs","izvarino","product_cogs","outflow",None)]
            if contract:
                transaction = f"sku_fee_{year}_{i}"
                entries += [("manufacturing_fee","izvarino","manufacturing_service","outflow",transaction),
                            ("manufacturing_fee","manufacturing_partner","manufacturing_revenue","inflow",transaction),
                            ("partner_variable_cogs","manufacturing_partner","production_cogs","outflow",None)]
            for field,owner,category,direction,transaction in entries:
                value = r[field]
                # Demand is a conditional forecast, never a verified actual sale.
                trace = dict(presentation_id=r["presentation_id"], packs_per_course=r["packs_per_course"],
                             forecast_packs=r["forecast_packs"], evidence=r["economic_evidence"],
                             exposure_basis=sku.get("exposure_basis"), dispensing_trace=r.get("dispensing_trace"))
                a = dict(value=value,status="scenario",assumption="Reviewed conditional course or active-month SKU volume multiplied by independent unit economics",input_trace=trace) if value is not None else dict(value=None,status="missing",missing_reason="SKU volume or unit economics unresolved",input_trace=trace)
                generated.append(dict(id=f"sku_{year}_{i}_{owner}_{field}",owner=owner,category=category,year=year,direction=direction,
                                      amount=a,currency=sku["currency"],conditional_on=dict(event_id=launch_id,outcome="success"),
                                      internal_transfer=transaction is not None,transaction_id=transaction))
    result=deepcopy(model); result["cash_flows"]+=generated
    return result

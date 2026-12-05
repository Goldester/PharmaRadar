"""Machine-readable provenance and revenue-scenario contract for any molecule/indication.

This layer never promotes benchmarks or scenario assumptions to observed market
facts. It preserves nulls and scopes every input to the selected RU cohort.
"""
from decimal import Decimal, InvalidOperation

SCHEMA = "pharmaradar.commercial.universal_dossier_contract.v1"
STATUSES = ("verified", "benchmark", "estimate", "scenario", "missing")
ACTUAL_STATUSES = {"verified", "estimate"}
SCENARIO_NAMES = ("pessimistic", "base", "optimistic")

_STATUS_ALIASES = {
    "unknown": "missing", "not_found": "missing", "not_available": "missing",
    "source_unavailable": "missing", "not_installed": "missing",
    "no_scoped_market_inputs": "missing", "no_compatible_reference": "missing",
    "reference_only": "benchmark", "reference_regimen": "benchmark",
    "observed_context_only": "benchmark", "observed_not_net": "benchmark",
    "buyer_price_not_net": "benchmark", "historical_model_proxy": "benchmark",
    "historical_scenario_available": "benchmark", "accepted_reference": "benchmark",
    "scenario_only": "scenario", "estimate_range": "estimate",
    "derived_estimate": "estimate", "conditional_estimate": "estimate",
    "scoped_estimate": "estimate", "published_model_estimate": "benchmark",
    "historical_model_estimate": "benchmark", "historical_scoped_estimate": "benchmark",
}


def _decimal(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _date_precision(value):
    if isinstance(value, (list, tuple)):
        return "multiple" if value else None
    if not isinstance(value, str):
        return None
    if len(value) == 4 and value.isdigit():
        return "year"
    if len(value) == 7 and value[4:5] == "-":
        return "month"
    if len(value) == 10 and value[4:5] == "-" and value[7:8] == "-":
        return "day"
    return None


def normalize_status(status, value=None):
    if status in STATUSES:
        return status
    if status in _STATUS_ALIASES:
        return _STATUS_ALIASES[status]
    return "estimate" if value is not None else "missing"


def evidence_fact(*, value=None, unit, status=None, country=None, date=None,
                  source=None, method=None, assumption=None, reason=None,
                  low=None, high=None):
    """Return one provenance-complete fact; missing facts always retain null."""
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("Evidence fact requires a unit")
    status = normalize_status(status, value)
    if status == "missing":
        return {
            "value": None, "unit": unit, "status": "missing", "country": country,
            "date": date, "date_precision": _date_precision(date), "source": None,
            "method": None, "assumption": None,
            "reason": reason or "No compatible source-backed value is available.",
        }
    if status in {"verified", "benchmark", "estimate"} and (source is None or not method):
        return {
            "value": None, "unit": unit, "status": "missing", "country": country,
            "date": date, "date_precision": _date_precision(date), "source": None,
            "method": None, "assumption": None,
            "reason": reason or "Value lacks a source receipt or reproducible method.",
        }
    if status == "scenario" and not assumption:
        raise ValueError("Scenario facts require an explicit assumption")
    if value is None and (low is None or high is None):
        return {
            "value": None, "unit": unit, "status": "missing", "country": country,
            "date": date, "date_precision": _date_precision(date), "source": None,
            "method": None, "assumption": None,
            "reason": reason or "A scalar value is unavailable; preserve null.",
        }
    return {
        "value": value, "unit": unit, "status": status, "country": country,
        "date": date, "date_precision": _date_precision(date), "source": source,
        "method": method, "assumption": assumption, "reason": reason,
        **({"low": low, "high": high} if low is not None and high is not None else {}),
    }


def _fact_from(raw, *, unit, country, date, missing_reason):
    if not isinstance(raw, dict):
        return evidence_fact(unit=unit, country=country, date=date, reason=missing_reason)
    status = normalize_status(raw.get("status"), raw.get("value"))
    if raw.get("applicability") == "reference_regimen_only":
        status = "benchmark"
    source = raw.get("source") or raw.get("steps")
    method = raw.get("method") or raw.get("formula")
    source_date = raw.get("source_date") or raw.get("observation_date") or date
    reason = raw.get("missing_reason") or raw.get("reason") or missing_reason
    return evidence_fact(
        value=raw.get("value"), unit=unit, status=status,
        country=raw.get("country") or raw.get("territory") or country,
        date=source_date, source=source, method=method,
        reason=reason, low=raw.get("low"), high=raw.get("high"),
    )


def _matches_reference_scope(reference, scope):
    if not isinstance(reference, dict):
        return False
    if reference.get("indication") != scope.get("indication"):
        return False
    if reference.get("territory") not in (None, scope.get("territory", "RU")):
        return False
    if reference.get("related_dossier_anchor_nct") not in (None, scope.get("anchor_nct")):
        return False
    terms = {str(x).casefold() for x in scope.get("inn_terms", [])}
    if reference.get("inn") and str(reference["inn"]).casefold() not in terms:
        return False
    return True


def _first_missing(fields):
    order = (
        ("eligible_patients", "eligible_population",
         "A current, dated RU drug-specific eligible cohort count or a compatible denominator chain.",
         "Supply a national denominator and sequential source-backed clinical filters; do not use trial enrollment."),
        ("access_fraction", "access",
         "A measured eligible-to-accessible transition for the same RU population.",
         "Add a dated access observation with explicit denominator and numerator population IDs."),
        ("share_fraction", "prescribing_share",
         "A measured accessible-to-treated transition for the same indication and period.",
         "Add a dated prescribing-share observation with an explicit accessible denominator."),
        ("packs_per_treated_patient_year", "therapy_volume",
         "A cohort-applicable regimen and exact presentation/pack coefficient.",
         "Verify the target regimen, presentation, pack size and 52-week exposure basis."),
        ("manufacturer_net_rub_per_pack", "manufacturer_net_price",
         "A dated manufacturer net price for the exact presentation and regimen.",
         "Obtain manufacturer net realization; do not substitute a ceiling or buyer price."),
    )
    for field, stage, required, action in order:
        item = fields[field]
        if item.get("status") not in ACTUAL_STATUSES or item.get("value") is None:
            reason = item.get("reason") or "No admissible scalar value."
            if item.get("low") is not None and item.get("high") is not None:
                reason = "Only a range is available; a point value is not selected."
            return {"field": field, "stage": stage, "reason": reason,
                    "required_evidence": required, "next_action": action,
                    "country": item.get("country"), "date": item.get("date"),
                    "source": item.get("source"), "method": item.get("method")}
    return None


def _scenario_series(actual, *, default_values, multipliers=(Decimal("0.8"), Decimal("1"), Decimal("1.2"))):
    if actual.get("status") in ACTUAL_STATUSES and actual.get("value") is not None:
        base = _decimal(actual["value"])
        if base is not None:
            values = [base * x for x in multipliers]
            if actual.get("unit", "").startswith("fraction"):
                values = [max(Decimal(0), min(Decimal(1), x)) for x in values]
            return values, "Sensitivity around a source-backed estimate (−20% / base / +20%)."
    return [_decimal(x) for x in default_values], "Illustrative scenario assumptions; no measured RU observation."


def build_revenue_contract(cohort, funnel, price_anchors=()):
    """Build fact/scenario contract without mixing molecules, indications or cohorts."""
    cohort = cohort if isinstance(cohort, dict) else {}
    funnel = funnel if isinstance(funnel, dict) else {}
    scope = cohort.get("scope") or {}
    indication = scope.get("indication")
    country = scope.get("territory") or "RU"
    period = str(scope.get("period")) if scope.get("period") is not None else None
    actual = funnel.get("actual") or {}
    actual_inputs = actual.get("inputs") or {}
    market = funnel.get("scoped_market_funnel") or {}
    market_inputs = market.get("inputs") or {}

    eligible_raw = cohort.get("eligible_estimate")
    if not isinstance(eligible_raw, dict):
        eligible_raw = cohort.get("eligible_patients")
    eligible = _fact_from(
        eligible_raw, unit="patients_RU", country=country, date=period,
        missing_reason=cohort.get("first_missing") or "No current RU eligible cohort count.",
    )
    access_raw = market_inputs.get("access_fraction") or actual_inputs.get("access_fraction")
    share_raw = market_inputs.get("share_fraction") or actual_inputs.get("share_fraction")
    pack_raw = market_inputs.get("packs_per_exposure") or actual_inputs.get("packs_per_treated_patient_year")
    net_raw = market_inputs.get("net_rub_per_pack")

    access = _fact_from(access_raw, unit="fraction_of_eligible", country=country, date=period,
                        missing_reason="No measured eligible-to-accessible transition.")
    share = _fact_from(share_raw, unit="fraction_of_accessible", country=country, date=period,
                       missing_reason="No measured accessible-to-treated transition.")
    pack = _fact_from(pack_raw, unit="pack_equivalents_per_patient_52_weeks", country=country, date=period,
                      missing_reason="No cohort-applicable pack coefficient.")

    reference_scope = (pack_raw or {}).get("reference_scope") if isinstance(pack_raw, dict) else None
    if (reference_scope is None and isinstance(pack_raw, dict)
            and pack_raw is actual_inputs.get("packs_per_treated_patient_year")):
        reference_scope = actual.get("reference_scope")
    if reference_scope and not _matches_reference_scope(reference_scope, scope):
        pack = evidence_fact(unit="pack_equivalents_per_patient_52_weeks", country=country, date=period,
                             reason="Regimen reference belongs to a different molecule, indication or NCT scope.")
        reference_scope = None

    if market.get("basis") not in (None, "52_week_equivalents"):
        pack = evidence_fact(unit="pack_equivalents_per_patient_52_weeks", country=country, date=period,
                             reason="Demand basis is not a 52-week patient-year; annual pack conversion is not supported.")
        reference_scope = None

    net_price = _fact_from(net_raw, unit="RUB_per_pack_manufacturer_net", country=country, date=period,
                           missing_reason="No verified manufacturer net price for the exact presentation.")

    terms = {str(x).casefold() for x in scope.get("inn_terms", [])}
    price_anchor = None
    if reference_scope:
        for anchor in price_anchors or []:
            if (isinstance(anchor, dict) and anchor.get("role") == "target"
                    and str(anchor.get("inn", "")).casefold() in terms
                    and anchor.get("presentation") == reference_scope.get("presentation")
                    and anchor.get("registry_id") == reference_scope.get("price_registry_id")):
                price_anchor = anchor
                break
    price_benchmark = evidence_fact(
        value=(price_anchor or {}).get("value_rub"),
        unit="RUB_per_registered_pack_ex_vat",
        status="benchmark" if price_anchor else "missing",
        country=country, date=(price_anchor or {}).get("source_date"),
        source=(price_anchor or {}).get("source"),
        method=(price_anchor or {}).get("method") or
               ("Registered ceiling ex VAT; benchmark only, never manufacturer net." if price_anchor else None),
        reason="No exact target registered-pack ceiling matching the selected regimen." if not price_anchor else None,
    )

    actual_fields = {
        "eligible_patients": eligible,
        "access_fraction": access,
        "share_fraction": share,
        "packs_per_treated_patient_year": pack,
        "manufacturer_net_rub_per_pack": net_price,
    }
    missing = _first_missing(actual_fields)
    actual_revenue_value = None
    actual_sources = []
    actual_methods = []
    if missing is None:
        values = [_decimal(actual_fields[k]["value"]) for k in (
            "eligible_patients", "access_fraction", "share_fraction",
            "packs_per_treated_patient_year", "manufacturer_net_rub_per_pack")]
        if all(v is not None for v in values):
            result = Decimal(1)
            for value in values:
                result *= value
            actual_revenue_value = float(result)
            for item in actual_fields.values():
                actual_sources.append(item["source"])
                actual_methods.append(item["method"])
    actual_status = ("verified" if all(x["status"] == "verified" for x in actual_fields.values())
                     else "estimate")
    actual_revenue = evidence_fact(
        value=actual_revenue_value, unit="RUB_per_52_week_equivalent_year",
        status=actual_status if actual_revenue_value is not None else "missing",
        country=country, date=period, source=actual_sources if actual_revenue_value is not None else None,
        method="Eligible patients × access × prescribing share × 52-week pack equivalents × manufacturer net price."
               if actual_revenue_value is not None else None,
        reason="Actual revenue remains null until every required RU cohort and manufacturer-net input is source-backed.",
    )

    access_values, access_basis = _scenario_series(
        access, default_values=(0.25, 0.50, 0.75))
    share_values, share_basis = _scenario_series(
        share, default_values=(0.10, 0.20, 0.30))
    pack_value = _decimal(pack.get("value")) if pack.get("status") in {"verified", "estimate", "benchmark"} else None
    if net_price.get("status") in ACTUAL_STATUSES and _decimal(net_price.get("value")) is not None:
        price_values = [_decimal(net_price["value"])] * 3
        price_basis = "Hold the source-backed manufacturer net price constant across scenarios."
        price_source = net_price.get("source")
    elif price_benchmark.get("status") == "benchmark" and _decimal(price_benchmark.get("value")) is not None:
        ceiling = _decimal(price_benchmark["value"])
        price_values = [ceiling * Decimal("0.5"), ceiling * Decimal("0.7"), ceiling * Decimal("0.9")]
        price_basis = "Hypothetical net realization at 50% / 70% / 90% of the exact registered ceiling ex VAT; not observed net."
        price_source = price_benchmark.get("source")
    else:
        price_values = [None, None, None]
        price_basis = "No exact target pack price benchmark or manufacturer net observation."
        price_source = None

    if eligible.get("status") in ACTUAL_STATUSES and eligible.get("value") is not None:
        eligible_values = [_decimal(eligible["value"])] * 3
        eligible_basis = "Hold the source-defined eligible RU cohort estimate constant."
    elif eligible.get("status") == "estimate" and eligible.get("low") is not None and eligible.get("high") is not None:
        eligible_values = [_decimal(eligible["low"]), None, _decimal(eligible["high"])]
        eligible_basis = "Pessimistic uses the lower cohort bound; optimistic uses the upper bound; base remains null because no scalar was selected."
    else:
        eligible_values = [None, None, None]
        eligible_basis = "No source-defined current RU eligible cohort count or compatible estimate range."

    scenarios = []
    for i, name in enumerate(SCENARIO_NAMES):
        ev = eligible_values[i]
        av = access_values[i]
        sv = share_values[i]
        pv = price_values[i]
        blocked = []
        for field, value in (("eligible_patients", ev), ("access_fraction", av),
                             ("share_fraction", sv), ("packs_per_treated_patient_year", pack_value),
                             ("net_rub_per_pack", pv)):
            if value is None:
                blocked.append(field)
        inputs = {
            "eligible_patients": evidence_fact(
                value=float(ev) if ev is not None else None, unit="patients_RU",
                status=eligible.get("status") if ev is not None else "missing",
                country=country, date=eligible.get("date"), source=eligible.get("source"),
                method=eligible.get("method"), low=eligible.get("low"), high=eligible.get("high"),
                reason=eligible.get("reason") or eligible_basis),
            "access_fraction": evidence_fact(
                value=float(av) if av is not None else None, unit="fraction_of_eligible",
                status="scenario" if av is not None else "missing", country=country, date=period,
                source=access.get("source") if access.get("status") in ACTUAL_STATUSES else None,
                method="Scenario sensitivity around measured access or explicit default assumption.",
                assumption=access_basis if av is not None else None,
                reason=access_basis),
            "share_fraction": evidence_fact(
                value=float(sv) if sv is not None else None, unit="fraction_of_accessible",
                status="scenario" if sv is not None else "missing", country=country, date=period,
                source=share.get("source") if share.get("status") in ACTUAL_STATUSES else None,
                method="Scenario sensitivity around measured share or explicit default assumption.",
                assumption=share_basis if sv is not None else None,
                reason=share_basis),
            "packs_per_treated_patient_year": evidence_fact(
                value=float(pack_value) if pack_value is not None else None,
                unit="pack_equivalents_per_patient_52_weeks",
                status="scenario" if pack_value is not None else "missing", country=country,
                date=pack.get("date"), source=pack.get("source"),
                method="Hold the exact scoped regimen/pack coefficient constant for sensitivity.",
                assumption="Reference or measured coefficient used for scenarios only." if pack_value is not None else None,
                reason=pack.get("reason")),
            "net_rub_per_pack": evidence_fact(
                value=float(pv) if pv is not None else None,
                unit="RUB_per_pack_manufacturer_net",
                status="scenario" if pv is not None else "missing", country=country,
                date=net_price.get("date") if net_price.get("status") in ACTUAL_STATUSES else price_benchmark.get("date"),
                source=price_source, method="Scenario price input; never an observed manufacturer net unless explicitly stated.",
                assumption=price_basis if pv is not None else None, reason=price_basis),
        }
        revenue_value = None
        if not blocked:
            product = Decimal(1)
            for value in (ev, av, sv, pack_value, pv):
                product *= value
            revenue_value = float(product)
        revenue = evidence_fact(
            value=revenue_value, unit="RUB_per_52_week_equivalent_year",
            status="scenario" if revenue_value is not None else "missing",
            country=country, date=period,
            source=[eligible.get("source"), pack.get("source"), price_source] if revenue_value is not None else None,
            method="Eligible RU cohort × scenario access × scenario prescribing share × 52-week pack equivalents × scenario net price."
                   if revenue_value is not None else None,
            assumption="Illustrative full-year-equivalent scenario; not a launch-year forecast or actual sales."
                       if revenue_value is not None else None,
            reason="Missing scenario inputs: " + ", ".join(blocked) if blocked else None,
        )
        scenarios.append({
            "scenario_id": name, "inputs": inputs, "manufacturer_revenue": revenue,
            "blocked_by": blocked, "first_blocked_stage": blocked[0] if blocked else None,
            "assumptions": {"eligible_population": eligible_basis, "access": access_basis,
                            "prescribing_share": share_basis, "price": price_basis},
            "usable_in_financial_model": False,
        })

    scenario_count = sum(x["manufacturer_revenue"]["value"] is not None for x in scenarios)
    return {
        "schema": SCHEMA, "scope": scope,
        "status": "scenario_ready" if scenario_count == 3 else "partial_scenarios" if scenario_count else "partial",
        "actual_estimate": {**actual_fields, "annual_manufacturer_revenue": actual_revenue},
        "benchmarks": {"registered_ceiling": price_benchmark},
        "scenario_assumptions": {
            "scenario_order": list(SCENARIO_NAMES),
            "access_basis": access_basis, "share_basis": share_basis,
            "price_basis": price_basis, "eligible_population_basis": eligible_basis,
        },
        "revenue_scenarios": scenarios,
        "first_missing_link": missing,
        "usable_in_financial_model": False,
        "limitation": "Preliminary RU full-year-equivalent arithmetic only; scenarios are not observed sales or a staggered launch forecast.",
    }

"""Unapproved, indication-scoped market research and exposure arithmetic.
Never writes approval inputs or calls the discounted cash-flow engines.
"""
from decimal import Decimal, InvalidOperation
import re

from .market import number
from .cohort_estimate import build_cohort_estimate
from .indication_funnel import (build_indication_funnel, apply_cohort_estimate,
                                scoped_market_funnel, foreign_price_references)
from .source_market_evidence import build_market_evidence
from .therapeutic_alternatives import GUIDELINES
from .market_reference import (reference_costs, cost_ranges, commercial_sensitivity,
                               population_bases, trial_course)

SCHEMA = "pharmaradar.commercial.preliminary_potential.v1"
KEYS = ("eligible_patients", "access_fraction", "share_fraction",
        "packs_per_treated_patient_year", "net_rub_per_pack")
METRICS = {"annual_incidence", "prevalence", "eligible_fraction",
           "treatment_access", "treatment_duration"}

# Small dated manual index. These are disease observations, not eligible cohorts.
CONTEXT = {
    "pulmonary arterial hypertension": [
        {"value": 1105, "unit": "registry_participants", "metric": "PAH_and_CTEPH_combined",
         "period": "2012-01-01/2019-01-01", "source_date": "2020",
         "url": "https://pubmed.ncbi.nlm.nih.gov/32626754/",
         "method": "Published registry sample in 15 expert centres, 52 regions; combines PAH and CTEPH.",
         "limitation": "Not PAH alone, national prevalence, current or eligible patients."}],
    "atopic dermatitis": [
        {"value": 129.2, "unit": "cases_per_100000_adults", "metric": "disease_prevalence",
         "period": "2021", "source_date": "2022",
         "url": "https://vestnikdv.ru/jour/article/view/1337/ru_RU",
         "method": "Russian dermatovenereology service report; adult recorded prevalence.",
         "limitation": "Recorded disease prevalence, not systemic-treatment eligibility."},
        {"value": 1436.3, "unit": "cases_per_100000_age_0_14", "metric": "disease_prevalence",
         "period": "2022", "source_date": "2024-06-27",
         "url": "https://base.garant.ru/410443713/",
         "method": "Disease prevalence reported in Russian guideline, age 0–14.",
         "limitation": "Not adult prevalence or systemic-treatment eligibility."},
        {"value": 1052.1, "unit": "cases_per_100000_age_15_17", "metric": "disease_prevalence",
         "period": "2022", "source_date": "2024-06-27",
         "url": "https://base.garant.ru/410443713/",
         "method": "Disease prevalence reported in Russian guideline, age 15–17.",
         "limitation": "Not adult prevalence or systemic-treatment eligibility."}]
}

def exposure(inputs):
    """Full-year equivalent exposure, not staggered launch-year forecast.
    Reuse market input validation, and calculate each reachable stage separately.
    """
    v = {k: number(inputs, k, fraction=k in {"access_fraction", "share_fraction"},
                   positive=k == "packs_per_treated_patient_year") for k in KEYS}
    def product(*values):
        if any(x is None for x in values):
            return None
        result = Decimal(1)
        for value in values:
            result *= Decimal(str(value))
        return float(result)
    eligible, access, share, packs, price = (v[k] for k in KEYS)
    reachable = product(eligible, access)
    treated = product(reachable, share)
    units = product(treated, packs)
    return {"eligible_patients": eligible, "accessible_patients": reachable,
            "treated_patient_year_equivalents": treated, "packs": units,
            "revenue_rub": product(units, price),
            "rub_per_treated_patient_year": product(packs, price),
            "missing": [k for k in KEYS if v[k] is None],
            "status": "scenario_only" if all(v[k] is not None for k in KEYS) else "partial",
            "basis": "Full-year equivalent exposure; no launch timing, attrition or repeat-course model."}

def _key(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())

def condition_priority(group):
    """Prioritize specific source-backed scopes without combining conditions.
    An index match or title mention is a search heuristic, not approval.
    """
    key = _key(group["condition"])
    indexed = any(key in {name, *entry["aliases"]} for name, entry in GUIDELINES.items())
    title_matches = sum(bool(re.search(r"(?<!\w)" + re.escape(key) + r"(?!\w)",
                                      _key(t.get("title")))) for t in group["trials"])
    broad = key in {"hepatitis b", "pharmacokinetic study", "healthy volunteer", "vascular diseases", "respiratory tract disease", "respiratory tract diseases",
                    "cardiovascular diseases", "lung diseases", "hypertension", "connective tissue diseases",
                    "healthy", "healthy volunteers", "healthy subjects"}
    return (not broad, indexed, bool(title_matches), title_matches, len(group["trials"]))


def coverage_summary(rows, deferred):
    cards = []
    for row in rows:
        p = row["preliminary_potential"]
        direct = sum(x.get("triage_priority") == "direct_text_signal"
                     for x in p["epidemiology_candidates"])
        cohort = p.get("cohort_estimate") or {}
        cards.append({"scope": p["scope"], "status": p["status"],
                      "source_error": row.get("error"),
                      "context_observations": len(p["population_context"]),
                      "direct_epidemiology_signals": direct,
                      "price_anchors": len(p["price_anchors"]),
                      "price_match_candidates": len(p.get("price_match_candidates", [])),
                      "official_disease_denominators": len(cohort.get("disease_denominators", [])),
                      "matched_icd_codes": cohort.get("matched_icd_codes", []),
                      "clinical_filter_status": (cohort.get("clinical_filter_assessment") or {}).get("status"),
                      "reference_maintenance_cases": len(p["sensitivity"]["reference_maintenance"]),
                      "reference_cost_ranges": len(p["sensitivity"].get("reference_cost_ranges", [])),
                      "population_bases": len(p.get("population_bases", []))})
    cards.sort(key=lambda x: (x["source_error"] is None, x["reference_maintenance_cases"],
                             bool(x["reference_cost_ranges"]),
                             bool(x["price_anchors"]), bool(x["context_observations"]),
                             bool(x["direct_epidemiology_signals"])), reverse=True)
    return {"status": "available" if cards else "no_indication_assessment",
            "ordered_by": "reference maintenance, reference costs, price, context, direct text signals; not a commercial score",
            "cards": cards, "deferred_indications": [x["condition"] for x in deferred],
            "deferred_details": [{"condition": x["condition"], "reason": x.get("defer_reason", "bounded_search"),
                                  "representative": x.get("representative")} for x in deferred],
            "warning": "Source coverage is not confidence, eligibility or expected revenue. Never sum patients."}


def price_match_candidates(item, role):
    """Expose exact-registration candidates, including inactive or presentation-mismatched rows."""
    result = item.get("result") or {}
    candidates = []
    for link in result.get("price_rows_matched_to_grls") or []:
        price, grls = link.get("price") or {}, link.get("grls_match") or {}
        receipt = price.get("source") or {}
        if (_key(price.get("inn")) != _key(item.get("query"))
                or _key(grls.get("inn")) != _key(item.get("query"))
                or not grls.get("registration") or not price.get("registration")
                or re.sub(r"\W+", "", str(price.get("registration")).upper())
                   != re.sub(r"\W+", "", str(grls.get("registration")).upper())):
            continue
        try:
            value = Decimal(str(price.get("ceiling_rub_ex_vat")))
        except (InvalidOperation, ValueError):
            value = None
        presentation_match = link.get("presentation_match") or "not_established"
        exact = (presentation_match == "exact_text" and bool(price.get("active_marker"))
                 and bool(price.get("presentation")) and value is not None and value.is_finite() and value > 0
                 and receipt.get("url") and receipt.get("retrieved_at") and receipt.get("sha256"))
        reason = ("Exact INN, registration and presentation-text match; active registered ceiling."
                  if exact else
                  "Presentation text is not an exact GRLS match; do not use as a price anchor."
                  if presentation_match != "exact_text" else
                  "Price row is inactive or its source receipt/value is incomplete.")
        candidates.append({
            "inn": item.get("query"), "role": role, "registration": grls.get("registration"),
            "registry_id": price.get("registry_id"), "presentation": price.get("presentation"),
            "presentation_match": presentation_match, "active_marker": bool(price.get("active_marker")),
            "value": str(value) if value is not None and value.is_finite() and value > 0 else None,
            "value_rub": str(value) if value is not None and value.is_finite() and value > 0 else None,
            "price_type": "registered_ceiling_ex_vat",
            "unit": "RUB_per_registered_pack_ex_vat", "territory": "RU",
            "period": price.get("effective_raw"), "source": receipt or None,
            "method": "Exact registration-number join to GRLS; presentation match checked separately; ceiling excluding VAT is not manufacturer net.",
            "status": "benchmark" if exact else "candidate",
            "reason": reason, "usable_as_manufacturer_net": False,
        })
    return candidates


def price_anchors(item, role):
    """Only exact GRLS-linked active ceilings with an exact presentation match."""
    result = item.get("result") or {}
    anchors = []
    for link in result.get("price_rows_matched_to_grls") or []:
        price, grls = link.get("price") or {}, link.get("grls_match") or {}
        receipt = price.get("source") or {}
        if (not price.get("active_marker") or not price.get("presentation")
                or not price.get("effective_raw") or not price.get("registry_id")
                or not receipt.get("url") or not receipt.get("retrieved_at")
                or not receipt.get("sha256") or not grls.get("registration")
                or link.get("presentation_match") not in (None, "exact_text")
                or not price.get("registration")
                or re.sub(r"\W+", "", str(price.get("registration")).upper())
                   != re.sub(r"\W+", "", str(grls.get("registration")).upper())
                or _key(price.get("inn")) != _key(item.get("query"))
                or _key(grls.get("inn")) != _key(item.get("query"))):
            continue
        try:
            value = Decimal(str(price.get("ceiling_rub_ex_vat")))
        except (InvalidOperation, ValueError):
            continue
        if not value.is_finite() or value <= 0:
            continue
        anchors.append({"inn": item["query"], "role": role,
            "kind": "registered_ceiling", "status": "observed_not_net",
            "value_rub": str(value), "unit": "one_registered_pack",
            "presentation": price["presentation"], "registration": grls["registration"],
            "presentation_match": link.get("presentation_match") or "not_established",
            "registry_id": price["registry_id"], "source": receipt,
            "source_date": price["effective_raw"], "registry_url": price.get("registry_url"),
            "method": "Exact INN and registration match; active marker as observed; no VAT.",
            "cost_per_100_same_packs_rub": str(value * 100),
            "usable_as_target_net_price": False})
    return anchors

def _reference_maintenance(indication, anchors):
    """Dated, explicitly bounded reference regimen, never assigned to trial participants."""
    if _key(indication) != "atopic dermatitis":
        return []
    rows = []
    for anchor in anchors:
        p = anchor["presentation"].lower().replace(",", ".").replace("ё", "е")
        if (anchor["role"] != "target" or _key(anchor["inn"]) != "дупилумаб"
                or not re.search(r"150\s*мг\s*/\s*мл", p)
                or not re.search(r"(?<![\d.])2(?:\.0+)?\s*мл", p)
                or not re.search(r"шприц[^()]*\(2\)", p)):
            continue
        rows.append({"kind": "reference_maintenance_ceiling", "status": "scenario_only",
            "price_registry_id": anchor["registry_id"], "packs_per_year": 13,
            "rub_per_patient_year_at_ceiling": str(Decimal(anchor["value_rub"]) * 13),
            "method": "Adult AD reference: 300 mg every 2 weeks, 52 weeks / 2 / 2 syringes per pack; excludes loading and interruptions.",
            "source": {"url": "https://base.garant.ru/410443713/", "source_date": None,
                       "guideline_url": "https://base.garant.ru/410443713/", "guideline_edition": "2024-06-27",
                       "index_checked_date": "2026-12-03"},
            "limitations": "Reference regimen only, not every AD cohort; label and pack need review; ceiling is not manufacturer net revenue.",
            "price_source": anchor["source"], "price_source_date": anchor["source_date"]})
    return rows

def comparator_queries(dossiers, limit=3):
    """Prioritize indexed guideline alternatives; no placebo/background-only rows."""
    found = {}
    for row in dossiers:
        for alt in (row.get("therapeutic_alternatives") or {}).get("candidates", []):
            inn = alt.get("ru_inn")
            if (not inn or alt.get("role") not in {"guideline_option", "active_trial_comparator", "potential_market_alternative"}
                    or alt.get("applicability") in {"incompatible", "mixed_evidence", "possible_conflict"}
                    or (alt.get("russian_registration") or {}).get("status") != "exact_inn_matches"):
                continue
            entry = found.setdefault(inn, {"query": inn, "scopes": []})
            scope = {"indication": row["indication"], "anchor_nct": row["anchor_nct"],
                     "role": alt["role"], "evidence": alt.get("evidence", [])}
            if scope not in entry["scopes"]:
                entry["scopes"].append(scope)
    # Preserve source ordering, prefer a bounded guideline candidate over an unreviewed protocol option.
    return sorted(found.values(), key=lambda x: not any(s["role"] == "guideline_option" for s in x["scopes"]))[:limit]

def build_potential(row, russian, *, target_names=(), cohort_bundle=None):
    condition, nct = row["indication"], row["anchor_nct"]
    discovery = row.get("discovery") or {}
    triage = {x["candidate_id"]: x.get("priority") for x in
              (discovery.get("review_triage") or {}).get("entries", [])}
    candidates = [{**x, "triage_priority": triage.get(x.get("id"))}
                  for x in discovery.get("evidence_candidates", [])
                  if x.get("parameter") in METRICS and _key(x.get("condition_query")) == _key(condition)]
    context = [{**x, "status": "observed_context_only", "usable_as_eligible_population": False,
                "index_checked_date": "2026-12-03"} for x in CONTEXT.get(_key(condition), [])]
    anchors, coverage, scoped_market, price_candidates = [], [], [], []
    for item in russian:
        scopes = item.get("scopes") or []
        if item["role"] != "target" and not any(s["indication"] == condition and s["anchor_nct"] == nct for s in scopes):
            continue
        scoped_market.append(item)
        result = item.get("result") or {}
        grls, price = result.get("grls") or {}, result.get("price_registry") or {}
        products = grls.get("products")
        coverage.append({"query": item["query"], "role": item["role"],
                         "registration_status": "error" if item.get("error") else
                             ("exact_inn_matches" if products else "no_results_in_snapshot"
                              if products == [] and grls.get("status") == "snapshot_parsed"
                              else grls.get("status", "unknown")),
                         "grls_as_of": grls.get("as_of"), "price_status": price.get("status"),
                         "registration_conclusion": "exact_query_match_only" if products else "not_established",
                         "query_script": "cyrillic" if re.search(r"[а-яё]", item["query"], re.I) else "non_cyrillic",
                         "error": item.get("error") or price.get("error")})
        anchors.extend(price_anchors(item, item["role"]))
        price_candidates.extend(price_match_candidates(item, item["role"]))
    maintenance = _reference_maintenance(condition, anchors)
    references = reference_costs(condition, anchors)
    ranges = cost_ranges(references)
    source_market = build_market_evidence(row, scoped_market, ranges)
    bases = population_bases(condition)
    course = trial_course(row)
    inputs = {k: {"value": None, "status": "unknown", "source": None, "source_date": None,
                  "method": None, "missing_reason": reason} for k, reason in zip(KEYS, (
        "Need national eligible population for exact cohort; registry samples and disease prevalence are not eligible counts.",
        "Need reimbursement/access among eligible patients.", "Need prescribing share among accessible patients.",
        "Need applicable regimen, pack and exposure horizon.", "Need manufacturer net realization, not ceiling or comparator price."))}
    calc = exposure({})
    # Unit exposure is a mathematical coefficient, not a market estimate.
    sensitivity = {"status": "conditional", "formula": "eligible * access * share * packs_per_patient_year * net_rub_per_pack",
                   "required_treated_patient_years_formula": "revenue_target_rub / (packs_per_patient_year * net_rub_per_pack)",
                   "reference_revenue_target_rub": None,
                   "reference_maintenance": maintenance,
                   "reference_costs": references, "reference_cost_ranges": ranges,
                   "commercial_stress_tests": commercial_sensitivity(ranges),
                   "fixed_course": course}
    has_phase3 = "PHASE3" in (discovery.get("cohort") or {}).get("phases", [])
    action = "check_license_terms" if has_phase3 and not row.get("error") else "monitor"
    scope = {"indication": condition, "anchor_nct": nct}
    funnel = build_indication_funnel(scope, inputs, exposure, anchors, references,
        sensitivity["commercial_stress_tests"], source_market, course, context, bases, candidates)
    names = list(dict.fromkeys([*target_names, *[i["query"] for i in scoped_market if i["role"] == "target"]]))
    cohort = build_cohort_estimate(scope, names, context, bases, source_market, funnel,
                                   row=row, bundle=cohort_bundle)
    funnel["cohort_estimate"] = cohort
    apply_cohort_estimate(funnel, cohort, exposure)
    from .regimen_exposure import build_regimen_exposure, augment_bundle
    regimen = build_regimen_exposure(cohort, cohort_bundle, anchors)
    market_bundle = augment_bundle(cohort_bundle, regimen)
    funnel["regimen_exposure"] = regimen
    funnel["scoped_market_funnel"] = scoped_market_funnel(cohort, market_bundle)
    funnel["foreign_price_references"] = foreign_price_references(cohort, market_bundle)
    revenue_contract = build_revenue_contract(cohort, funnel, anchors, price_candidates)
    funnel["revenue_contract"] = revenue_contract
    return {"schema": SCHEMA, "status": "partial" if discovery or anchors or context else "insufficient_evidence",
            "scope": {"indication": condition, "anchor_nct": nct}, "inputs": inputs, "calculation": calc,
            "population_context": context, "population_bases": bases, "epidemiology_candidates": candidates,
            "price_anchors": anchors, "price_match_candidates": price_candidates, "source_coverage": coverage,
            "source_market_evidence": source_market,
            "indication_funnel": funnel,
            "revenue_contract": revenue_contract,
            "sensitivity": sensitivity, "next_action": {"action": action,
                "basis": "Phase 3 protocol signal; verify actual clinical benefit and territorial rights." if action == "check_license_terms" else
                         "No sufficient commercial inputs for prioritization; collect cohort, access and price evidence.",
                "changes_if": ["Confirmed benefit and target population", "Russian access and net price", "Territorial rights and feasibility"]},
            "approval": "not_approved", "usable_in_financial_model": False}

DOSSIER_CONTRACT_SCHEMA = "pharmaradar.commercial.universal_dossier_contract.v1"
DOSSIER_STATUSES = ("verified", "benchmark", "estimate", "scenario", "missing")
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
    if status in DOSSIER_STATUSES:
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
        assumption=raw.get("assumption"),
        reason=reason, low=raw.get("low"), high=raw.get("high"),
    )


def _matches_reference_scope(reference, scope):
    if not isinstance(reference, dict):
        return False
    if reference.get("indication") != scope.get("indication"):
        return False
    if scope.get("territory") and reference.get("territory") != scope.get("territory"):
        return False
    if scope.get("anchor_nct") and reference.get("related_dossier_anchor_nct") != scope.get("anchor_nct"):
        return False
    terms = {str(x).casefold() for x in scope.get("inn_terms", [])}
    if terms and str(reference.get("inn") or "").casefold() not in terms:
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


def _cohort_bounds(fact):
    if not isinstance(fact, dict):
        return None
    low, high = _decimal(fact.get("low")), _decimal(fact.get("high"))
    return (low, high) if low is not None and high is not None and 0 <= low <= high else None


def _has_cohort_value(fact):
    return isinstance(fact, dict) and (
        _decimal(fact.get("value")) is not None or _cohort_bounds(fact) is not None
    )


def _protocol_is_verified(fact):
    return (isinstance(fact, dict) and fact.get("status") == "verified"
            and fact.get("match_status") in (None, "verified"))


def build_revenue_contract(cohort, funnel, price_anchors=(), price_candidates=()):
    """Build fact/scenario contract without mixing molecules, indications or cohorts."""
    cohort = cohort if isinstance(cohort, dict) else {}
    funnel = funnel if isinstance(funnel, dict) else {}
    scope = cohort.get("scope") or {}
    protocol_applicability = cohort.get("protocol_applicability") or scope.get("protocol_applicability") or {}
    raw_cohort_candidate = cohort.get("eligible_estimate")
    if not _has_cohort_value(raw_cohort_candidate):
        raw_cohort_candidate = cohort.get("eligible_patients")
    has_cohort_candidate = _has_cohort_value(raw_cohort_candidate)
    if not protocol_applicability and (scope.get("anchor_nct") or has_cohort_candidate):
        protocol_applicability = {
            "status": "missing", "match_status": "partial",
            "unit": "protocol_criteria_match", "country": scope.get("territory") or "RU",
            "date": None, "date_precision": None, "source": None,
            "method": "No protocol applicability assessment was attached to the selected NCT.",
            "missing_criteria": ["age", "subtype", "severity", "treatment_line", "contraindications"],
            "reason": "The selected NCT has not been matched to the source-defined target cohort.",
        }
    protocol_candidate = cohort.get("protocol_unverified_candidate")
    if protocol_applicability and not _protocol_is_verified(protocol_applicability):
        raw_candidate = protocol_candidate
        if not _has_cohort_value(raw_candidate):
            raw_candidate = raw_cohort_candidate
        if _has_cohort_value(raw_candidate):
            protocol_candidate = {**raw_candidate, "status": "benchmark"}
        else:
            protocol_candidate = None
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
    if (protocol_applicability and not _protocol_is_verified(protocol_applicability)
            and protocol_candidate):
        protocol_reason = protocol_applicability.get("reason") or "Trial eligibility criteria are not fully matched to the source-defined target cohort."
        eligible = evidence_fact(unit="patients_RU", country=country, date=period,
                                 reason=protocol_reason)
        missing = {
            "field": "protocol_applicability", "stage": "trial_eligibility",
            "status": "missing", "unit": "protocol_criteria_match", "country": country,
            "date": protocol_applicability.get("date"),
            "date_precision": protocol_applicability.get("date_precision"),
            "source": protocol_applicability.get("source"),
            "method": protocol_applicability.get("method"),
            "reason": protocol_reason,
            "mismatches": protocol_applicability.get("mismatches") or [],
            "required_evidence": (protocol_applicability.get("missing_criteria") or
                                  [x.get("field") for x in protocol_applicability.get("mismatches") or []] or
                                  ["age", "subtype", "severity", "treatment_line", "contraindications"]),
            "next_action": "Resolve the listed protocol/target conflicts and verify any still-missing criteria against the source-defined target cohort before promoting the candidate patient count."
        }
        actual_fields["eligible_patients"] = eligible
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

    cohort_bounds = _cohort_bounds(eligible)
    if eligible.get("status") in ACTUAL_STATUSES and eligible.get("value") is not None:
        eligible_values = [_decimal(eligible["value"])] * 3
        eligible_basis = "Hold the source-defined eligible RU cohort estimate constant."
        eligible_status = eligible["status"]
    elif eligible.get("status") in ACTUAL_STATUSES and cohort_bounds and _protocol_is_verified(protocol_applicability):
        low, high = cohort_bounds
        eligible_values = [low, (low + high) / 2, high]
        eligible_basis = "Use the source-defined lower bound, arithmetic midpoint and upper bound as scenario inputs."
        eligible_status = "scenario"
    else:
        eligible_values = [None, None, None]
        eligible_status = "missing"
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
                status=eligible_status if ev is not None else "missing",
                country=country, date=eligible.get("date"), source=eligible.get("source"),
                method=eligible.get("method"), low=eligible.get("low"), high=eligible.get("high"),
                assumption=eligible_basis if eligible_status == "scenario" else None,
                reason=eligible.get("reason") if ev is None else eligible_basis),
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
    registered_candidates = [x for x in price_candidates if x.get("role") == "target"]
    if missing and missing.get("field") == "eligible_patients":
        missing["disease_denominators"] = cohort.get("disease_denominators") or []
        missing["clinical_filter_assessment"] = cohort.get("clinical_filter_assessment")
    return {
        "schema": DOSSIER_CONTRACT_SCHEMA, "scope": scope,
        "status": "scenario_ready" if scenario_count == 3 else "partial_scenarios" if scenario_count else "partial",
        "actual_estimate": {**actual_fields, "annual_manufacturer_revenue": actual_revenue},
        "benchmarks": {"registered_ceiling": price_benchmark,
                       "registered_ceiling_candidates": registered_candidates,
                       "russian_disease_denominators": cohort.get("disease_denominators") or [],
                       "clinical_filter_assessment": cohort.get("clinical_filter_assessment"),
                       "matched_icd_codes": cohort.get("matched_icd_codes") or [],
                       "protocol_unverified_cohort": protocol_candidate},
        "scenario_assumptions": {
            "scenario_order": list(SCENARIO_NAMES),
            "access_basis": access_basis, "share_basis": share_basis,
            "price_basis": price_basis, "eligible_population_basis": eligible_basis,
        },
        "revenue_scenarios": scenarios,
        "protocol_applicability": protocol_applicability,
        "first_missing_link": missing,
        "usable_in_financial_model": False,
        "limitation": "Preliminary RU full-year-equivalent arithmetic only; scenarios are not observed sales or a staggered launch forecast.",
    }


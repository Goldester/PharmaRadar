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
from .dossier_contract import build_revenue_contract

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
        cards.append({"scope": p["scope"], "status": p["status"],
                      "source_error": row.get("error"),
                      "context_observations": len(p["population_context"]),
                      "direct_epidemiology_signals": direct,
                      "price_anchors": len(p["price_anchors"]),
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


def price_anchors(item, role):
    """Only exact GRLS-linked active ceilings, per literal presentation."""
    result = item.get("result") or {}
    anchors = []
    for link in result.get("price_rows_matched_to_grls") or []:
        price, grls = link.get("price") or {}, link.get("grls_match") or {}
        receipt = price.get("source") or {}
        if (not price.get("active_marker") or not price.get("presentation")
                or not price.get("effective_raw") or not price.get("registry_id")
                or not receipt.get("url") or not receipt.get("retrieved_at")
                or not receipt.get("sha256") or not grls.get("registration")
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
    anchors, coverage, scoped_market = [], [], []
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
    revenue_contract = build_revenue_contract(cohort, funnel, anchors)
    funnel["revenue_contract"] = revenue_contract
    return {"schema": SCHEMA, "status": "partial" if discovery or anchors or context else "insufficient_evidence",
            "scope": {"indication": condition, "anchor_nct": nct}, "inputs": inputs, "calculation": calc,
            "population_context": context, "population_bases": bases, "epidemiology_candidates": candidates,
            "price_anchors": anchors, "source_coverage": coverage,
            "source_market_evidence": source_market,
            "indication_funnel": funnel,
            "revenue_contract": revenue_contract,
            "sensitivity": sensitivity, "next_action": {"action": action,
                "basis": "Phase 3 protocol signal; verify actual clinical benefit and territorial rights." if action == "check_license_terms" else
                         "No sufficient commercial inputs for prioritization; collect cohort, access and price evidence.",
                "changes_if": ["Confirmed benefit and target population", "Russian access and net price", "Territorial rights and feasibility"]},
            "approval": "not_approved", "usable_in_financial_model": False}

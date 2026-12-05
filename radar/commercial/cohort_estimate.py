"""Indication-scoped cohort estimates; never approval inputs or automatic NCT fit.

Direct exact counts precede compatible denominator chains. Historical
reconstructions have their own scope and are never current eligible counts.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_FLOOR, ROUND_CEILING
import re
from datetime import date
from .market_reference import concept, key
from .source_market_evidence import AD_STUDY
from .cohort_evidence import normalize, CRITERIA, matching_publications, source_ok, load_bundle

SCHEMA = "pharmaradar.commercial.cohort_estimate.v1"
AD_GUIDELINE = {"url": "https://base.garant.ru/410443713/", "edition": "2024-06-27", "section": "3.1.5"}
POP = {"url": AD_STUDY["url"], "pages": "73", "reference": 10,
       "original_url": "https://rosstat.gov.ru/storage/mediabank/Bul_chislen_nasel-pv_01-01-2021.pdf",
       "period": "2021-01-01", "verification": "age counts transcribed from published model"}
RATES = {"url": AD_STUDY["url"], "pages": "71,75", "period": "2018",
         "method": "Russian federal statistical observation as reported in paper"}
SEVERITY = {"url": "https://pubmed.ncbi.nlm.nih.gov/30389491/", "publication_year": 2019,
            "territory": "US", "method": "US adult population survey; model rounded 28.9% moderate to 29%, severe 11%"}
AD_PROXY = "adult_ad_moderate_severe"
DIMENSIONS = ("indication", "territory", "period", "population_id", "metric", "unit")


def number(value):
    try:
        if isinstance(value, bool):
            return None
        d = Decimal(str(value))
        return d if d.is_finite() and d >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def rounded(x):
    return int(x.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def field(value=None, unit="patients", status="unknown", source=None, reason=None):
    return {"value": value, "unit": unit, "status": status, "source": source,
            "reason": reason, "usable_in_financial_model": False}


def select_estimate(request, direct=(), chains=()):
    """Reusable exact-count / compatible denominator and conditional fraction selector.

    Inputs are normalized evidence records (not unparsed literature). Each
    chain starts with a denominator count and filters named disjoint population
    transitions. No transfer of period/territory, no treatment/access/share
    fractions in eligibility, no duplicate transition. Bounds are propagated
    without rounding until display. Conflicting sources are not averaged.
    """
    audit, accepted = [], []
    for c in direct:
        mismatch = [k for k in DIMENSIONS if request.get(k) is None or c.get(k) != request.get(k)]
        v = number(c.get("value"))
        lo = v if c.get("value") is not None else number(c.get("low"))
        hi = v if c.get("value") is not None else number(c.get("high"))
        ok = (not mismatch and lo is not None and hi is not None and lo <= hi
              and lo == lo.to_integral_value() and hi == hi.to_integral_value()
              and c.get("source") and c.get("status") in {"verified", "estimate"})
        audit.append({"kind": "direct", "candidate": c, "decision": "accepted" if ok else "rejected",
                      "reason": "Exact scoped count" if ok else "Incompatible or unverified count",
                      "mismatched_dimensions": mismatch})
        if ok:
            accepted.append({"value": int(lo) if lo == hi else None, "low": int(lo), "high": int(hi), "method": "direct",
                             "status": c["status"] if lo == hi else "estimate", "steps": [c]})
    if accepted:
        audit.extend({"kind": "denominator_chain", "candidate": c, "decision": "reference_only",
                      "reason": "Direct scoped evidence takes precedence"} for c in chains)
    else:
        for chain in chains:
            base, filters = chain["denominator"], chain["filters"]
            v = number(base.get("value"))
            dims = ("indication", "territory", "period")
            ok = (all(request.get(k) is not None and base.get(k) == request[k] for k in dims)
                  and base.get("unit") == "patients" and base.get("metric") == "population_count"
                  and base.get("status") in {"verified", "estimate"} and base.get("source")
                  and v is not None and v == v.to_integral_value() and base.get("population_id"))
            current = base.get("population_id")
            seen = {current}
            lo = hi = v
            failure = None if ok else "denominator scope/unit/count/source mismatch"
            for f in filters:
                a, b = number(f.get("low")), number(f.get("high"))
                if not (ok and all(f.get(k) == request[k] for k in dims)
                        and f.get("unit") == "fraction" and f.get("metric") == "clinical_eligibility_filter"
                        and f.get("status") in {"verified", "estimate"} and f.get("source")
                        and f.get("denominator_population_id") == current
                        and f.get("numerator_population_id") and f["numerator_population_id"] not in seen
                        and a is not None and b is not None and a <= b <= 1):
                    ok = False
                    failure = failure or "filter scope, unit, fraction, source or population transition mismatch: " + str(f.get("numerator_population_id"))
                    break
                lo, hi = lo*a, hi*b
                current = f["numerator_population_id"]
                seen.add(current)
            ok = bool(ok and filters and current == request.get("population_id")
                      and request.get("metric") == "eligible_prevalent_patients" and request.get("unit") == "patients")
            audit.append({"kind": "denominator_chain", "candidate": chain, "decision": "accepted" if ok else "rejected",
                          "reason": "Compatible clinical filters" if ok else failure or "Final population or demand unit mismatch"})
            if ok:
                l, h = rounded(lo), rounded(hi)
                accepted.append({"value": l if lo == hi else None, "low": l, "high": h, "method": "denominator_times_conditional_fractions",
                                 "formula": "denominator × sequential conditional clinical fractions",
                                 "status": "estimate", "steps": [base, *filters]})
    # No selection among disagreeing estimates. Even equal counts keep source alternatives.
    if len({(x["value"], x["low"], x["high"]) for x in accepted}) > 1:
        audit.append({"kind": "selection", "candidate": None, "decision": "rejected", "reason": "Conflicting accepted estimates; no averaging"})
        return None, audit
    return (accepted[0] if accepted else None), audit


def historical_ad_model():
    """Reconstruct the paper forward, not by dividing its rounded 1928 by 3%."""
    age = {"0_5": 10015926, "6_11": 11039314, "12_14": 4832472,
           "15_17": 4495629, "18_plus": 115787674}
    total = sum(age.values())
    child = sum(age[k] for k in ("0_5", "6_11", "12_14"))
    rate_all, rate_child, rate_teen = map(Decimal, ("426.3", "1589.4", "1134.0"))
    adults = (total*rate_all - child*rate_child - age["15_17"]*rate_teen)/100000
    severity = Decimal("0.29") + Decimal("0.11")
    pool = adults*severity
    systemic = pool*Decimal("0.03")
    steps = [
        {"id": "population", "value": age, "unit": "residents", "source": POP, "status": "published_model_input",
         "total": total, "age_0_14": child},
        {"id": "prevalence", "value": {"all": str(rate_all), "age_0_14": str(rate_child), "age_15_17": str(rate_teen)},
         "unit": "recorded_cases_per_100000_age_specific_residents", "source": RATES, "status": "historical_transfer",
         "assumption": "2018 rates applied to 2021 population by authors; not contemporaneous."},
        {"id": "adult_ad", "value": rounded(adults), "unrounded": str(adults), "unit": "estimated_adult_recorded_cases",
         "formula": "(146171015 × 426.3 − 25887712 × 1589.4 − 4495629 × 1134.0) / 100000",
         "source": [POP, RATES], "status": "historical_model_estimate"},
        {"id": "severity", "value": str(severity), "unit": "fraction_of_adult_AD",
         "source": SEVERITY, "status": "foreign_transfer_assumption",
         "assumption": "US severity distribution (29% moderate + 11% severe) used by published Russian model; not measured Russian fraction."},
        {"id": "moderate_severe_pool", "value": rounded(pool), "unrounded": str(pool), "unit": "patients",
         "formula": "unrounded adult AD cases × (0.29 + 0.11)", "source": [AD_STUDY, SEVERITY],
         "status": "historical_model_proxy"},
        {"id": "systemic_therapy_assumption", "value": "0.03", "unit": "fraction_of_modeled_moderate_severe_pool",
         "source": {"url": AD_STUDY["url"], "pages": "75–76"}, "status": "published_expert_assumption_upper",
         "assumption": "At most 3% prescribed systemic therapy in expert model; already included in 1928, not observed reimbursement/access."},
        {"id": "systemic_therapy_checkpoint", "value": rounded(systemic), "unrounded": str(systemic), "unit": "modeled_patients",
         "formula": "unrounded moderate/severe pool × 0.03", "source": {"url": AD_STUDY["url"], "pages": "76,79", "tables": [5,9]},
         "status": "historical_model_estimate", "published_value": 1928,
         "reconciled": rounded(systemic) == 1928},
    ]
    return {"scenario_id": "published_ad_2023_reconstruction", "status": "historical_model_proxy",
            "scope": {"indication": "atopic dermatitis", "territory": "RU", "population_id": AD_PROXY,
                      "population": "Adults 18+; moderate/severe AD, before drug-specific clinical exclusions",
                      "period": "2021 population / 2018 prevalence / 2019 severity publication", "anchor_nct": None},
            "source": AD_STUDY, "steps": steps,
            "preliminary_pool": field(rounded(pool), "patients", "historical_model_proxy", AD_STUDY,
                "Severity proxy only; topical-treatment response, contraindications, exact drug-specific suitability and measured adult >60 kg distribution not counted."),
            "modeled_systemic_therapy_patients": field(rounded(systemic), "modeled_patients", "historical_model_estimate", AD_STUDY,
                "Table 5 labels adults >60 kg, but paper does not apply an adult weight distribution; already includes expert <=3% assumption."),
            "observed_access_fraction": field(unit="fraction"),
            "observed_prescribing_share": field(unit="fraction"),
            "observed_treated_patients": field(), "annual_new_starts": field(unit="patients_per_year"),
            "usable_in_financial_model": False}


def published_estimates(bundle, target):
    """Use the same direct selector in a distinct, source-defined dated scope.
    Never admit model/program counts as the current eligible input.
    """
    models, denominators, audit = [], [], []
    for r in matching_publications(bundle, target["inn_terms"], target["indication"]):
        if r.get("kind") not in {"denominator_observation", "published_model"}:
            continue
        if r.get("kind") == "denominator_observation":
            v = number(r.get("value"))
            try:
                observed = date.fromisoformat(r["observation_date"])
                date_ok = (str(observed.year) == str(r.get("period")) and observed <= date.fromisoformat(target["as_of"]))
            except (ValueError, TypeError, KeyError):
                date_ok = False
            ok = (date_ok and r.get("territory") == "RU" and r.get("metric") == "recorded_disease_patients"
                  and r.get("unit") == "patients" and v is not None and v == v.to_integral_value()
                  and r.get("observation_date") and source_ok(r))
            audit.append({"kind": "published_denominator", "candidate": r,
                          "decision": "reference_only" if ok else "rejected",
                          "reason": "Dated disease denominator, not drug eligibility" if ok else "Invalid source or denominator scope"})
            if ok:
                denominators.append({**r, "period_matches_target": r["period"] == target["period"],
                                     "usable_as_eligible_population": False, "usable_in_financial_model": False})
            continue
        scope = r.get("scope") or {}
        if not (source_ok(r) and scope.get("territory") == "RU"
                and scope.get("metric") == "modeled_program_eligible_patients"
                and scope.get("unit") == "patients" and scope.get("population_id")
                and all((scope.get("criteria") or {}).get(k) for k in CRITERIA)):
            audit.append({"kind": "published_model", "candidate": r, "decision": "rejected",
                          "reason": "Missing explicit model population or source"})
            continue
        for item in r.get("estimates", []):
            year = str(item.get("period", ""))
            if not (year.isdigit() and len(year) == 4 and int(year) <= int(target["period"])):
                audit.append({"kind": "published_model", "candidate": item, "decision": "rejected",
                              "reason": "Missing or future observation period"})
                continue
            model_scope = {**scope, "indication": target["indication"], "period": year,
                           "related_dossier_anchor_nct": target["anchor_nct"],
                           "inn_terms": target["inn_terms"], "definition_status": "published_model_only"}
            record = {**model_scope, "value": item.get("value"), "source": r["source"],
                      "method": r["method"], "status": "estimate"}
            estimate, decisions = select_estimate(model_scope, [record])
            if estimate is None:
                audit.extend(decisions)
                continue
            check = item.get("check") or {}
            base = number(check.get("base"))
            factors = [number(x) for x in check.get("factors", [])]
            reconstructed = None
            if base is not None and factors and all(x is not None for x in factors):
                result = base
                for factor in factors:
                    result *= factor
                reconstructed = rounded(result)
            models.append({"id": r["id"] + ":" + year, "scope": model_scope,
                           "status": "published_model_estimate", "estimate": estimate,
                           "source": r["source"], "reported_inputs": item.get("reported_inputs", []),
                           "reconstruction": {"formula": check.get("formula"), "rounded_value": reconstructed,
                               "difference_from_published": None if reconstructed is None else reconstructed-estimate["value"],
                               "note": check.get("note")},
                           "limitations": r.get("limitations", []),
                           "observed_access_fraction": field(unit="fraction"),
                           "observed_prescribing_share": field(unit="fraction"),
                           "usable_in_financial_model": False})
            audit.append({"kind": "published_model", "candidate": record, "decision": "reference_only",
                          "reason": "Accepted in independent dated model scope; not current national eligibility"})
    return models, denominators, audit


def clinical_subgroups(bundle, target, denominators):
    """Calculate recorded disease subgroups, not clinical drug eligibility.

    Marginal fractions can only share an explicitly identical dated
    denominator. Unknown overlap yields Frechet union bounds, never an
    independence assumption. Rounded source fractions are widened by half
    their reported precision and counts rounded outwards.
    """
    results, reference, audit = [], [], []
    for r in matching_publications(bundle, target["inn_terms"], target["indication"]):
        kind = r.get("kind")
        if kind not in {"clinical_subgroup_estimate", "fraction_context"}:
            continue
        try:
            observed = date.fromisoformat(r["observation_date"])
            valid_date = (str(observed.year) == str(r.get("period"))
                          and observed <= date.fromisoformat(target["as_of"]))
        except (ValueError, TypeError, KeyError):
            valid_date = False
        if not (valid_date and r.get("territory") == "RU" and source_ok(r)):
            audit.append({"kind": kind, "candidate": r, "decision": "rejected",
                          "reason": "Invalid source, geography or observation date"})
            continue
        if kind == "fraction_context":
            for x in r.get("observations", []):
                value = number(x.get("value"))
                ok = (value is not None and value <= 1 and x.get("unit") == "fraction"
                      and x.get("source") and x.get("reason"))
                audit.append({"kind": kind, "candidate": x, "decision": "reference_only" if ok else "rejected",
                              "reason": x.get("reason") if ok else "Invalid fraction context"})
                if ok:
                    reference.append({**x, "value": float(value), "status": "reference_only",
                                      "usable_as_eligibility_filter": False, "usable_in_financial_model": False})
            continue
        bases = [d for d in denominators if d.get("id") == r.get("denominator_id")]
        base = bases[0] if len(bases) == 1 else None
        n = number(base.get("value")) if base else None
        dimensions = ("territory", "period", "observation_date")
        valid = (base is not None and n is not None and n == n.to_integral_value()
                 and all(base.get(k) == r.get(k) for k in dimensions)
                 and r.get("metric") == "recorded_clinical_subgroup_patients"
                 and r.get("unit") == "patients" and r.get("population_id"))
        components, bounds, ids = [], [], set()
        if valid:
            for x in r.get("components", []):
                v, step = number(x.get("value")), number(x.get("rounding_step"))
                if not (v is not None and v <= 1 and step is not None and step <= 1
                        and x.get("metric") == "recorded_clinical_subgroup_fraction"
                        and x.get("unit") == "fraction" and source_ok(x)
                        and all(x.get(k) == base.get(k) for k in dimensions)
                        and x.get("denominator_id") == base["id"]
                        and x.get("denominator_population_id") == base["population_id"]
                        and number(x.get("denominator_count")) == n
                        and x.get("population_id") and x["population_id"] not in ids):
                    valid = False
                    break
                ids.add(x["population_id"])
                lo, hi = max(Decimal(0), v-step/2), min(Decimal(1), v+step/2)
                bounds.append((lo, hi))
                components.append({"id": x["id"], "label": x.get("label"), "population_id": x["population_id"],
                    "fraction": float(v), "fraction_low": float(lo), "fraction_high": float(hi),
                    "value": rounded(n*v), "low": int((n*lo).to_integral_value(rounding=ROUND_FLOOR)),
                    "high": int((n*hi).to_integral_value(rounding=ROUND_CEILING)),
                    "unit": "patients", "source": x["source"], "evidence": x, "status": "rounded_marginal_estimate"})
        if not valid or not bounds:
            audit.append({"kind": kind, "candidate": r, "decision": "rejected",
                          "reason": "Missing or incompatible common denominator, date, fraction scope, units, source or duplicated subgroup"})
            continue
        lo = max(a for a,b in bounds)
        hi = min(Decimal(1), sum(b for a,b in bounds))
        result = {"id": r["id"], "scope": {k:r[k] for k in ("territory","period","observation_date","population_id","population","metric","unit")},
                  "status": "partial_clinical_subgroup_range", "denominator": base, "components": components,
                  "estimate": {"value": None, "low": int((n*lo).to_integral_value(rounding=ROUND_FLOOR)),
                    "high": int((n*hi).to_integral_value(rounding=ROUND_CEILING)), "unit": "patients",
                    "fraction_low": float(lo), "fraction_high": float(hi),
                    "formula": "N × [max(lower marginal fractions), min(1, sum(upper marginal fractions))]",
                    "method": "unknown_overlap_union_bounds_with_source_rounding", "status": "estimate_range"},
                  "source": r["source"], "missing_filters": r.get("missing_filters", []),
                  "limitations": r.get("limitations", []), "usable_as_eligible_population": False,
                  "usable_in_financial_model": False, "period_matches_target": r["period"] == target["period"]}
        results.append(result)
        audit.append({"kind": kind, "candidate": r, "decision": "reference_only",
                      "reason": "Compatible subgroup denominator; union bounds calculated, not drug eligibility"})
    return results, reference, audit


def clinical_criteria_references(bundle, target):
    """Dated product-specific references are not current target definitions."""
    result, audit = [], []
    for r in matching_publications(bundle, target["inn_terms"], target["indication"]):
        if r.get("kind") != "clinical_criteria_reference":
            continue
        try:
            valid_date = date.fromisoformat(r["edition"]) <= date.fromisoformat(target["as_of"])
        except (KeyError, TypeError, ValueError):
            valid_date = False
        branches = r.get("criteria_branches")
        ok = (valid_date and r.get("territory") == "RU" and source_ok(r)
              and r.get("product") and r.get("registration")
              and isinstance(branches, list) and bool(branches)
              and all(isinstance(b, dict) and all(b.get(k) for k in ("id","age","clinical","treatment_line","missing"))
                      for b in branches))
        audit.append({"kind": "clinical_criteria_reference", "candidate": r,
                      "decision": "reference_only" if ok else "rejected",
                      "reason": "Dated product label; current national applicability not established" if ok else "Invalid dated clinical criteria reference"})
        if ok:
            result.append({**r, "status": "dated_product_reference", "current_edition_verified": False,
                           "usable_as_target_definition": False, "usable_in_financial_model": False})
    return result, audit


def normalized_history(row, names, bundle, *, as_of=None, max_years=5):
    """Prior-year exact clinical cohort observations; never a current-year fill."""
    from datetime import date
    today = as_of or date.today()
    keys = {key(x) for x in names}
    indication = concept(row["indication"])
    years = set()
    for r in bundle.get("records", []):
        if (not isinstance(r, dict) or r.get("kind") != "target_definition"
                or key(r.get("inn")) not in keys or concept(r.get("indication")) != indication
                or r.get("territory") != "RU"):
            continue
        period = str(r.get("period") or "")
        if len(period) == 4 and period.isdecimal() and 1900 <= int(period) < today.year:
            years.add(int(period))
    output = []
    for year in sorted(years, reverse=True)[:max_years]:
        scope, _, definition, direct, chains, audit = normalize(
            row, names, bundle, as_of=today, observation_year=year)
        exact, assessment = select_estimate(scope, direct, chains)
        output.append(dict(scope=scope, criteria=definition["criteria"] if definition else None,
                           criteria_source=definition["source"] if definition else None,
                           status="historical_scoped_estimate" if exact else "historical_incomplete",
                           estimate=exact, candidate_assessment=[*audit, *assessment],
                           current_year_value=None, usable_in_financial_model=False,
                           limitation="Dated prior-year observation; not projected to the target year."))
    return output


def _official_denominator_observations(records, target, criteria):
    """Keep registered disease totals separate from clinically eligible patients."""
    rows = []
    for record in records:
        if (record.get("metric") != "registered_total" or record.get("unit") != "persons"
                or record.get("value") is None or record.get("territory") != "RU"
                or record.get("geography_level") != "national"):
            continue
        codes = record.get("codes") or []
        year = record.get("year")
        source = record.get("source")
        if not codes or type(year) is not int or not isinstance(source, dict) or not source.get("url"):
            continue
        provider = source.get("provider") or source.get("organization") or "unknown"
        rows.append({
            "id": record.get("id"), "territory": "RU", "period": str(year),
            "observation_date": str(year), "population_id": "RU:" + str(provider) + ":" + "+".join(codes) + ":" + str(year),
            "source_provider": provider, "population_scope": record.get("population"),
            "population": record.get("population"), "metric": "registered_total",
            "unit": "persons", "value": record.get("value"), "status": record.get("status") or "reference_only",
            "evidence_role": "disease_denominator",
            "scope": record.get("scope"), "icd_codes": list(codes), "source": source,
            "missing_filters": list(criteria),
            "period_matches_target": str(target.get("period") or "")[:4] == str(year),
            "method": "Source-specific national registered disease total; do not aggregate with another provider or population coverage without harmonization. Not a prevalence estimate or clinically eligible cohort.",
            "usable_as_eligible_population": False,
        })
    return sorted(rows, key=lambda x: (x["population_id"], x["period"]))


def _clinical_filter_assessment(criteria, criteria_source, protocol, denominators, label_filters=()):
    """Expose the filter chain without treating protocol/sample data as prevalence."""
    required = [{
        "filter": str(item), "value": None, "unit": "population_fraction",
        "status": "not_quantified", "territory": "RU", "period": None,
        "source": criteria_source, "method": "Textual criterion only; no compatible national numerator or marginal prevalence supplied.",
        "assumption": "Do not apply this filter numerically until its population, period, denominator and source are matched.",
    } for item in criteria]
    return {
        "status": "missing_joint_prevalence" if denominators else "missing_denominator_and_filters",
        "applied_filters": [],
        "required_filters": required,
        "label_filters": [{
            "filter": item.get("filter"), "description": item.get("description"),
            "value": None, "unit": "population_fraction",
            "status": "reference_only_not_quantified",
            "territory": (item.get("source") or {}).get("territory"),
            "period": (item.get("source") or {}).get("edition"),
            "source": item.get("source"), "method": item.get("method"),
            "assumption": item.get("assumption"),
        } for item in label_filters],
        "protocol_criteria": {
            "status": protocol.get("status", "not_assessed"),
            "matched_criteria": list(protocol.get("matched_criteria") or []),
            "missing_criteria": list(protocol.get("missing_criteria") or []),
            "mismatches": list(protocol.get("mismatches") or []),
            "source": protocol.get("source"),
            "method": protocol.get("method"),
            "interpretation": "Protocol matching describes trial applicability only; it does not quantify Russian population filters.",
        },
        "joint_prevalence": {
            "value": None, "low": None, "high": None, "unit": "population_fraction",
            "status": "not_estimable",
            "method": "No compatible joint distribution or same-population marginal fractions. Do not multiply unrelated marginals or use trial enrollment as a denominator.",
            "reason": "A defensible range requires compatible marginals from the same population, territory and period; otherwise the concrete gap is retained.",
        },
        "eligible_cohort": {
            "value": None, "low": None, "high": None, "unit": "patients_RU",
            "status": "missing",
            "reason": "Disease denominator is not a clinically eligible cohort; required filters are not quantified jointly.",
        },
    }


def build_cohort_estimate(scope, target_names, context, bases, source_market, funnel,
                          *, row=None, bundle=None, as_of=None):
    row = row or scope
    bundle = bundle if bundle is not None else load_bundle(None)
    target, protocol, definition, direct, chains, normalization = normalize(row, target_names, bundle, as_of=as_of)
    indication = target["indication"]
    from .cohort_reference import matching as matching_references
    reference_observations = matching_references(bundle.get("reference_records", []), indication, concept)
    from .official_statistics import matching as matching_statistics
    indication_code_resolution = row.get("indication_code_resolution") or {}
    indication_codes = []
    raw_indication_codes = row.get("indication_codes") or indication_code_resolution.get("codes") or []
    if isinstance(raw_indication_codes, str):
        raw_indication_codes = [raw_indication_codes]
    for code in raw_indication_codes:
        if (isinstance(code, str) and re.fullmatch(r"[A-Z][0-9]{2}(?:\.[A-Z0-9]{1,4})?", code.upper())
                and code.upper() not in indication_codes):
            indication_codes.append(code.upper())
    official_rows = bundle.get("official_statistics_records", [])
    official_by_id = {}
    code_queries = list(dict.fromkeys(code for raw in indication_codes
        for code in (raw, raw.split(".")[0])))
    for term in code_queries:
        for record in matching_statistics(official_rows, term, concept):
            key_id = (record.get("id"), record.get("year"), record.get("unit"))
            official_by_id[key_id] = {**record, "indication_match_basis": "resolved_icd_code",
                                      "matched_query": term}
    for record in matching_statistics(official_rows, indication, concept):
        key_id = (record.get("id"), record.get("year"), record.get("unit"))
        official_by_id.setdefault(key_id, {**record, "indication_match_basis": "normalized_indication_alias",
                                           "matched_query": indication})
    official_statistics = list(official_by_id.values())
    matched_icd_codes = sorted({code for record in official_statistics for code in record.get("codes", [])})
    target["icd_codes"] = indication_codes or matched_icd_codes
    target["icd_code_match_basis"] = ("resolved_icd_code" if indication_codes else
                                      "official_statistics_alias" if matched_icd_codes else "unresolved")
    # Historical publication is an independent, indexed example; not the general path.
    ad = indication == "atopic dermatitis" and any(key(x) in {"дупилумаб", "dupilumab"} for x in target_names)
    criteria = definition["criteria"] if definition else [
        "Confirm drug-specific market eligibility: age, subtype, severity, treatment line, contraindications.",
        "Trial eligibility criteria must be matched to the source-defined target cohort before a count is promoted to eligible patients.",
        "National prevalent eligible patients, not registry participants, trial enrollment, diagnoses, episodes or courses."]
    candidates = []
    for x in list(context) + list(bases):
        candidates.append({"indication": indication, "territory": x.get("geography"),
            "period": x.get("period"), "population_id": x.get("metric"), "metric": x.get("metric"),
            "unit": x.get("unit"), "value": x.get("value"), "status": x.get("status"),
            "source": x.get("sources") or x.get("url")})
    for x in source_market["published_scenarios"]:
        f = x["inputs"]["modeled_systemic_therapy_patients"]
        candidates.append({"indication": indication, "territory": x["scope"]["geography"],
            "period": x["population_period"], "population_id": "modeled_systemic_therapy",
            "metric": "modeled_treated_patients", "unit": f["unit"], "value": f["value"],
            "status": f["status"], "source": f["source"]})
    exact, audit = select_estimate(target, [*direct, *candidates], chains)
    protocol_applicability = target.get("protocol_applicability") or {}
    protocol_candidate = exact
    protocol_verified = (protocol_applicability.get("status") == "verified"
                         and protocol_applicability.get("match_status") in (None, "verified"))
    if exact and not protocol_verified:
        audit.append({"kind": "protocol_applicability", "candidate": protocol_applicability,
                      "decision": "pending", "reason": "A source-backed cohort count is retained as a benchmark until trial eligibility criteria match the target cohort."})
        exact = None
    hist = [historical_ad_model()] if ad else []
    historical = normalized_history(row, target_names, bundle, as_of=as_of)
    publications, denominators, publication_audit = published_estimates(bundle, target)
    audit += publication_audit
    official_denominators = _official_denominator_observations(official_statistics, target, criteria)
    displayed_denominators = [*denominators, *official_denominators]
    subgroups, reference_fractions, subgroup_audit = clinical_subgroups(bundle, target, denominators)
    audit += subgroup_audit
    criteria_refs, criteria_audit = clinical_criteria_references(bundle, target)
    audit += criteria_audit
    from .cohort_coverage import coverage_estimates
    coverage, coverage_audit = coverage_estimates(bundle, target, denominators)
    audit += coverage_audit
    raw = [x for x in (row.get("discovery") or {}).get("evidence_candidates", [])
           if concept(x.get("condition_query")) == indication and x.get("parameter") in {"prevalence","annual_incidence","eligible_fraction"}]
    audit += [{"kind": "literature_candidate", "candidate": {"id": x.get("id"), "value": x.get("normalized_value"),
               "raw_value": x.get("raw_value"), "parameter": x.get("parameter"), "source": x.get("url")},
               "decision": "rejected", "reason": "Unnormalized text; need national denominator, observation period, clinical numerator and unit"}
              for x in raw]
    missing = ("Need source-defined target age, subtype, severity, treatment line and contraindications; "
               "then national dated eligible count or compatible denominator and clinical fractions."
               if not definition else "Need national dated count for the source-defined population or compatible denominator and conditional clinical fractions; inspect rejected records.")
    all_denominators = [*denominators, *official_denominators]
    if all_denominators and not exact:
        current = any(d.get("period_matches_target") for d in all_denominators)
        source_label = "Official Russian registered disease denominator available" if official_denominators else "Dated disease denominator available"
        missing = (source_label + "; missing compatible clinical filters: " if current else
                   "Only prior-year disease denominators are available; need target-year denominator and compatible clinical filters: ") + "; ".join(dict.fromkeys(x for d in all_denominators for x in d.get("missing_filters", [])))
    if subgroups and not exact:
        missing += " Recorded clinical subgroup bounds are available; need " + "; ".join(dict.fromkeys(x for g in subgroups for x in g["missing_filters"])) + "."
    elif publications and not exact:
        missing += " Published model is limited to programme membership in its stated years; need current national clinical eligibility before programme access."
    if coverage and not exact:
        missing += " Measurement coverage incomplete; confirm measured-population linkage and exact measurement-year denominator before calculating patient counts; individualized goals remain missing."
    if criteria_refs and not exact:
        missing += " Dated product criteria available; verify current edition, then obtain branch-specific counts: " + "; ".join(dict.fromkeys(x for r in criteria_refs for b in r["criteria_branches"] for x in b["missing"])) + "."
    if any(a.get("kind") == "selection" for a in audit):
        missing = "Conflicting scoped counts; reconcile sources without averaging."
    if protocol_applicability and protocol_applicability.get("status") != "verified":
        gaps = protocol_applicability.get("missing_criteria") or []
        conflicts = protocol_applicability.get("mismatches") or []
        missing = ("Trial eligibility criteria are not fully matched to the source-defined target cohort. "
                   "Matched: " + ", ".join(protocol_applicability.get("matched_criteria") or []) +
                   "; missing: " + ", ".join(gaps) +
                   "; conflicts: " + ", ".join(x.get("field", "") for x in conflicts) +
                   ". Confirm age, subtype, severity, treatment line and exclusions before using the candidate count.")
        if official_denominators:
            latest = max(official_denominators, key=lambda x: int(x["period"]))
            missing += (f" Official Russian registered disease total: {latest['value']} persons, "
                        f"{latest['period']} ({', '.join(latest['icd_codes'])}; coverage: {latest.get('population_scope')}); "
                        "this is not the eligible cohort.")
    if ad and not definition:
        missing += " Adult moderate/severe AD suitable for dupilumab, not historical systemic-treatment proxy."
    pack = funnel["actual"]["inputs"]["packs_per_treated_patient_year"]
    eligible = field(reason=missing)
    demand = field(unit=target["unit"], reason=missing)
    if exact:
        demand = {**field(exact["value"], target["unit"], exact["status"], exact["steps"]),
                  "low": exact["low"], "high": exact["high"]}
        if target["metric"] == "eligible_prevalent_patients":
            eligible = demand
        else:
            eligible = field(reason="Different demand measure; no conversion to prevalent eligible patients.")
    protocol_unverified_candidate = None
    if protocol_candidate and not protocol_verified:
        protocol_unverified_candidate = {
            **field(protocol_candidate.get("value"), target["unit"], "benchmark",
                    protocol_candidate.get("steps"),
                    "Candidate RU cohort count is not promoted because trial eligibility criteria are not fully matched."),
            "low": protocol_candidate.get("low"), "high": protocol_candidate.get("high"),
            "country": target.get("territory"), "date": target.get("period"),
            "method": protocol_candidate.get("formula"),
        }
    from .market_reference import CLINICAL_FILTERS
    selected_label_filters = []
    for entry in CLINICAL_FILTERS.get(concept(indication), []):
        aliases = {key(x) for x in entry.get("inn_aliases", [])}
        if aliases.intersection({key(x) for x in target_names}):
            selected_label_filters.extend(entry.get("filters") or [])
    filter_assessment = _clinical_filter_assessment(criteria,
        definition.get("source") if definition else None, protocol_applicability,
        all_denominators, selected_label_filters)
    latest_denominator_by_group = {}
    for denominator in official_denominators:
        key_id = ":".join(denominator["population_id"].split(":")[:-1])
        prior = latest_denominator_by_group.get(key_id)
        if prior is None or int(denominator["period"]) > int(prior["period"]):
            latest_denominator_by_group[key_id] = denominator
    disease_denominators = list(latest_denominator_by_group.values())
    return {"schema": SCHEMA, "scope": target, "criteria": criteria,
            "criteria_source": definition["source"] if definition else None,
            "indication_code_resolution": indication_code_resolution,
            "matched_icd_codes": matched_icd_codes,
            "disease_denominators": disease_denominators,
            "clinical_filter_assessment": filter_assessment,
            "protocol_context": protocol, "protocol_applicability": protocol_applicability,
            "protocol_unverified_candidate": protocol_unverified_candidate,
            "source_coverage": {k:v for k,v in bundle.items() if k not in {"records", "published_records", "reference_records", "official_statistics_records"}},
            "status": "scoped_estimate" if exact else "protocol_applicability_unverified" if protocol_candidate and not protocol_verified else "historical_scenario_available" if hist or publications or historical else "denominator_available_missing_filters" if denominators or official_denominators else "missing_eligible_denominator",
            "eligible_patients": eligible, "demand_estimate": demand,
            "eligible_estimate": exact, "historical_scenarios": hist, "historical_normalized_estimates": historical,
            "published_cohort_estimates": publications,
            "reference_observations": reference_observations,
            "official_statistics": official_statistics,
            "denominator_observations": displayed_denominators, "clinical_subgroup_estimates": subgroups,
            "reference_fraction_observations": reference_fractions, "clinical_criteria_references": criteria_refs,
            "measurement_coverage_estimates": coverage,
            "candidate_assessment": normalization + audit,
            "observed_treated_patients": field(reason="No scoped observed treated stock."),
            "annual_new_starts": field(unit="patients_per_year", reason="No scoped observed initiation/transition data; disease incidence is not starts."),
            "access_fraction": field(unit="fraction_of_eligible", reason="No measured access."),
            "prescribing_share": field(unit="fraction_of_accessible", reason="No measured prescribing share."),
            "maintenance_reference": {"coefficient": pack, "application": "Treated 52-week equivalents only, not eligible stock or new starts; no automatic multiplication by historical pool."},
            "first_missing": missing if exact is None else None,
            "usable_in_financial_model": False}

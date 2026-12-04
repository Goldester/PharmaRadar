"""Additive preliminary indication funnel; never supplies approval inputs."""
from decimal import Decimal
from datetime import date
from math import isfinite
from .funnel_applicability import assess
from .market_reference import concept, key
from .cohort_evidence import source_ok, dated_record

SCHEMA = "pharmaradar.commercial.indication_funnel.v1"
UNITS = {
    "eligible_patients": "patients_RU",
    "access_fraction": "fraction_of_eligible",
    "share_fraction": "fraction_of_accessible",
    "packs_per_treated_patient_year": "pack_equivalents_per_patient_52_weeks",
    "net_rub_per_pack": "RUB_per_pack_manufacturer_net",
}
LEVELS = (("pessimistic", "0.5"), ("base", "0.7"), ("optimistic", "0.9"))
REASON = "No evidence for this exact indication, population and exposure basis."


def fact(value=None, unit=None, status="unknown", source=None, assumption=None,
         missing_reason=None):
    return {"value": value, "unit": unit, "status": status, "source": source,
            "assumption": assumption,
            "missing_reason": (missing_reason or REASON) if value is None else None}


def _stage(key, value, unit, dependencies, missing, status="conditional",
           source=None, assumption=None):
    return {"id": key, **fact(value, unit, status if value is not None else "unknown",
                             source, assumption),
            "depends_on": list(dependencies),
            "blocked_by": [x for x in dependencies if x in missing] if value is None else []}


def annual_funnel(inputs, exposure, regimen=None):
    """Reuse exposure validation; report per-stage blockers and independent coefficients.

    Inputs use market.number's verified/estimate/scenario contract. Unknowns
    are omitted from the calculation, not treated as zero. Regimen is an
    independent reference for a single exact presentation, not a patient count.
    """
    if any(k not in UNITS for k in inputs):
        raise ValueError("Unexpected funnel input")
    normalized = {}
    for k, unit in UNITS.items():
        raw = inputs.get(k)
        if raw is None:
            normalized[k] = fact(unit=unit)
        else:
            normalized[k] = {**fact(raw.get("value"), unit, raw.get("status"),
                                    raw.get("source"), raw.get("assumption") or raw.get("method")),
                             **raw, "unit": unit}
    active = {k: v for k, v in inputs.items() if v is not None}
    calc = exposure(active)
    missing = set(calc["missing"])
    dose = regimen.get("dosage_units") if regimen else None
    dose_unit = regimen.get("pack", {}).get("unit") if regimen else None
    treated = calc["treated_patient_year_equivalents"]
    volume = float(Decimal(str(treated)) * Decimal(str(dose))) if treated is not None and dose is not None else None
    if dose is None:
        missing.add("dosage_units_per_patient_52_weeks")
    deps = {
        "eligible": ("eligible_patients",),
        "access": ("eligible_patients", "access_fraction"),
        "prescriptions": ("eligible_patients", "access_fraction", "share_fraction"),
    }
    all_patient = deps["prescriptions"]
    formula = "Full 52-week equivalents; no launch timing, loading, attrition or repeat-course assumptions."
    stages = [
        _stage("eligible", calc["eligible_patients"], "patients_RU", deps["eligible"], missing,
               assumption="Exact indication cohort; not disease prevalence."),
        _stage("access", calc["accessible_patients"], "patients", deps["access"], missing,
               assumption="Eligible x access fraction."),
        _stage("prescriptions", treated, "treated_patient_year_equivalents", all_patient, missing,
               assumption="Accessible x prescribing share; full-year equivalents, not observed starts."),
        _stage("therapy_volume", volume, dose_unit or "dosage_units",
               all_patient + ("dosage_units_per_patient_52_weeks",), missing,
               source=regimen.get("source") if regimen else None, assumption=formula),
        _stage("packs", calc["packs"], "pack_equivalents",
               all_patient + ("packs_per_treated_patient_year",), missing, assumption=formula),
        _stage("manufacturer_revenue", calc["revenue_rub"], "RUB",
               all_patient + ("packs_per_treated_patient_year", "net_rub_per_pack"), missing,
               assumption="Pack equivalents x assumed/verified manufacturer net; not payer expenditure."),
    ]
    # The eligible value itself retains its input provenance.
    stages[0].update({k: normalized["eligible_patients"][k] for k in ("status", "source", "assumption", "missing_reason")})
    return {"basis": "52_week_equivalents", "status": "conditional" if all(s["value"] is not None for s in stages) else "partial",
            "inputs": normalized, "stages": stages, "calculation": calc,
            "independent_coefficients": {
                "dosage_units_per_patient_52_weeks": fact(dose, dose_unit or "dosage_units",
                    "reference_regimen" if dose is not None else "unknown",
                    regimen.get("source") if regimen else None, formula),
                "rub_per_treated_patient_year": fact(calc["rub_per_treated_patient_year"],
                    "RUB_per_patient_52_weeks", "conditional" if calc["rub_per_treated_patient_year"] is not None else "unknown",
                    assumption="Pack equivalents per patient-year x manufacturer net per pack.")},
            "first_blocked_stage": next((s["id"] for s in stages if s["value"] is None), None),
            "usable_in_financial_model": False}


def _scenario(value, assumption, source=None):
    return {"value": value, "status": "scenario", "assumption": assumption, "source": source}


def _standard_inputs():
    rationale = "Standardized illustrative exposure, not Russian market evidence or a forecast."
    return {"eligible_patients": _scenario(1000, rationale),
            "access_fraction": _scenario(.5, rationale),
            "share_fraction": _scenario(.2, rationale)}


def _published_funnel(case):
    """Keep a coherent downstream checkpoint even when upstream is unknown."""
    i, c = case["inputs"], case["calculation"]
    missing = {"eligible_patients", "access_fraction", "net_rub_per_pack"}
    source = i["modeled_systemic_therapy_patients"]["source"]
    def observed_stage(key, f, dependencies, unit=None):
        return _stage(key, f["value"], unit or f["unit"], dependencies, missing,
                      f["status"], f.get("source"), f.get("method"))
    stages = [
        _stage("eligible", None, "patients_RU", ("eligible_patients",), missing),
        observed_stage("access", i["modeled_systemic_therapy_patients"], ("published_systemic_therapy_checkpoint",)),
        observed_stage("prescriptions", i["modeled_target_patients"], ("published_target_assignment",)),
        _stage("therapy_volume", c["reference_volume_ml"], "ml", ("published_target_assignment", "reference_regimen"), missing,
               "conditional", i["reference_maintenance_packs"]["source"],
               "Published assigned patients x 52 ml of reference maintenance."),
        _stage("packs", c["pack_equivalents"], "pack_equivalents", ("published_target_assignment", "reference_regimen"), missing,
               "conditional", i["reference_maintenance_packs"]["source"],
               "Published assigned patients x 13 maintenance pack equivalents."),
        _stage("manufacturer_revenue", None, "RUB", ("net_rub_per_pack",), missing),
    ]
    # The expert 3% systemic-therapy assumption is NOT a measured access rate.
    inputs = {"eligible_patients": fact(unit=UNITS["eligible_patients"]),
              "access_fraction": fact(unit=UNITS["access_fraction"]),
              "share_fraction": {**i["modeled_target_share"], "unit": UNITS["share_fraction"],
                                 "assumption": i["modeled_target_share"]["method"]},
              "packs_per_treated_patient_year": {**i["reference_maintenance_packs"],
                    "unit": UNITS["packs_per_treated_patient_year"], "assumption": i["reference_maintenance_packs"]["method"]},
              "net_rub_per_pack": fact(unit=UNITS["net_rub_per_pack"])}
    return {"scenario_id": case["scenario_id"], "scope": case["scope"],
            "basis": "historical_published_model_52_week_maintenance_repriced",
            "population_period": case["population_period"],
            "status": "conditional_partial", "source": source, "inputs": inputs,
            "checkpoint": i["modeled_systemic_therapy_patients"],
            "checkpoint_semantics": "Modeled systemic therapy patients, not measured access or an exact selected NCT cohort.",
            "systemic_therapy_assumption": i["systemic_therapy_fraction"],
            "stages": stages, "first_blocked_stage": "eligible",
            "payer_cost_scenarios": case["payer_cost_scenarios"],
            "limitations": case["limitations"], "usable_in_financial_model": False}


def build_indication_funnel(scope, legacy_inputs, exposure, anchors, references, stress, source_market, course,
                            context=(), bases=(), snippets=()):
    selected, regimen, decisions = assess(scope, anchors, references, source_market, course,
                                          list(context), list(bases), snippets, stress)
    actual = annual_funnel(selected, exposure, regimen)
    for key, row in legacy_inputs.items():
        if key not in selected:
            actual["inputs"][key]["missing_reason"] = row["missing_reason"]
    actual["reference_scope"] = selected.get("packs_per_treated_patient_year", {}).get("reference_scope")
    actual["independent_coefficients"]["packs_per_treated_patient_year"] = actual["inputs"]["packs_per_treated_patient_year"]
    if regimen:
        actual["independent_coefficients"]["dosage_units_per_patient_52_weeks"]["reference_scope"] = actual["reference_scope"]
    # Keep per-presentation reference doses and packs, not population totals.
    reference_therapy = []
    groups = []
    for ref in references:
        if ref["role"] != "target":
            continue
        pack = ref["pack"]
        exact_packs = Decimal(ref["dosage_units"]) / Decimal(pack["units_per_pack"])
        reference_therapy.append({"inn": ref["inn"], "regimen_id": ref["regimen_id"],
            "price_registry_id": ref["price_registry_id"], "presentation": ref["presentation"],
            "dosage_units": fact(ref["dosage_units"], pack["unit"] + "_per_patient_52_weeks",
                                 "reference_regimen", ref["source"], ref["limitations"]),
            "packs": fact(float(exact_packs), UNITS["packs_per_treated_patient_year"],
                          "reference_regimen", ref["source"], ref["method"]),
            "usable_in_financial_model": False})
        cases = []
        for label, f in LEVELS:
            assumed_price = Decimal(ref["price_rub_per_pack"]) * Decimal(f)
            inputs = _standard_inputs()
            inputs["packs_per_treated_patient_year"] = _scenario(float(exact_packs), ref["method"], ref["source"])
            inputs["net_rub_per_pack"] = _scenario(float(assumed_price),
                "Hypothetical " + f + " fraction of exact target registered ceiling ex VAT; not measured net realization.",
                ref["price_source"])
            cases.append({"scenario_id": label, "hypothetical_price_fraction": f,
                          **annual_funnel(inputs, exposure, ref)})
        groups.append({"basis": "target_ceiling_stress_test", "inn": ref["inn"],
                       "regimen_id": ref["regimen_id"], "price_registry_id": ref["price_registry_id"],
                       "presentation": ref["presentation"], "scenarios": cases,
                       "usable_in_financial_model": False})
    # Comparator cost is a price-positioning sensitivity, never a target pack price.
    comp = {}
    for row in stress:
        ref = row["reference"]
        if ref["role"] == "target":
            continue
        key = (ref["inn"], ref["role"], ref["regimen_id"])
        group = comp.setdefault(key, {"basis": "comparator_annual_cost_positioning_only",
            "inn": ref["inn"], "regimen_id": ref["regimen_id"], "reference": ref,
            "scenarios": [], "usable_in_financial_model": False})
        label = dict((f, label) for label, f in LEVELS)[str(row["hypothetical_fraction"])]
        group["scenarios"].append({"scenario_id": label,
            "hypothetical_price_fraction": row["hypothetical_fraction"],
            **annual_funnel(_standard_inputs(), exposure),
            "conditional_price_positioning_rub": {"low": row["illustrative_revenue_low_rub"],
                "high": row["illustrative_revenue_high_rub"], "unit": "RUB_per_100_patient_years",
                "status": "scenario_only", "source": ref, "assumption": row["assumption"]}})
    groups.extend(comp.values())
    if not groups:
        groups.append({"basis": "insufficient_evidence", "scenarios": [
            {"scenario_id": label, **annual_funnel({}, exposure)} for label, _ in LEVELS],
            "usable_in_financial_model": False})
    # Fixed courses have a different basis: never annualize or equate an administration with a pack.
    fixed = None
    if course:
        fixed = {"basis": "one_completed_course", "status": "partial",
            "administrations_per_course": fact(course["total_reference_administrations"],
                "administrations_per_course", course["status"], course["source"], course["method"]),
            "mg_per_course": fact(course["total_reference_mg"], "mg_per_course",
                course["status"], course["source"], course["method"]),
            "packs_per_course": fact(unit="packs_per_course"),
            "net_rub_per_pack": fact(unit=UNITS["net_rub_per_pack"]),
            "total_courses": fact(unit="courses"), "manufacturer_revenue": fact(unit="RUB"),
            "blocked_by": ["eligible_patients", "access_fraction", "share_fraction", "packs_per_course", "net_rub_per_pack"],
            "usable_in_financial_model": False}
    comparator_anchors = [a for a in anchors if a["role"] != "target"]
    target_anchors = [a for a in anchors if a["role"] == "target"]
    prices = {
        "comparator": {"status": "reference_only" if comparator_anchors else "unknown", "observations": comparator_anchors},
        "registered_ceiling": {"status": "observed_not_net" if target_anchors else "unknown", "observations": target_anchors},
        "procurement": {"status": "buyer_price_not_net" if source_market["procurement_observations"] or source_market["archived_procurement"] else "unknown",
                        "observations": source_market["procurement_observations"],
                        "archived_observations": source_market["archived_procurement"]},
        "manufacturer_net": fact(unit=UNITS["net_rub_per_pack"],
                                 missing_reason="No verified manufacturer net; ceiling/comparator/buyer price cannot substitute."),
    }
    return {"schema": SCHEMA, "scope": scope, "actual": actual, "prices": prices,
            "reference_therapy": reference_therapy, "scenario_groups": groups,
            "input_assessment": decisions,
            "published_funnels": [_published_funnel(x) for x in source_market["published_scenarios"]],
            "fixed_course": fixed, "status": "partial",
            "usable_in_financial_model": False,
            "warning": "Conditional scenarios are not current market estimates; never pool indications or promote to approvals."}


def apply_cohort_estimate(funnel, cohort, exposure):
    """Populate only the preliminary eligible stage; preserve the source scope.
    Ranges use two endpoint evaluations, never an invented midpoint.
    Non-prevalent demand measures stay in cohort_estimate, not annual exposure.
    """
    # Historical programme cohorts get their own isolated funnel. Programme
    # membership is already in the denominator; never apply access a second time.
    models = []
    for model in cohort.get("published_cohort_estimates", []):
        estimate = model["estimate"]
        if estimate["value"] is None:
            continue
        inputs = {"eligible_patients": {"value": estimate["value"], "status": "estimate",
            "source": estimate["steps"], "method": "Published model target count, not current eligible stock",
            "reference_scope": model["scope"], "usable_in_financial_model": False}}
        scoped_funnel = annual_funnel(inputs, exposure)
        scoped_funnel["basis"] = "published_program_model_only"
        scoped_funnel["eligible_scope"] = model["scope"]
        scoped_funnel["programme_membership_included"] = True
        scoped_funnel["programme_membership_fraction"] = {"value": None, "status": "not_applicable", "reason": "Already conditioned on membership; do not multiply again."}
        scoped_funnel["inputs"]["access_fraction"]["missing_reason"] = "Access to the specific drug within the programme is unknown; programme membership is already included."
        scoped_funnel["stages"][0]["unit"] = "modeled_program_patients_RU"
        scoped_funnel["stages"][0]["assumption"] = "Published model target after programme membership and clinical model filters."
        scoped_funnel["stages"][1].update({"status": "unknown",
            "missing_reason": "Programme membership already included; access to the specific drug remains unknown.",
            "assumption": "Drug-specific access within programme, not a second programme-membership filter."})
        models.append({"id": model["id"], "scope": model["scope"], "status": model["status"],
                       "source": model["source"], "reconstruction": model["reconstruction"],
                       "limitations": model["limitations"], "funnel": scoped_funnel,
                       "usable_in_financial_model": False})
    funnel["published_cohort_funnels"] = models
    estimate = cohort.get("eligible_estimate")
    scope = cohort["scope"]
    if not estimate or scope["metric"] != "eligible_prevalent_patients":
        return
    actual = funnel["actual"]
    selected = {k: v for k, v in actual["inputs"].items() if v["value"] is not None}
    # A regimen coefficient remains independent; no assumption that every
    # clinically eligible patient fits a particular presentation/regimen.
    method = estimate.get("formula") or estimate["method"]
    def evaluate(value):
        return annual_funnel({**selected, "eligible_patients": {
            "value": value, "status": estimate["status"], "source": estimate["steps"],
            "method": method, "reference_scope": scope, "usable_in_financial_model": False}}, exposure)
    def retain_independent(new):
        for k, v in actual["inputs"].items():
            if k != "eligible_patients" and v["value"] is None:
                new["inputs"][k] = v
        new["independent_coefficients"] = actual["independent_coefficients"]
        for stage in new["stages"]:
            if stage["id"] == "therapy_volume":
                old = next(s for s in actual["stages"] if s["id"] == "therapy_volume")
                stage.update({"unit": old["unit"], "source": old["source"]})
                stage["blocked_by"] = [k for k in stage["blocked_by"] if k != "dosage_units_per_patient_52_weeks" or actual["independent_coefficients"][k]["value"] is None]
        new["reference_scope"] = actual.get("reference_scope")
        new["eligible_scope"] = scope
        # Dose is independently known in the old calculation; leave it independent.
        return new
    if estimate["value"] is not None:
        funnel["actual"] = retain_independent(evaluate(estimate["value"]))
    else:
        lo, hi = estimate["low"], estimate["high"]
        actual["eligible_range"] = {"low": lo, "high": hi, "unit": "patients_RU",
                                    "status": estimate["status"], "scope": scope,
                                    "source": estimate["steps"], "method": method}
        actual["range_calculations"] = {"low": retain_independent(evaluate(lo)),
                                        "high": retain_independent(evaluate(hi))}
        actual["eligible_scope"] = scope
        actual["inputs"]["eligible_patients"].update(
            {"low": lo, "high": hi, "status": "estimate_range", "source": estimate["steps"],
             "method": method, "missing_reason": "Range only; no scalar selected."})
        actual["stages"][0].update({"low": lo, "high": hi, "status": "estimate_range",
            "source": estimate["steps"], "assumption": method, "missing_reason": "Range only; see endpoint calculations.",
            "blocked_by": []})
        # Scalar calculation stays null; range endpoint blockers reflect the next missing link.
        actual["first_blocked_stage"] = actual["range_calculations"]["low"]["first_blocked_stage"]
    funnel["input_assessment"].append({"kind": "cohort_estimate", "candidate": estimate,
        "target_input": "eligible_patients", "decision": "accepted_reference",
        "reason": "Scoped preliminary eligible estimate; never approved input",
        "checks": scope, "source": estimate["steps"], "usable_in_financial_model": False})


SCOPED_MARKET_SCHEMA = "pharmaradar.commercial.scoped_market_funnel.v1"
MARKET_FIELDS = {
    "access_fraction": "fraction_of_eligible",
    "share_fraction": "fraction_of_accessible",
    "packs_per_exposure": "pack_equivalents_per_exposure",
    "dosage_units_per_exposure": "dosage_units_per_exposure",
    "net_rub_per_pack": "RUB_per_pack_manufacturer_net",
}
DEMAND_BASES = {
    "eligible_prevalent_patients": {"52_week_equivalents", "single_course"},
    "eligible_new_starts": {"single_course"},
    "eligible_episodes": {"single_course"},
    "eligible_courses": {"single_course"},
}


def _date_ok(value, as_of):
    try:
        return dated_record({"source_date": value}, date.fromisoformat(as_of))
    except (TypeError, ValueError):
        return False


def _market_scope_matches(record, scope, criteria):
    return (key(record.get("inn")) in set(scope.get("inn_terms") or []) and
            concept(record.get("indication")) == scope.get("indication") and
            record.get("territory") == "RU" and
            str(record.get("period")) == scope.get("period") and
            record.get("population_id") == scope.get("population_id") and
            record.get("criteria") == criteria and isinstance(criteria, dict) and
            scope.get("definition_status") == "source_defined_preliminary")


def _market_numeric(value, *, positive=False, fraction=False):
    try:
        return (isinstance(value, (float, int)) and not isinstance(value, bool)
                and isfinite(value) and value >= 0 and (not positive or value > 0)
                and (not fraction or value <= 1))
    except OverflowError:
        return False


def scoped_market_funnel(cohort, bundle):
    """Optional normalized local observations, not a disease-specific registry.

    No source observation is an approval. Retain competing observations and
    scope errors. Do not convert an eligible stock into annual new starts,
    an episode into a person, or a payer price into manufacturer net.
    """
    scope = cohort.get("scope") or {}
    criteria = cohort.get("criteria")
    records = [r for r in (bundle or {}).get("records", []) if isinstance(r, dict)
               and r.get("kind") == "commercial_input"
               and key(r.get("inn")) in set(scope.get("inn_terms") or [])
               and concept(r.get("indication")) == scope.get("indication")]
    audit, candidates = [], []
    for record in records:
        field = record.get("field")
        reason = None
        if not _market_scope_matches(record, scope, criteria):
            reason = "Molecule, indication, period, population or clinical scope mismatch"
        elif not source_ok(record) or not _date_ok(record.get("source_date"), scope.get("as_of")):
            reason = "Need source URL, locator, observation date, method and reviewed evidence status"
        elif not isinstance(record.get("basis"), str) or record.get("basis") not in DEMAND_BASES.get(scope.get("metric"), set()):
            reason = "Demand basis incompatible with target measure"
        elif not isinstance(field, str) or field not in MARKET_FIELDS or record.get("unit") != MARKET_FIELDS.get(field):
            reason = "Unknown field or incompatible unit"
        elif not _market_numeric(record.get("value"), positive=field in {
                "packs_per_exposure", "dosage_units_per_exposure"},
                fraction=field in {"access_fraction", "share_fraction"}):
            reason = "Invalid numeric value"
        elif field == "access_fraction" and (
                record.get("denominator_population_id") != scope.get("population_id") or
                not isinstance(record.get("numerator_population_id"), str) or
                not record["numerator_population_id"].strip() or
                record["numerator_population_id"] == scope.get("population_id")):
            reason = "Access requires explicit eligible to accessible population transition"
        elif field == "share_fraction" and (not isinstance(record.get("denominator_population_id"), str) or
                ("numerator_population_id" in record and not (isinstance(record.get("numerator_population_id"), str) and record["numerator_population_id"].strip()))):
            reason = "Share requires an explicit accessible population denominator"
        elif field in {"packs_per_exposure", "dosage_units_per_exposure", "net_rub_per_pack"} and (
                not all(isinstance(record.get(k), str) and record[k].strip()
                        for k in ("presentation_id", "regimen_id"))):
            reason = "Exact presentation and regimen identifiers required"
        elif field in {"packs_per_exposure", "dosage_units_per_exposure"} and ("distribution_id" in record or "treated_population_id" in record) and not all(
                isinstance(record.get(k), str) and record[k].strip() for k in ("distribution_id", "treated_population_id")):
            reason = "Distribution and treated denominator identifiers required"
        elif field == "dosage_units_per_exposure" and not (
                isinstance(record.get("dosage_unit"), str) and record["dosage_unit"].strip()):
            reason = "Explicit dosage unit required"
        elif field == "net_rub_per_pack" and record.get("price_basis") != "manufacturer_net":
            reason = "Ceiling, comparator and buyer prices are not manufacturer net"
        if reason:
            audit.append(dict(field=field, decision="rejected", reason=reason, record=record))
        else:
            candidates.append(record)
    bases = {r["basis"] for r in candidates}
    if len(bases) != 1:
        return dict(schema=SCOPED_MARKET_SCHEMA, scope=scope,
                    status="conflicting_demand_bases" if bases else "no_scoped_market_inputs",
                    basis=None, stages=[], inputs={}, audit=audit + [
                        dict(field=r["field"], decision="rejected",
                             reason="Multiple demand bases; choose one explicitly", record=r)
                        for r in candidates],
                    first_blocked_stage="demand_basis", usable_in_financial_model=False)
    basis = next(iter(bases))
    selected = {}
    def select(field, eligible):
        rows = [r for r in candidates if r["field"] == field]
        valid = [r for r in rows if eligible(r)]
        # Distinct values or distinct regimen/denominator identifiers are not averaged.
        dimensions = {"access_fraction": ("denominator_population_id", "numerator_population_id"),
                      "share_fraction": ("denominator_population_id", "numerator_population_id"),
                      "packs_per_exposure": ("presentation_id", "regimen_id", "distribution_id", "treated_population_id"),
                      "dosage_units_per_exposure": ("presentation_id", "regimen_id", "dosage_unit", "distribution_id", "treated_population_id"),
                      "net_rub_per_pack": ("presentation_id", "regimen_id")}[field]
        signatures = {(r["value"], *(r.get(k) for k in dimensions)) for r in valid}
        chosen = valid[0] if len(signatures) == 1 else None
        for r in rows:
            audit.append(dict(field=field, record=r, decision="accepted" if chosen and r in valid else "rejected",
                              reason="Compatible source observation" if chosen and r in valid else
                              "Conflicting values or incompatible denominator/regimen"))
        if chosen:
            selected[field] = dict(chosen, equivalent_observations=valid)
        return chosen

    access = select("access_fraction", lambda r: True)
    share = select("share_fraction", lambda r: bool(access) and
           r.get("denominator_population_id") == access.get("numerator_population_id"))
    match_distribution = lambda r: (not r.get("distribution_id") or bool(share) and
        share.get("numerator_population_id") == r.get("treated_population_id"))
    packs = select("packs_per_exposure", match_distribution)
    match_pack = lambda r: bool(packs) and all(r.get(k) == packs.get(k)
                                              for k in ("presentation_id", "regimen_id"))
    dosage = select("dosage_units_per_exposure", lambda r: match_pack(r) and match_distribution(r) and
                    all(r.get(k) == packs.get(k) for k in ("distribution_id", "treated_population_id")))
    select("net_rub_per_pack", match_pack)

    estimate = cohort.get("eligible_estimate") or {}
    eligible = estimate.get("value")
    if not _market_numeric(eligible):
        eligible = None
    period = scope.get("period")
    stock = scope.get("metric") == "eligible_prevalent_patients"
    eligible_unit = scope.get("unit")
    exposure_unit = ("treated_patient_year_equivalents" if basis == "52_week_equivalents" else
                     "completed_courses" if stock else "completed_courses_per_year")
    count_fact = dict(value=eligible, unit=eligible_unit,
                      status=estimate.get("status") if eligible is not None else "unknown",
                      source=estimate.get("steps") or None,
                      source_date=[s.get("source_date") or s.get("observation_date")
                                   for s in estimate.get("steps") or []],
                      period=period, method=estimate.get("method"),
                      low=estimate.get("low"), high=estimate.get("high"))
    evidence = {"eligible": count_fact}
    for field, unit in MARKET_FIELDS.items():
        evidence[field] = selected.get(field) or dict(value=None, unit=unit,
            status="unknown", source=None, source_date=None, period=period,
            missing_reason="No compatible dated scoped observation")
    def stage(ident, unit, dependencies, method):
        values = [evidence[k]["value"] for k in dependencies]
        value = None
        if all(v is not None for v in values):
            product = Decimal(1)
            for v in values:
                product *= Decimal(str(v))
            value = float(product)
            if not isfinite(value):
                value = None
        sources = [dict(field=k, source=evidence[k].get("source"),
                        source_date=evidence[k].get("source_date"),
                        period=evidence[k].get("period"), status=evidence[k].get("status"))
                   for k in dependencies]
        return dict(id=ident, value=value, unit=unit,
                    status="derived_estimate" if value is not None else "unknown",
                    source=sources, source_date=[s["source_date"] for s in sources],
                    period=period, method=method,
                    blocked_by=[k for k in dependencies if evidence[k]["value"] is None])
    treated = ("eligible", "access_fraction", "share_fraction")
    pack_unit = "pack_equivalents" if stock else "pack_equivalents_per_year"
    revenue_unit = "RUB" if stock else "RUB_per_year"
    stages = [
        dict(id="eligible", **count_fact, blocked_by=[] if eligible is not None else ["eligible"]),
        stage("access", eligible_unit, treated[:2], "Eligible × access fraction"),
        stage("prescriptions", exposure_unit, treated, "Accessible × prescribing share; full exposure equivalents"),
        stage("therapy_volume", (dosage or {}).get("dosage_unit", "dosage_units") + ("" if stock else "_per_year"),
              (*treated, "dosage_units_per_exposure"), "Exposure equivalents × regimen dosage units"),
        stage("packs", pack_unit, (*treated, "packs_per_exposure"), "Exposure equivalents × exact regimen pack equivalents"),
        stage("manufacturer_revenue", revenue_unit, (*treated, "packs_per_exposure", "net_rub_per_pack"),
              "Pack equivalents × manufacturer net for identical presentation"),
    ]
    # A missing independent dosage-unit observation need not block a sourced pack/revenue result.
    primary = [s for s in stages if s["id"] != "therapy_volume"]
    return dict(schema=SCOPED_MARKET_SCHEMA, scope=scope, basis=basis,
                status="conditional_estimate" if all(s["value"] is not None for s in primary) else "partial",
                stages=stages, inputs=evidence, audit=audit,
                first_blocked_stage=next((s["id"] for s in primary if s["value"] is None), None),
                usable_in_financial_model=False,
                limitation="Preliminary fixed-exposure arithmetic; not a staggered launch forecast or financial approval.")


def foreign_price_references(cohort, bundle):
    """Generic foreign comparator reference arithmetic with dated, explicit FX.

    Price remains foreign list/ex-factory/payer/retail, not Russian net. A
    source-defined clinical cohort and explicit comparable regimen are required.
    """
    scope = cohort.get("scope") or {}
    criteria = cohort.get("criteria")
    output, audit = [], []
    for r in (bundle or {}).get("records", []):
        if (not isinstance(r, dict) or r.get("kind") != "foreign_price_reference"
                or key(r.get("inn")) not in set(scope.get("inn_terms") or [])
                or concept(r.get("indication")) != scope.get("indication")):
            continue
        reason = None
        fx = r.get("fx") or {}
        if not _market_scope_matches(r, scope, criteria):
            reason = "Target cohort/indication/period mismatch"
        elif not source_ok(r) or not _date_ok(r.get("source_date"), scope.get("as_of")):
            reason = "Dated price source, locator and method required"
        elif not isinstance(r.get("basis"), str) or r["basis"] not in DEMAND_BASES.get(scope.get("metric"), set()):
            reason = "Exposure basis does not match target population"
        elif not all(isinstance(r.get(k), str) and r[k].strip() for k in (
                "comparator_inn", "country", "currency", "presentation_id", "regimen_id",
                "comparability_method", "vat_basis")):
            reason = "Comparator, country, currency, presentation, regimen and comparability required"
        elif r["country"].upper() == "RU" or r["currency"] == "RUB" or not (
                len(r["country"]) == 2 and r["country"].isascii() and r["country"].isupper() and
                len(r["currency"]) == 3 and r["currency"].isascii() and r["currency"].isupper()):
            reason = "Foreign country and original currency codes required"
        elif r.get("price_tier") not in ("list", "ex_factory", "payer", "retail") or r.get("unit") != "currency_per_pack":
            reason = "Explicit foreign price tier and pack price unit required"
        elif not _market_numeric(r.get("value"), positive=True) or not _market_numeric(r.get("packs_per_exposure"), positive=True):
            reason = "Positive pack price and comparable exposure required"
        elif not isinstance(fx, dict) or not source_ok(fx) or not _date_ok(fx.get("source_date"), scope.get("as_of")) or (
                fx.get("currency") != r["currency"] or fx.get("unit") != "RUB_per_currency_unit"
                or not _market_numeric(fx.get("value"), positive=True)):
            reason = "Explicit dated FX quote in RUB per currency unit required"
        if reason:
            audit.append(dict(decision="rejected", reason=reason, record=r))
            continue
        cost = Decimal(str(r["value"])) * Decimal(str(r["packs_per_exposure"])) * Decimal(str(fx["value"]))
        if not isfinite(float(cost)):
            audit.append(dict(decision="rejected", reason="Reference outside numeric range", record=r))
            continue
        output.append(dict(
            comparator_inn=r["comparator_inn"], country=r["country"], price_tier=r["price_tier"],
            vat_basis=r["vat_basis"], basis=r["basis"], observation=r,
            rub_per_comparable_exposure=dict(value=float(cost), unit="RUB_per_exposure",
                status="reference_only", source=[r["source"], fx["source"]],
                source_date=[r["source_date"], fx["source_date"]],
                method="Original foreign pack price × packs per comparable exposure × explicit FX",
                exposure_evidence=r.get("exposure_evidence")),
            manufacturer_net_rub_per_pack=None, usable_in_financial_model=False))
        audit.append(dict(decision="accepted_reference", record=r))
    return dict(status="reference_only" if output else "no_compatible_reference",
                observations=output, audit=audit, usable_in_financial_model=False,
                limitation="No automatic Russian price, rebate, reimbursement or commercial equivalence.")

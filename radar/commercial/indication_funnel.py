"""Additive preliminary indication funnel; never supplies approval inputs."""
from decimal import Decimal
from .funnel_applicability import assess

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

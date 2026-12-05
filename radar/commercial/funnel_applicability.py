"""Scope-aware admission of already collected preliminary evidence.

No extraction of numbers from snippets and no changes to approved inputs.
A reference regimen may supply a scoped coefficient, never population fit.
"""
from decimal import Decimal
from urllib.parse import urlsplit
from .market_reference import REGIMENS, concept, key, normalize_pack, dec

PACK_KEY = "packs_per_treated_patient_year"


def audit(kind, candidate, target, decision, reason, checks, source=None):
    return {"kind": kind, "candidate": candidate, "target_input": target,
            "decision": decision, "reason": reason, "checks": checks, "source": source,
            "usable_in_financial_model": False}


def assess(scope, anchors, references, source_market, course, context, bases, snippets, stress):
    condition = concept(scope["indication"])
    decisions, matched = [], []
    # Derive candidate coefficient only from the same target INN, exact registered
    # presentation and dated regimen reference. The price territory and regimen-source
    # territory are recorded separately; do not trust precomputed annual cost.
    for a in anchors:
        source = a.get("source") or {}
        pack = normalize_pack(a.get("presentation"))
        matching = [r for r in REGIMENS.get(condition, []) if key(a.get("inn")) == r[0]]
        valid = [r for r in matching if pack and pack["form"] == r[1]
                 and pack["strength_unit"] == r[2] and dec(pack["strength"]) == Decimal(r[3])]
        candidate = {"inn": a.get("inn"), "role": a.get("role"), "presentation": a.get("presentation"),
                     "registry_id": a.get("registry_id"), "price_source_date": a.get("source_date"),
                     "normalized_pack": pack}
        regimen_url = next((r[6] for r in valid), None)
        regimen_host = urlsplit(regimen_url).hostname if regimen_url else None
        regimen_territory = ("EU" if regimen_host and regimen_host.endswith("ema.europa.eu")
                             else "RU" if regimen_host and regimen_host.endswith("garant.ru")
                             else "unknown")
        checks = {"indication": "indexed_exact_concept" if matching else "no_matching_indexed_regimen",
                  "cohort": "reference_population_only_not_NCT",
                  "territory": "RU_registry_and_" + regimen_territory + "_regimen_reference",
                  "period": "dated_registry_receipt_and_52_week_reference" if a.get("source_date") and source.get("retrieved_at") else "missing_date",
                  "unit": "dosage_units_per_pack" if pack else "unresolved_pack",
                  "form_strength_regimen": "matched" if valid else "not_matched",
                  "identity": "target_query_exact_registration_match" if a.get("role") == "target" else "comparator_not_target"}
        if a.get("role") != "target":
            decisions.append(audit("pack", candidate, PACK_KEY, "reference_only",
                "Comparator presentation/regimen cannot establish target consumption.", checks, source))
            continue
        if not valid or not (a.get("registry_id") and a.get("registration") and a.get("source_date")
                              and source.get("url") and source.get("retrieved_at") and source.get("sha256")):
            decisions.append(audit("pack", candidate, PACK_KEY, "rejected",
                "No exact dated target pack / form / strength / indexed indication-regimen match.", checks, source))
            continue
        for inn, form, strength_unit, strength, doses, regimen, url, edition in valid:
            ref = next((r for r in references if r.get("role") == "target" and key(r.get("inn")) == inn
                        and r.get("price_registry_id") == a["registry_id"] and r.get("presentation") == a["presentation"]
                        and r.get("regimen_id") == regimen and r.get("pack") == pack
                        and r.get("exposure_weeks") == 52 and r.get("dosage_units") == doses
                        and (r.get("source") or {}).get("url") == url
                        and (r.get("source") or {}).get("edition") == edition), None)
            regimen_host = urlsplit(url).hostname or ""
            regimen_territory = ("EU" if regimen_host.endswith("ema.europa.eu")
                                 else "RU" if regimen_host.endswith("garant.ru")
                                 else "unknown")
            provenance = {"regimen": {"url": url, "edition": edition,
                                      "territory": regimen_territory},
                          "presentation": source, "presentation_effective_date": a["source_date"],
                          "price_registry_id": a["registry_id"], "registration": a["registration"]}
            value = float(Decimal(doses) / Decimal(pack["units_per_pack"]))
            population = ("Adult reference regimen" if regimen.startswith("adult_")
                          else "Fixed-dose reference only; individualized titration not established")
            if regimen_territory == "EU":
                population += "; EU product-information reference, not a Russian guideline"
            reference_scope = {"inn": a["inn"], "indication": scope["indication"], "territory": "RU",
                               "regimen_source_territory": regimen_territory,
                               "population": population, "anchor_nct": None,
                               "related_dossier_anchor_nct": scope["anchor_nct"],
                               "period": {"exposure_weeks": 52, "guideline_edition": edition,
                                          "presentation_effective_date": a["source_date"],
                                          "presentation_observed_at": source["retrieved_at"]},
                               "regimen_id": regimen, "presentation": a["presentation"],
                               "pack": pack, "price_registry_id": a["registry_id"]}
            c = {**candidate, "regimen_id": regimen, "value": value,
                 "unit": "pack_equivalents_per_patient_52_weeks", "reference_scope": reference_scope}
            if ref is None or not regimen.startswith("adult_"):
                decisions.append(audit("pack", c, PACK_KEY, "reference_only",
                    "Exact adult maintenance reference not established; fixed-dose titration or unjoined record.", checks, provenance))
                continue
            entry = audit("pack", c, PACK_KEY, "accepted_reference",
                "Exact target form, strength, pack and dated adult regimen joined; coefficient only, not selected NCT eligibility or actual consumption.", checks, provenance)
            decisions.append(entry)
            matched.append((entry, ref, {"value": value, "status": "estimate",
                "source": provenance, "method": f"{doses} dosage units in 52 weeks / {pack['units_per_pack']} units per pack.",
                "assumption": "Reference maintenance only; no loading, interruptions, wastage or population assignment.",
                "applicability": "reference_regimen_only", "reference_scope": reference_scope,
                "source_date": edition, "usable_in_financial_model": False}))

    # Multiple distinct regimens/presentations are not silently chosen, even
    # where their numeric pack counts happen to agree. Duplicate price rows
    # for exactly the same presentation and regimen are equivalent coefficients.
    distinct = {}
    for entry, ref, item in matched:
        k = (key(ref["inn"]), ref["regimen_id"], key(ref["presentation"]))
        distinct.setdefault(k, (ref, item))
    selected, regimen = {}, None
    if len(distinct) == 1:
        regimen, item = next(iter(distinct.values()))
        selected[PACK_KEY] = item
    elif len(distinct) > 1:
        for entry, _, _ in matched:
            entry["decision"] = "reference_only"
            entry["reason"] = "Multiple distinct target regimens/presentations; no single coefficient selected."

    for x in context + bases:
        decisions.append(audit("population_context", {k:x.get(k) for k in ("metric","value","unit","period","geography")},
            "eligible_patients", "reference_only",
            "Disease prevalence/incidence or historical registry sample is not exact current eligible Russian cohort.",
            {"indication":"indexed_disease_context", "cohort":"not_exact_eligible", "territory":x.get("geography") or "Russian_context_not_national_denominator",
             "period":x.get("period"), "unit":x.get("unit")}, x.get("sources") or x.get("url")))
    for x in snippets:
        targets = {"annual_incidence":"eligible_patients", "prevalence":"eligible_patients",
                   "eligible_fraction":"eligible_patients", "treatment_access":"access_fraction",
                   "treatment_duration":PACK_KEY}
        decisions.append(audit("literature_candidate", {"id":x.get("id"),"parameter":x.get("parameter"),
            "value":x.get("normalized_value")}, targets.get(x.get("parameter")), "rejected",
            "Lexical evidence candidate; normalized value, population, territory, period and unit not validated.",
            {"indication":"query_only", "cohort":"unvalidated", "territory":x.get("geography"),
             "period":None, "unit":x.get("unit")}, x.get("source")))
    for x in source_market["access_context"]:
        decisions.append(audit("access_context", {k:x.get(k) for k in ("metric","value","unit","denominator","period","geography")},
            "access_fraction", "reference_only", "Historical registry treatment fraction is not current national access among eligible patients.",
            {"indication":"indexed_disease_context","cohort":"historical_registry_sample","territory":x.get("geography"),
             "period":x.get("period"),"unit":x.get("unit")}, x.get("source")))
    for x in source_market["published_scenarios"]:
        decisions.append(audit("published_model", {"scenario_id":x["scenario_id"],"scope":x["scope"],
            "period":x["population_period"]}, "eligible_patients/access_fraction/share_fraction", "reference_only",
            "Historical modeled systemic therapy and assigned patients, retained as separate downstream checkpoint, not observed current inputs.",
            {"indication":x["scope"]["indication"],"cohort":x["scope"]["population"],"territory":x["scope"]["geography"],
             "period":x["population_period"],"unit":"modeled_patients_and_fractions"}, x["inputs"]["modeled_target_patients"]["source"]))
    for a in anchors:
        decisions.append(audit("ceiling_price", {"inn":a["inn"],"role":a["role"],"value":a["value_rub"],"unit":a["unit"],"registry_id":a["registry_id"]},
            "net_rub_per_pack", "reference_only", "Registered ceiling or comparator price, not manufacturer net.",
            {"indication":"dossier_query_scope_not_price_indication","cohort":"not_price_specific","territory":"RU",
             "period":a["source_date"],"unit":a["unit"]}, a["source"]))
    for x in source_market["procurement_observations"] + source_market["archived_procurement"]:
        o = x.get("observation", x)
        decisions.append(audit("procurement", {"inn":o.get("inn"),"contract_number":o.get("contract_number"),
            "value":o.get("unit_price_rub"),"unit":o.get("unit"),"role":x.get("role")},
            "net_rub_per_pack", "reference_only", "Buyer contract price/volume; indication, channel deductions and manufacturer realization not established.",
            {"indication":"unconfirmed","cohort":"unknown","territory":"RU","period":o.get("signed_date"),"unit":o.get("unit")},
            x.get("source") or o.get("source")))
    for x in stress:
        decisions.append(audit("price_stress", {"inn":x["reference"]["inn"],"fraction":x["hypothetical_fraction"]},
            "net_rub_per_pack","reference_only","Hypothetical fraction, not measured realization.",
            {"indication":"dossier_reference","cohort":"hypothetical","territory":"RU_reference",
             "period":"52_week_sensitivity","unit":"fraction_of_reference_cost"}, x["reference"]))
    if course:
        decisions.append(audit("fixed_course", {"nct":course["nct"],"administrations":course["total_reference_administrations"],
            "mg":course["total_reference_mg"]}, PACK_KEY, "reference_only",
            "Exact trial course, not Russian annual maintenance or packaging; retain per-course quantities only.",
            {"indication":scope["indication"],"cohort":"exact_trial_reference_not_RU_eligible","territory":"trial_not_RU_market",
             "period":"24_weeks_plus_loading","unit":"administrations_and_mg_not_packs"}, course["source"]))
    return selected, regimen, decisions

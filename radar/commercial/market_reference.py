"""Source-indexed reference arithmetic, never approved financial inputs."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP
import re

AD = "https://base.garant.ru/410443713/"
PAH = "https://base.garant.ru/410482488/3e22e51c74db8e0b182fad67b502e640/"
HBV = "https://base.garant.ru/411274117/"
EMA_FORXIGA = "https://www.ema.europa.eu/en/documents/product-information/forxiga-epar-product-information_en.pdf"
CHECKED = "2026-12-03"
ALIASES = {"type 2 diabetes": "type2 diabetes",
           "type 2 diabetes mellitus": "type2 diabetes",
           "diabetes mellitus, type 2": "type2 diabetes",
           "diabetes mellitus type 2": "type2 diabetes",
           "сахарный диабет 2 типа": "type2 diabetes",
           "сахарный диабет 2-го типа": "type2 diabetes",
           "сахарный диабет ii типа": "type2 diabetes",
           "сд2": "type2 diabetes",
           "type ii diabetes mellitus": "type2 diabetes",
           "t2dm": "type2 diabetes",
           "muscular atrophy, spinal": "spinal muscular atrophy",
           "spinal muscular atrophy (sma)": "spinal muscular atrophy",
           "спинальная мышечная атрофия": "spinal muscular atrophy",
           "pah": "pulmonary arterial hypertension",
           "легочная артериальная гипертензия": "pulmonary arterial hypertension",
           "atopic dermatitis (ad)": "atopic dermatitis",
           "атопический дерматит": "atopic dermatitis",
           "hepatitis b, chronic": "chronic hepatitis b",
           "chronic hepatitis b virus infection": "chronic hepatitis b",
           "hepatitis b chronic infection": "chronic hepatitis b",
           "hepatitis b chronic": "chronic hepatitis b",
           "хронический вирусный гепатит в": "chronic hepatitis b"}

def key(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())

def concept(value):
    return ALIASES.get(key(value), key(value))

def select_distinct(groups, limit):
    """Display selection only: never combine NCT lists or patient cohorts."""
    chosen, deferred, seen = [], [], {}
    for group in groups:
        k = concept(group["condition"])
        if k in seen:
            deferred.append({**group, "defer_reason": "synonym_scope_already_selected",
                             "representative": seen[k]})
        elif len(chosen) >= limit:
            deferred.append({**group, "defer_reason": "bounded_search"})
        else:
            chosen.append(group)
            seen[k] = group["condition"]
    return chosen, deferred

def dec(value):
    try:
        x = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return x if x.is_finite() and x > 0 else None

def rub(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

def normalize_pack(presentation):
    """Strict single-strength observed tablet/syringe layouts; reject ambiguity."""
    p = re.sub(r"(?<=\d),(?=\d)", ".", key(presentation))
    if any(x in p for x in ("+", ";", "комплект", "набор", "капсул", "диспергируем")):
        return None
    tab = re.fullmatch(r"(таблетки(?: с пролонгированным высвобождением)?(?:, [а-я ]+)*),\s*(\d+(?:\.\d+)?)\s*(мг|мкг),\s*(\d+(?:\.0+)?)\s*шт\.\s*[—–-]\s*(?:блистер\w*|упаковк\w* ячейков\w* контурн\w*|контурн\w* ячейков\w* упаковк\w*|банк\w*(?: полимерн\w*)?|флакон\w*)\s*\((\d+)\)\s*[—–-]\s*пачк\w* картонн\w*", p)
    if tab:
        strength, count, blister_units = dec(tab[2]), dec(tab[4]), dec(tab[5])
        if (any(x is None for x in (strength,count,blister_units)) or
                count != count.to_integral_value() or blister_units != blister_units.to_integral_value() or
                blister_units <= 0 or count <= 0 or count % blister_units != 0):
            return None
        return {"form": "extended_release_tablet" if "пролонгированным" in tab[1] else "tablet",
                "strength": str(strength), "strength_unit": tab[3],
                "units_per_pack": int(count), "units_per_blister": int(blister_units),
                "blisters_per_pack": int(count / blister_units), "unit": "tablet"}
    sy = re.fullmatch(r"(?:раствор для подкожного введения,\s*)?(\d+(?:\.\d+)?)\s*мг/мл,\s*(\d+(?:\.\d+)?)\s*мл\s*[—–-]\s*шприц\w*(?: с системой защиты)?\s*\((\d+)\)(?:\s*[—–-]\s*пачк\w* картонн\w*)?", p)
    if sy:
        concentration, ml, count = (dec(x) for x in sy.groups())
        if any(x is None for x in (concentration,ml,count)):
            return None
        return {"form": "subcutaneous_syringe", "strength": str(concentration * ml),
                "strength_unit": "мг", "units_per_pack": int(count), "unit": "syringe"}
    return None

# Adult reference exposures, not individualized regimens or target cohort assignments.
REGIMENS = {
    "atopic dermatitis": [
        ("дупилумаб", "subcutaneous_syringe", "мг", 300, 26, "adult_300mg_every_2_weeks", AD, "2024-06-27"),
        ("упадацитиниб", "extended_release_tablet", "мг", 15, 364, "adult_15mg_daily", AD, "2024-06-27"),
        ("упадацитиниб", "extended_release_tablet", "мг", 30, 364, "adult_30mg_daily", AD, "2024-06-27")],
    "pulmonary arterial hypertension": [
        ("селексипаг", "tablet", "мкг", 200, 728, "fixed_200mcg_twice_daily_reference_only", PAH, "2024"),
        ("селексипаг", "tablet", "мкг", 800, 728, "fixed_800mcg_twice_daily_reference_only", PAH, "2024"),
        ("мацитентан", "tablet", "мг", 10, 364, "adult_10mg_daily", PAH, "2024")],
    "type2 diabetes": [
        ("дапаглифлозин", "tablet", "мг", 10, 364, "adult_10mg_daily", EMA_FORXIGA, "2026-03-12")],
    "heart failure": [
        ("дапаглифлозин", "tablet", "мг", 10, 364, "adult_10mg_daily", EMA_FORXIGA, "2026-03-12")],
    "chronic kidney disease": [
        ("дапаглифлозин", "tablet", "мг", 10, 364, "adult_10mg_daily", EMA_FORXIGA, "2026-03-12")],
}

CLINICAL_FILTERS = {
    "type2 diabetes": [{
        "inn_aliases": ["дапаглифлозин", "dapagliflozin", "forxiga"],
        "filters": [
            {"filter": "age", "description": "Adults and children aged 10 years and above",
             "source": {"url": EMA_FORXIGA, "edition": "2026-03-12", "territory": "EU", "locator": "section 4.1"},
             "method": "EU product-information indication text.",
             "assumption": "Russian age distribution for E11 is not supplied; this criterion is not applied numerically."},
            {"filter": "glycemic_control", "description": "Insufficiently controlled type 2 diabetes; adjunct to diet and exercise",
             "source": {"url": EMA_FORXIGA, "edition": "2026-03-12", "territory": "EU", "locator": "section 4.1"},
             "method": "EU product-information indication text.",
             "assumption": "No national share meeting this criterion is available in the matched denominator."},
            {"filter": "treatment_line", "description": "Monotherapy when metformin is inappropriate due to intolerance, or add-on to other glucose-lowering therapy",
             "source": {"url": EMA_FORXIGA, "edition": "2026-03-12", "territory": "EU", "locator": "section 4.1"},
             "method": "EU product-information indication text.",
             "assumption": "Treatment-line and metformin-intolerance prevalence are not jointly quantified for the Russian E11 population."},
            {"filter": "renal_function", "description": "For T2DM, glucose-lowering efficacy is reduced below GFR 45 mL/min; initiation is not recommended below GFR 25 mL/min",
             "source": {"url": EMA_FORXIGA, "edition": "2026-03-12", "territory": "EU", "locator": "sections 4.2 and 4.4"},
             "method": "EU product-information renal-function guidance.",
             "assumption": "No same-period Russian joint distribution by E11 and GFR is available; no exclusion fraction is applied."},
        ],
    }],
}


def reference_costs(indication, anchors):
    """52-week cost; fractional pack-equivalents separate from whole packs."""
    rows = []
    for anchor in anchors:
        pack = normalize_pack(anchor.get("presentation"))
        price = dec(anchor.get("value_rub"))
        if not pack or price is None:
            continue
        anchor["normalized_pack"] = pack
        anchor["rub_per_dosage_unit_at_ceiling"] = rub(price / pack["units_per_pack"])
        for inn, form, unit, strength, doses, regimen, url, edition in REGIMENS.get(concept(indication), []):
            if (key(anchor["inn"]) != inn or pack["form"] != form
                    or pack["strength_unit"] != unit or dec(pack["strength"]) != Decimal(str(strength))):
                continue
            packs = Decimal(doses) / pack["units_per_pack"]
            whole = packs.to_integral_value(rounding=ROUND_CEILING)
            rows.append({"status": "scenario_only", "kind": "reference_52_week_ceiling_expenditure",
                "inn": anchor["inn"], "role": anchor["role"], "regimen_id": regimen,
                "price_registry_id": anchor["registry_id"], "presentation": anchor["presentation"],
                "pack": pack, "price_rub_per_pack": str(price), "dosage_units": doses,
                "exposure_weeks": 52, "pack_equivalents": str(packs.quantize(Decimal("0.000001"))),
                "whole_packs_if_purchased_for_one_patient": int(whole),
                "rub_per_patient_52_weeks": rub(price * Decimal(doses) / pack["units_per_pack"]),
                "rub_whole_packs": rub(price * whole),
                "source": {"url": url, "edition": edition,
                           "territory": "EU" if "ema.europa.eu" in url else "RU",
                           "document_type": "product_information" if "ema.europa.eu" in url else "clinical_guideline",
                           "index_checked_date": CHECKED, "retrieved_at": None},
                "price_source": anchor["source"], "price_source_date": anchor["source_date"],
                "method": "52 weeks; dosage units / pack count times observed ceiling excluding VAT.",
                "limitations": "Not individualized dosing or complete combination therapy. Excludes loading, titration, wastage and interruptions. Fixed selexipag doses illustrative; titrate clinically. Not target net price.",
                "usable_as_target_net_price": False})
    return rows

def cost_ranges(rows):
    """Extrema within SAME drug, regimen and role; never cross-drug."""
    groups = {}
    for row in rows:
        groups.setdefault((row["inn"], row["role"], row["regimen_id"]), []).append(row)
    output = []
    for (inn, role, regimen), items in groups.items():
        items.sort(key=lambda x: Decimal(x["rub_per_patient_52_weeks"]))
        low, high = items[0], items[-1]
        output.append({"inn": inn, "role": role, "regimen_id": regimen, "status": "scenario_only",
            "metric": "reference_52_week_ceiling_expenditure", "low_rub": low["rub_per_patient_52_weeks"],
            "high_rub": high["rub_per_patient_52_weeks"], "low_anchor": low["price_registry_id"],
            "high_anchor": high["price_registry_id"], "anchor_count": len(items),
            "limitations": "Observed extrema; not statistical interval, net price or complete market census."})
    return output

def commercial_sensitivity(ranges, target=Decimal("100000000")):
    """Explicit stress test, not a forecast or an empirical discount."""
    out = []
    for ref in ranges:
        basis = ("hypothetical_net_fraction_of_target_ceiling" if ref["role"] == "target" else
                 "hypothetical_target_net_patient_year_fraction_of_comparator_ceiling_cost")
        for f in (Decimal(".5"), Decimal(".7"), Decimal(".9")):
            lo, hi = Decimal(ref["low_rub"]) * f, Decimal(ref["high_rub"]) * f
            if lo <= 0 or hi <= 0:
                continue
            out.append({"status": "scenario_only", "basis": basis, "reference": ref,
                "assumption": "Analytical stress test only; not measured realization, share or therapeutic equivalence.",
                "hypothetical_fraction": str(f), "hypothetical_rub_per_treated_patient_year_low": rub(lo),
                "hypothetical_rub_per_treated_patient_year_high": rub(hi),
                "illustrative_treated_patient_years": 100,
                "illustrative_funnel": {"eligible_patients": 1000, "access_fraction": "0.5",
                    "accessible_patients": 500, "share_fraction": "0.2", "treated_patient_years": 100,
                    "assumption": "Standardized hypothetical cohort, access and share, not evidence."},
                "illustrative_revenue_low_rub": rub(lo * 100), "illustrative_revenue_high_rub": rub(hi * 100),
                "illustrative_revenue_target_rub": str(target),
                "treated_patient_years_required_low": int((target / hi).to_integral_value(rounding=ROUND_CEILING)),
                "treated_patient_years_required_high": int((target / lo).to_integral_value(rounding=ROUND_CEILING)),
                "illustrative_eligible_patients_required_low": int((target / hi).to_integral_value(rounding=ROUND_CEILING)) * 10,
                "illustrative_eligible_patients_required_high": int((target / lo).to_integral_value(rounding=ROUND_CEILING)) * 10,
                "eligible_patients": None, "access_fraction": None, "share_fraction": None,
                "target_pack_price": None, "usable_in_financial_model": False})
    return out

def population_bases(indication):
    """Historical disease observations, not current eligible patients."""
    c = concept(indication)
    if c == "atopic dermatitis":
        rate, pop = Decimal("384.7"), Decimal("146713743")
        return [{"status": "estimate_context_only", "metric": "recorded_disease_cases",
            "value": int((rate * pop / 100000).quantize(Decimal("1"), rounding=ROUND_HALF_UP)),
            "unit": "estimated_recorded_cases", "geography": "RU", "period": "2022",
            "rate_per_100000": str(rate), "denominator": int(pop),
            "sources": [{"url": AD, "edition": "2024-06-27", "section": "1.3"},
                        {"url": "https://roschart.ru/dataset/bul-mo-2023-1-ocenka-chislennosti-postoyannogo-naseleniya-po",
                         "source_date": None, "publisher": "Rosstat data via Roschart",
                         "period": "2022 average annual population",
                         "official_catalog": "https://rosstat.gov.ru/compendium/document/13283"}],
            "method": "384.7 recorded cases per 100000 times 146713743 mean population / 100000.",
            "limitations": "Approximate all-age historical recorded cases; reporting geography/denominator may differ. Not adult, moderate/severe, eligible, treated or current count.",
            "index_checked_date": CHECKED, "usable_as_eligible_population": False}]
    if c == "pulmonary arterial hypertension":
        return [{"status": "observed_context_only", "metric": "newly_diagnosed_PAH_registry_sample",
            "value": 740, "unit": "registry_participants", "geography": "RU_registry_centres",
            "period": "2012-01-01/2019-01-01", "sources": [
                {"url": "https://base.garant.ru/410482488/", "edition": "2024", "section": "1.3"},
                {"url": "https://pubmed.ncbi.nlm.nih.gov/32626754/", "source_date": "2020"}],
            "method": "PAH-only newly diagnosed registry subgroup cited in 2024 guideline.",
            "limitations": "Historical registry sample, not national prevalence, current patients or target eligibility.",
            "index_checked_date": CHECKED, "usable_as_eligible_population": False}]
    if c == "chronic hepatitis b":
        return [{"status": "observed_context_only", "metric": "new_diagnoses_incidence",
            "value": 8.4, "unit": "cases_per_100000_population", "geography": "RU", "period": "2023",
            "sources": [{"url": HBV, "edition": "2024", "section": "1.3"}],
            "method": "National reported incidence in Russian guideline.",
            "limitations": "New diagnoses, not prevalence, treated patients, noncirrhotic stable-NA subgroup or eligible courses.",
            "index_checked_date": CHECKED, "usable_as_eligible_population": False}]
    return []

def trial_course(row):
    """Exact published trial regimen, separate from price or annual model."""
    if (concept(row["indication"]) != "chronic hepatitis b"
            or row["anchor_nct"] not in {"NCT05630820", "NCT05630807"}):
        return None
    cohort = (row.get("discovery") or {}).get("cohort") or {}
    if not any(key(i.get("name")) == "bepirovirsen" for i in cohort.get("interventions", [])
               if isinstance(i,dict)):
        return None
    return {"status": "observed_trial_regimen", "kind": "fixed_course", "nct": row["anchor_nct"],
            "weekly_dose_mg": 300, "weeks": 24, "scheduled_weekly_administrations": 24,
            "additional_loading_administrations": 2, "total_reference_administrations": 26,
            "total_reference_mg": 7800, "pack_count": None, "net_price": None,
            "source": {"url": "https://pubmed.ncbi.nlm.nih.gov/42206582/", "source_date": "2026-05-28",
                       "loading_detail_url": "https://gi.org/journals-publications/ebgi/kwo_aug2026/",
                       "loading_detail_date": "2026-08", "index_checked_date": CHECKED},
            "method": "24 scheduled weekly 300 mg administrations plus two additional 300 mg loading administrations. Administration is not injection or pack count.",
            "limitations": "Published B-Well regimen, not approved Russian label or repeat annual therapy. Pack and net price unknown.",
            "illustrative_courses": 100, "illustrative_administrations": 2600,
            "illustrative_revenue_target_rub": "100000000",
            "required_net_rub_per_course_for_illustrative_target": "1000000.00",
            "threshold_assumption": "100 hypothetical completed courses; target divided by course count. Not price or market estimate.",
            "usable_in_financial_model": False}

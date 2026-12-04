"""Explicit reviewed body-adjusted and fixed-combination exposure extensions."""
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
from .regimen_exposure import convert, decimal_text, evidence, key, number, text

BODY_UNITS = {"per_kg": "kg", "per_m2": "m2"}


def body_dose(phase, record, as_of):
    basis = phase.get("dose_basis", "fixed")
    unit = text(phase, "dose_unit")
    dose = number(phase.get("dose"))
    if basis == "fixed":
        if "dose_cap" in phase or "dose_cap_unit" in phase:
            raise ValueError("A fixed dose cannot silently use a body-adjusted cap")
        return dose, unit, None
    if basis not in BODY_UNITS:
        raise ValueError("Unknown dose basis")
    measures = record.get("body_measures")
    if not isinstance(measures, dict):
        raise ValueError("Explicit body measure mapping required")
    profile = measures.get(BODY_UNITS[basis])
    if (not evidence(profile, as_of) or profile.get("unit") != BODY_UNITS[basis]
            or profile.get("scope_confirmed") is not True
            or not all(profile.get(k) == record.get(k) and record.get(k) is not None
                       for k in ("population_id", "criteria", "territory", "period"))):
        raise ValueError("Need a dated body measure for the exact reviewed population")
    text(profile, "profile_id")
    with localcontext() as ctx:
        ctx.prec = 60
        amount = dose * number(profile.get("value"))
        if "dose_cap" in phase or "dose_cap_unit" in phase:
            amount = min(amount, convert(number(phase.get("dose_cap")), text(phase, "dose_cap_unit"), unit))
        # Do not round a fractional dose or infer a weight/BSA relationship.
        amount = number(decimal_text(amount))
    return amount, unit, profile


def component_map(rows, as_of):
    if not isinstance(rows, list) or not 2 <= len(rows) <= 8:
        raise ValueError("Expected 2..8 explicitly sourced active ingredients")
    result = {}
    for row in rows:
        if not evidence(row, as_of):
            raise ValueError("Each component needs dated evidence")
        name = key(text(row, "inn"))
        if "+" in name or name in result:
            raise ValueError("Duplicate or composite component identity")
        result[name] = row
    return result


def normalize(record, as_of):
    """Adapt only explicit extensions to the existing fixed-schedule arithmetic.

    Weight/BSA results are representative references, not cohort averages.
    Combination doses must imply exactly the same whole physical units.
    """
    pack, regimen = record.get("pack"), record.get("regimen")
    if not isinstance(pack, dict) or not isinstance(regimen, dict):
        return record, None
    phases = regimen.get("phases")
    if not isinstance(phases, list):
        return record, None
    combination = "components" in pack or "component_inns" in record or "+" in key(record.get("inn"))
    extended = combination or any(isinstance(p, dict) and any(k in p for k in (
        "dose_basis", "dose_cap", "dose_cap_unit", "component_doses")) for p in phases)
    if not extended:
        return record, None
    prepared = deepcopy(record)
    info = dict(body_profiles=[], component_phases=[], representative_only=False)
    if combination:
        if record.get("component_identity_confirmed") is not True or regimen.get("consumption_policy") != "whole_unit_exact":
            raise ValueError("Combination requires verified component identities and whole-unit policy")
        if "strength_per_unit" in pack or "strength_unit" in pack:
            raise ValueError("Combination pack cannot have an ambiguous aggregate strength")
        components = component_map(pack.get("components"), as_of)
        declared = record.get("component_inns")
        if not isinstance(declared, list) or not all(isinstance(n, str) and n.strip() for n in declared):
            raise ValueError("Explicit component INNs required")
        composite = [key(n) for n in text(record, "inn").split("+")]
        if (len(composite) != len(components) or len(declared) != len(components)
                or set(composite) != set(components) or {key(n) for n in declared} != set(components)):
            raise ValueError("Composite INN, declared identities and pack components disagree")
        prepared["pack"].update(strength_per_unit=1, strength_unit="unit")
    for idx, phase in enumerate(phases):
        if not isinstance(phase, dict):
            raise ValueError("Invalid phase")
        dest = prepared["regimen"]["phases"][idx]
        if phase.get("kind") == "rest":
            if any(k in phase for k in ("dose_basis", "dose_cap", "dose_cap_unit", "component_doses")):
                raise ValueError("Rest phase cannot contain dose instructions")
            continue
        if phase.get("kind") != "scheduled":
            raise ValueError("Unknown phase kind")
        if combination:
            if any(k in phase for k in ("dose", "dose_unit", "dose_basis", "dose_cap", "dose_cap_unit")):
                raise ValueError("Combination phase must specify each component, not aggregate dose")
            doses = component_map(phase.get("component_doses"), as_of)
            if set(doses) != set(components):
                raise ValueError("Dose components do not match pack")
            counts, details = set(), []
            for name, comp in components.items():
                dose, unit, profile = body_dose(doses[name], record, as_of)
                target = text(comp, "strength_unit")
                amount = convert(dose, unit, target)
                ratio = Fraction(amount) / Fraction(number(comp.get("strength_per_unit")))
                counts.add(ratio)
                details.append(dict(inn=comp["inn"], dose_per_administration=decimal_text(amount), unit=target))
                if profile is not None:
                    info["body_profiles"].append(profile)
            if len(counts) != 1 or next(iter(counts)).denominator != 1:
                raise ValueError("Component dose ratios do not match whole physical units")
            dest.update(dose=next(iter(counts)).numerator, dose_unit="unit")
            info["component_phases"].append(dict(phase_index=idx, components=details))
        else:
            if "component_doses" in phase:
                raise ValueError("Component doses require an explicit combination pack")
            amount, unit, profile = body_dose(phase, record, as_of)
            dest.update(dose=decimal_text(amount), dose_unit=unit)
            if profile is not None:
                info["body_profiles"].append(profile)
    info["representative_only"] = bool(info["body_profiles"])
    info["combination"] = combination
    return prepared, info


def enrich(result, info):
    if info is None:
        return result
    result["representative_only"] = info["representative_only"]
    result["body_profiles"] = info["body_profiles"]
    if info["combination"]:
        result["dosage_unit"] = "combination_presentation_units"
        totals = {}
        for phase in info["component_phases"]:
            detail = result["phases"][phase["phase_index"]]
            detail["component_doses"] = phase["components"]
            for comp in phase["components"]:
                k = (comp["inn"], comp["unit"])
                totals[k] = totals.get(k, Decimal(0)) + Decimal(comp["dose_per_administration"]) * detail["administrations"]
        result["component_quantities"] = [dict(inn=k[0], unit=k[1], quantity=decimal_text(v)) for k, v in totals.items()]
    return result

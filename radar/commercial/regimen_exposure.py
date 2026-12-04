"""Drug-independent, reviewed single-presentation exposure arithmetic.

Never infers a clinical regimen, authorisation, pack equivalence or net price.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_CEILING, localcontext
import json
import re
from urllib.parse import urlsplit
from .market_reference import concept

SCHEMA = "pharmaradar.commercial.regimen_exposure.v1"
MASS = {"g": Decimal(1000), "mg": Decimal(1), "mcg": Decimal("0.001")}
OTHER = {"IU", "mL", "unit", "tablet", "capsule", "dose"}
POLICIES = {"whole_unit_exact", "discard_remainder", "divisible_reusable"}


def key(s):
    return " ".join(str(s or "").casefold().replace("ё", "е").split())


def number(x):
    if isinstance(x, bool) or not isinstance(x, (str, int, float)):
        raise ValueError("Expected positive quantity")
    try:
        v = Decimal(str(x))
    except InvalidOperation as exc:
        raise ValueError("Invalid quantity") from exc
    if not v.is_finite() or not 0 < v <= Decimal("1000000000000") or v.as_tuple().exponent < -12:
        raise ValueError("Quantity outside supported precision or range")
    return v


def integer(x, limit):
    v = number(x)
    if v != v.to_integral_value() or v > limit:
        raise ValueError("Expected bounded integer")
    return int(v)


def stamp(s, as_of, *, legacy=False):
    if not isinstance(s, str):
        return False
    try:
        if len(s) == 4 and s.isascii() and s.isdecimal():
            return 1900 <= int(s) <= as_of.year
        if len(s) == 7:
            return date.fromisoformat(s + "-01") <= as_of
        if legacy and len(s) == 10 and s[2] == s[5] == ".":
            return datetime.strptime(s, "%d.%m.%Y").date() <= as_of
        return date.fromisoformat(s) <= as_of
    except ValueError:
        return False


def evidence(r, as_of):
    s = r.get("source") if isinstance(r, dict) else None
    if not isinstance(s, dict) or not all(isinstance(s.get(k), str) and s[k].strip() for k in ("url", "locator")):
        return False
    u = urlsplit(s["url"])
    return (u.scheme == "https" and bool(u.hostname) and not u.username and not u.password
            and r.get("status") in ("verified", "estimate") and stamp(r.get("source_date"), as_of)
            and isinstance(r.get("method"), str) and bool(r["method"].strip()))


def text(r, name):
    s = r.get(name)
    if not isinstance(s, str) or not s.strip():
        raise ValueError("Missing " + name)
    return s.strip()


def convert(v, source, target):
    if source in MASS and target in MASS:
        return v * MASS[source] / MASS[target]
    if source == target and source in OTHER:
        return v
    raise ValueError("Incompatible dose/strength units; no mass, activity or volume inference")


def ceil(v):
    return v.to_integral_value(rounding=ROUND_CEILING)


def decimal_text(v):
    s = format(v, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def calculate(record, as_of):
    if "exposure_distribution" in record:
        from .exposure_mix import calculate_mix
        return calculate_mix(record, as_of)
    from .extended_regimen import normalize, enrich
    prepared, info = normalize(record, as_of)
    return enrich(_calculate_fixed(prepared, as_of), info)


def _calculate_fixed(record, as_of):
    """Phases start at their first day; explicit rest phases cover all gaps."""
    regimen, pack = record.get("regimen"), record.get("pack")
    if not all(evidence(r, as_of) for r in (record, regimen, pack)):
        raise ValueError("Dated source, locator and method required for regimen and pack")
    if record.get("clinical_scope_confirmed") is not True or pack.get("presentation_verified") is not True:
        raise ValueError("Clinical scope and exact presentation must be explicitly verified")
    text(record, "regimen_id"); text(record, "presentation_id")
    text(pack, "form"); text(pack, "unit_kind"); text(pack, "presentation")
    if text(regimen, "route") != text(pack, "route"):
        raise ValueError("Regimen/pack route mismatch")
    unit = text(pack, "strength_unit")
    strength = number(pack.get("strength_per_unit"))
    per_pack = integer(pack.get("units_per_pack"), 100000)
    policy = text(regimen, "consumption_policy")
    if policy not in POLICIES or (policy != "whole_unit_exact" and regimen.get("consumption_policy_verified") is not True):
        raise ValueError("Explicit verified splitting/reuse/discard policy required")
    basis = text(record, "basis")
    horizon = integer(regimen.get("days"), 3660)
    if basis not in {"single_course", "52_week_equivalents"} or (basis == "52_week_equivalents" and horizon != 364):
        raise ValueError("Incompatible exposure horizon")
    phases = regimen.get("phases")
    if not isinstance(phases, list) or not 1 <= len(phases) <= 64:
        raise ValueError("Expected bounded explicit phases")
    details, elapsed, doses, administered, consumed = [], 0, 0, Decimal(0), Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 40
        for phase in phases:
            if not evidence(phase, as_of):
                raise ValueError("Each phase needs a dated source")
            days = integer(phase.get("days"), 3660)
            if phase.get("kind") == "rest":
                if any(k in phase for k in ("dose", "dose_unit", "interval_hours", "administrations")):
                    raise ValueError("Rest phase cannot have administrations")
                count, dose, used = 0, Decimal(0), Decimal(0)
            elif phase.get("kind") == "scheduled":
                hours = integer(phase.get("interval_hours"), 87600)
                count = (days * 24 + hours - 1) // hours
                dose = convert(number(phase.get("dose")), text(phase, "dose_unit"), unit)
                per_dose = dose / strength
                if policy == "whole_unit_exact" and per_dose != per_dose.to_integral_value():
                    raise ValueError("Nonintegral dose cannot use indivisible presentation")
                used = ceil(per_dose) if policy == "discard_remainder" else per_dose
                if "administrations" in phase and integer(phase["administrations"], 100000) != count:
                    raise ValueError("Administration count disagrees with phase schedule")
            else:
                raise ValueError("Unsupported phase kind; no inferred regimen")
            details.append(dict(start_day=elapsed, end_day_exclusive=elapsed+days, administrations=count,
                                dose_per_administration=decimal_text(dose), dose_unit=unit, units_consumed=decimal_text(used*count),
                                source=phase["source"], source_date=phase["source_date"]))
            elapsed += days; doses += count; administered += count*dose; consumed += count*used
        if elapsed != horizon or not doses:
            raise ValueError("Phases must cover complete exposure horizon with at least one dose")
        packs = consumed / per_pack
        return dict(days=horizon, administrations=doses, administered_quantity=decimal_text(administered),
                    dosage_unit=unit, presentation_units_consumed=decimal_text(consumed),
                    discarded_quantity=decimal_text(consumed*strength-administered) if policy == "discard_remainder" else "0",
                    pack_equivalents=decimal_text(packs), whole_packs_for_one_exposure=int(ceil(packs)), phases=details)


def build_regimen_exposure(cohort, bundle, anchors=()):
    scope = cohort.get("scope") or {}; criteria = cohort.get("criteria")
    records = [r for r in (bundle or {}).get("records", []) if isinstance(r, dict) and r.get("kind") == "regimen_pack"
               and key(r.get("inn")) in set(scope.get("inn_terms") or []) and concept(r.get("indication")) == concept(scope.get("indication"))]
    observations, audit, derived = [], [], []
    for r in records:
        try:
            today = date.fromisoformat(scope["as_of"])
            if (scope.get("definition_status") != "source_defined_preliminary" or r.get("territory") != "RU"
                    or str(r.get("period")) != scope.get("period") or r.get("population_id") != scope.get("population_id")
                    or not isinstance(criteria, dict) or r.get("criteria") != criteria
                    or (r.get("basis") == "52_week_equivalents" and scope.get("metric") != "eligible_prevalent_patients")):
                raise ValueError("Regimen does not match defined clinical population and demand basis")
            result = calculate(r, today)
            prices = []
            pack = r["pack"]
            for anchor in anchors:
                if (anchor.get("role") != "target" or anchor.get("kind") != "registered_ceiling"
                        or anchor.get("status") != "observed_not_net" or key(anchor.get("inn")) != key(r["inn"])
                        or not all(isinstance(pack.get(k), str) and pack[k].strip() and pack[k] == anchor.get(k)
                                   for k in ("registration", "registry_id", "presentation"))
                        or not stamp(anchor.get("source_date"), today, legacy=True)):
                    continue
                receipt = anchor.get("source") or {}
                if not all(isinstance(receipt.get(k), str) and receipt[k].strip() for k in ("url", "sha256", "retrieved_at")) or not re.fullmatch(r"[0-9a-f]{64}", receipt["sha256"]):
                    continue
                try:
                    p = number(anchor.get("value_rub"))
                except ValueError:
                    continue
                prices.append(dict(price_basis="registered_ceiling_ex_vat", currency="RUB", price_per_pack=str(p),
                    cost_per_exposure_pack_equivalents=str(p*Decimal(result["pack_equivalents"])),
                    cost_per_exposure_whole_packs=str(p*Decimal(result.get("mean_whole_packs_per_exposure", result["whole_packs_for_one_exposure"]))),
                    whole_pack_cost_basis="weighted_stratum_mean" if result.get("distribution_id") else "one_exposure",
                    source=receipt, source_date=anchor["source_date"], registry_id=anchor["registry_id"],
                    manufacturer_net_price=None, usable_in_financial_model=False))
            observations.append(dict(regimen_id=r["regimen_id"], presentation_id=r["presentation_id"], basis=r["basis"],
                exposure=result, source_record=r, price_references=prices, status="conditional_exposure",
                usable_in_financial_model=False))
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            audit.append(dict(regimen_id=r.get("regimen_id"), decision="rejected", reason=str(exc)))
    # Multiple alternatives require explicit selection, even if pack counts coincide.
    signatures = {json.dumps([o["regimen_id"], o["presentation_id"], o["basis"], o["exposure"], o["source_record"]["pack"],
                              o["source_record"]["regimen"]], sort_keys=True, ensure_ascii=False) for o in observations}
    if len(signatures) == 1 and not observations[0]["exposure"].get("representative_only"):
        o = observations[0]; r = o["source_record"]; x = o["exposure"]
        common = {k:r[k] for k in ("inn", "indication", "territory", "period", "population_id", "criteria", "basis", "regimen_id", "presentation_id", "source_date")}
        common.update(kind="commercial_input", status="estimate", method="Derived from reviewed regimen phases and exact presentation; full exposure only",
                      source=dict(r["source"], regimen=r["regimen"], pack=r["pack"]))
        if x.get("distribution_id"):
            common.update(distribution_id=x["distribution_id"], treated_population_id=x["treated_population_id"],
                          method="Weighted reviewed treated exposure strata; per-stratum rounding before weighting")
            common["source"]["exposure_distribution"] = r["exposure_distribution"]
        derived = [dict(common, field="packs_per_exposure", unit="pack_equivalents_per_exposure", value=float(x["pack_equivalents"])),
                   dict(common, field="dosage_units_per_exposure", unit="dosage_units_per_exposure", value=float(x["administered_quantity"]), dosage_unit=x["dosage_unit"])]
    from .multi_pack import build as build_multi_pack
    multi = build_multi_pack(cohort, bundle, anchors)
    return dict(schema=SCHEMA, multi_presentation=multi, status="conditional_exposure" if derived else "representative_exposure_only" if len(signatures) == 1 and observations[0]["exposure"].get("representative_only") else "conflicting_regimens" if observations else "no_compatible_regimen",
                observations=observations, audit=audit, derived_inputs=derived, usable_in_financial_model=False,
                limitation="Fixed full exposure for one reviewed presentation; no multi-strength allocation, adherence, clinical advice, actual purchases or manufacturer net inference.")


def augment_bundle(bundle, result):
    """Attach derived inputs and opt-in exact foreign pack exposure references.

    A different drug, pack, cohort or regimen cannot inherit this exposure.
    The foreign-price adapter still validates price source, FX and scope.
    """
    out = dict(bundle or {})
    rows = []
    selected = result["observations"][0] if result.get("derived_inputs") else None
    for raw in out.get("records", []):
        if not isinstance(raw, dict) or raw.get("kind") != "foreign_price_reference" or raw.get("exposure_source") != "reviewed_regimen_pack":
            rows.append(raw)
            continue
        r = dict(raw)
        original = r.get("packs_per_exposure")
        r["packs_per_exposure"] = None
        r.pop("exposure_evidence", None)
        if selected and not selected["exposure"].get("distribution_id"):
            source = selected["source_record"]
            compatible = (key(r.get("inn")) == key(source["inn"]) == key(r.get("comparator_inn"))
                and r.get("pack_equivalence_confirmed") is True
                and all(r.get(k) == source.get(k) for k in ("basis", "presentation_id", "regimen_id", "population_id", "criteria", "territory"))
                and str(r.get("period")) == str(source["period"]) and concept(r.get("indication")) == concept(source["indication"]))
            value = float(selected["exposure"]["pack_equivalents"])
            if compatible and (original is None or (not isinstance(original, bool) and isinstance(original, (int, float)) and original == value)):
                r["packs_per_exposure"] = value
                r["exposure_evidence"] = dict(source_record=source, exposure=selected["exposure"],
                                              status="derived_reference_only", usable_in_financial_model=False)
        rows.append(r)
    out["records"] = rows + result.get("derived_inputs", [])
    return out

"""Reviewed discrete distribution of full treated exposures, not an eligible-stock average."""
from copy import deepcopy
from decimal import Decimal, localcontext
from .regimen_exposure import decimal_text, evidence, number, text

SCOPE = ("population_id", "criteria", "territory", "period", "regimen_id", "presentation_id", "basis")


def calculate_mix(record, as_of):
    from .regimen_exposure import calculate
    dist = record.get("exposure_distribution")
    if "body_measures" in record or not evidence(dist, as_of):
        raise ValueError("A distribution requires dated evidence and no competing top-level body profile")
    if (dist.get("denominator") != "treated_full_exposure_equivalents"
            or not all(dist.get(k) is True for k in ("coverage_confirmed", "disjoint_confirmed", "prescribing_mix_confirmed"))
            or not all(record.get(k) is not None and dist.get(k) == record.get(k) for k in SCOPE)):
        raise ValueError("Need a complete disjoint distribution of the exact treated exposure cohort")
    treated = text(dist, "treated_population_id")
    distribution_id = text(dist, "distribution_id")
    if treated == record["population_id"]:
        raise ValueError("Treated denominator cannot be the eligible population")
    strata = dist.get("strata")
    if not isinstance(strata, list) or not 2 <= len(strata) <= 100:
        raise ValueError("Expected 2..100 reviewed exposure strata")
    seen, outputs = set(), []
    with localcontext() as ctx:
        ctx.prec = 60
        total = Decimal(0)
        for s in strata:
            if (not evidence(s, as_of) or s.get("treated_population_id") != treated
                    or s.get("distribution_id") != distribution_id or s.get("profile_confirmed") is not True):
                raise ValueError("Missing stratum evidence, denominator or profile confirmation")
            ident = text(s, "stratum_id")
            if ident in seen:
                raise ValueError("Duplicate exposure stratum")
            seen.add(ident)
            share = number(s.get("fraction"))
            if share > 1 or s.get("unit") != "fraction_of_treated_exposures":
                raise ValueError("Invalid stratum fraction or denominator unit")
            measures = s.get("body_measures")
            if not isinstance(measures, dict) or not measures or any(
                    not isinstance(v, dict) or v.get("profile_id") != ident for v in measures.values()):
                raise ValueError("Each stratum needs its own reviewed body profile")
            sub = deepcopy(record)
            sub.pop("exposure_distribution")
            sub["body_measures"] = measures
            x = calculate(sub, as_of)
            if not x.get("representative_only"):
                raise ValueError("Distribution must actually use body-adjusted doses")
            outputs.append(dict(stratum_id=ident, fraction=decimal_text(share), source=s["source"],
                                source_date=s["source_date"], exposure=x))
            total += share
        if total != 1:
            raise ValueError("Stratum fractions must sum to exactly one; no renormalization")
        units = {o["exposure"]["dosage_unit"] for o in outputs}
        if len(units) != 1:
            raise ValueError("Incompatible dosage units across strata")
        def mean(field):
            return decimal_text(sum((Decimal(o["fraction"]) * Decimal(o["exposure"][field]) for o in outputs), Decimal(0)))
        x = dict(days=outputs[0]["exposure"]["days"], dosage_unit=next(iter(units)),
                 administered_quantity=mean("administered_quantity"), pack_equivalents=mean("pack_equivalents"),
                 presentation_units_consumed=mean("presentation_units_consumed"), discarded_quantity=mean("discarded_quantity"),
                 whole_packs_for_one_exposure=None, mean_whole_packs_per_exposure=mean("whole_packs_for_one_exposure"),
                 administrations=mean("administrations"), representative_only=False, distribution_id=distribution_id,
                 treated_population_id=treated, strata=outputs, distribution_source=dist["source"], distribution_source_date=dist["source_date"],
                 method="Calculate each reviewed profile and its pack rounding before weighting by treated exposure fraction")
        components = {}
        for o in outputs:
            for c in o["exposure"].get("component_quantities", []):
                k = (c["inn"], c["unit"])
                components[k] = components.get(k, Decimal(0)) + Decimal(o["fraction"]) * Decimal(c["quantity"])
        if components:
            x["component_quantities"] = [dict(inn=k[0], unit=k[1], quantity=decimal_text(v)) for k,v in components.items()]
        return x

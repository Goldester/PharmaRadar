"""Bounded exact-dose whole-pack reference costing for reviewed presentations."""
from datetime import date
from decimal import Decimal
from fractions import Fraction
from itertools import product
import re
from .market_reference import concept
from .regimen_exposure import convert, decimal_text, evidence, integer, key, number, stamp, text

SCHEMA = "pharmaradar.commercial.multi_pack_reference.v1"
MAX_STATES = 20000


def allocations(dose, strengths, budget):
    """Enumerate exact whole-unit compositions; never round the prescribed dose."""
    out = []
    def visit(i, remaining, prefix):
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError("Exact allocation search limit exceeded")
        q = remaining / strengths[i]
        if i == len(strengths)-1:
            if q.denominator == 1:
                out.append((*prefix, q.numerator))
            return
        for n in range(q.numerator // q.denominator + 1):
            visit(i+1, remaining - n*strengths[i], (*prefix, n))
    visit(0, dose, ())
    return out


def quote(pack, anchors, inn, as_of):
    refs = []
    for a in anchors:
        if (a.get("role") != "target" or a.get("kind") != "registered_ceiling"
                or a.get("status") != "observed_not_net" or key(a.get("inn")) != key(inn)
                or not all(a.get(k) == pack[k] for k in ("registration", "registry_id", "presentation"))
                or not stamp(a.get("source_date"), as_of, legacy=True)):
            continue
        source = a.get("source") or {}
        if not all(isinstance(source.get(k), str) and source[k].strip() for k in ("url", "sha256", "retrieved_at")) or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]):
            continue
        try:
            refs.append((number(a.get("value_rub")), a))
        except ValueError:
            continue
    values = {v for v, _ in refs}
    return (next(iter(values)), [a for _, a in refs]) if len(values) == 1 else (None, [a for _, a in refs])


def calculate(record, as_of, anchors=()):
    regimen, packs = record.get("regimen"), record.get("presentations")
    if (not evidence(record, as_of) or not evidence(regimen, as_of)
            or record.get("clinical_scope_confirmed") is not True or record.get("interchangeability_confirmed") is not True
            or regimen.get("consumption_policy") != "whole_unit_exact"
            or any(k in record for k in ("pack", "body_measures", "exposure_distribution", "component_inns"))
            or "+" in text(record, "inn")):
        raise ValueError("Require reviewed single-ingredient exact whole-unit substitution; no body-adjusted or component allocation")
    text(record, "regimen_id"); text(record, "allocation_id")
    if not isinstance(packs, list) or not 2 <= len(packs) <= 6:
        raise ValueError("Expected 2..6 reviewed presentations")
    ids, identities, forms, strengths, counts, quotes = set(), set(), set(), [], [], []
    unit = text(packs[0], "strength_unit") if isinstance(packs[0], dict) else ""
    for p in packs:
        if (not evidence(p, as_of) or p.get("presentation_verified") is not True
                or key(p.get("inn")) != key(record["inn"]) or "components" in p
                or text(p, "route") != text(regimen, "route")):
            raise ValueError("Exact ingredient, presentation and route evidence required")
        ident = text(p, "presentation_id")
        registration = tuple(text(p,k) for k in ("registration", "registry_id", "presentation"))
        if ident in ids or registration in identities:
            raise ValueError("Duplicate presentation")
        ids.add(ident); identities.add(registration)
        forms.add(tuple(text(p,k) for k in ("form", "unit_kind", "release_type")))
        strengths.append(Fraction(convert(number(p.get("strength_per_unit")), text(p,"strength_unit"), unit)))
        counts.append(integer(p.get("units_per_pack"), 100000))
        quotes.append(quote(p, anchors, record["inn"], as_of))
    if len(forms) != 1:
        raise ValueError("Form, physical unit and release type must match")
    horizon = integer(regimen.get("days"),3660)
    basis = text(record,"basis")
    if basis not in {"single_course", "52_week_equivalents"} or (basis == "52_week_equivalents" and horizon != 364):
        raise ValueError("Invalid horizon")
    phases = regimen.get("phases")
    if not isinstance(phases,list) or not 1 <= len(phases) <= 64:
        raise ValueError("Explicit bounded phases required")
    elapsed, options, budget = 0, [], [MAX_STATES]
    for idx,p in enumerate(phases):
        if not evidence(p, as_of) or any(k in p for k in ("dose_basis","dose_cap","dose_cap_unit","component_doses")):
            raise ValueError("Fixed sourced phase required")
        days = integer(p.get("days"),3660); elapsed += days
        if p.get("kind") == "rest":
            if any(k in p for k in ("dose","dose_unit","interval_hours","administrations")):
                raise ValueError("Rest phase cannot contain administrations")
            continue
        if p.get("kind") != "scheduled":
            raise ValueError("Unsupported phase")
        hours = integer(p.get("interval_hours"),87600)
        n = (days*24+hours-1)//hours
        if "administrations" in p and integer(p["administrations"],100000) != n:
            raise ValueError("Administration count mismatch")
        dose = Fraction(convert(number(p.get("dose")), text(p,"dose_unit"), unit))
        choices = allocations(dose, strengths, budget)
        if not choices:
            raise ValueError("No exact whole-unit dose allocation")
        options.append((idx,n,choices))
    if elapsed != horizon or not options:
        raise ValueError("Incomplete exposure horizon")
    size = 1
    for _,_,choices in options:
        size *= len(choices)
        if size > MAX_STATES:
            raise ValueError("Exact allocation search limit exceeded")
    # Uniform allocation within each phase. No cross-patient sharing or
    # within-phase switching; whole packs rounded after summing all phases.
    all_priced = all(v is not None for v,_ in quotes)
    best, best_key = None, None
    for combo in product(*(o[2] for o in options)):
        consumed = [sum(a[j]*o[1] for a,o in zip(combo,options)) for j in range(len(packs))]
        whole = [(n+c-1)//c for n,c in zip(consumed,counts)]
        cost = sum((Decimal(n)*v for n,(v,_) in zip(whole,quotes)),Decimal(0)) if all_priced else None
        order = (cost, sum(whole), tuple(whole), combo) if all_priced else (sum(whole),tuple(whole),combo)
        if best_key is None or order < best_key:
            best_key = order
            best = dict(whole_pack_cost_rub=decimal_text(cost) if cost is not None else None,
                presentations=[dict(presentation_id=p["presentation_id"], units_consumed=n, whole_packs=w,
                    unused_units=w*c-n, ceiling_per_pack_rub=decimal_text(v) if v is not None else None, price_sources=refs)
                    for p,n,w,c,(v,refs) in zip(packs,consumed,whole,counts,quotes)],
                phase_allocations=[dict(phase_index=o[0], administrations=o[1], units_per_administration=list(a)) for o,a in zip(options,combo)])
    return dict(status="minimum_ceiling_reference" if all_priced else "quantity_reference_only", allocation=best,
                combinations_checked=size, basis=basis, price_basis="registered_ceiling_ex_vat" if all_priced else None,
                source_record=record, manufacturer_net_revenue=None, usable_in_financial_model=False,
                limitation="Uniform whole-unit allocation per phase; minimum within this bounded reviewed set, not a clinical recommendation or manufacturer net.")


def build(cohort,bundle,anchors=()):
    scope=cohort.get("scope") or {}; rows=[]; audit=[]
    for r in (bundle or {}).get("records",[]):
        if not isinstance(r,dict) or r.get("kind") != "regimen_multi_pack" or key(r.get("inn")) not in set(scope.get("inn_terms") or []) or concept(r.get("indication")) != concept(scope.get("indication")):
            continue
        try:
            if (scope.get("definition_status") != "source_defined_preliminary" or r.get("territory") != "RU"
                    or str(r.get("period")) != scope.get("period") or r.get("population_id") != scope.get("population_id")
                    or not isinstance(cohort.get("criteria"),dict) or r.get("criteria") != cohort["criteria"]
                    or (r.get("basis") == "52_week_equivalents" and scope.get("metric") != "eligible_prevalent_patients")):
                raise ValueError("Exact reviewed cohort and demand basis required")
            rows.append(calculate(r,date.fromisoformat(scope["as_of"]),anchors))
        except (ValueError,TypeError,KeyError,ArithmeticError,AttributeError) as exc:
            audit.append(dict(allocation_id=r.get("allocation_id"),decision="rejected",reason=str(exc)))
    return dict(schema=SCHEMA,status="reference_only" if rows else "no_compatible_allocation",observations=rows,audit=audit,usable_in_financial_model=False)

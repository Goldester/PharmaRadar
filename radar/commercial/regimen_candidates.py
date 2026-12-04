"""Source-derived fixed-schedule and Russian pack candidates, not prescribing advice."""
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
import re

from .regimen_exposure import calculate, decimal_text, evidence, key, number, stamp, text
from .cohort_evidence import CRITERIA, SCHEMA
from .market_reference import concept

CANDIDATE_SCHEMA = "pharmaradar.commercial.regimen_candidates.v1"
MASS = {"g": "g", "mg": "mg", "mcg": "mcg", "µg": "mcg", "мг": "mg", "мкг": "mcg", "г": "g"}
AMOUNT = r"\d+(?:[.,]\d+)?"
SCHEDULE = re.compile(
    r"(?<![\w.,+\-–])(?P<dose>\d+(?:\.\d+)?)\s*(?P<unit>mcg|µg|mg|g|IU)\s+"
    r"(?P<route>orally|by mouth|subcutaneously|intravenously)\s+"
    r"(?P<frequency>once daily|twice daily|once weekly|every (?:\d{1,3}) (?:hours?|days?|weeks?))"
    r"(?:\s+for\s+(?P<duration>\d{1,4})\s+(?P<duration_unit>days?|weeks?))?(?!\w)", re.I)
SCHEDULE_REVERSED = re.compile(
    r"(?<![\w.,+\-–])(?P<dose>\d+(?:\.\d+)?)\s*(?P<unit>mcg|µg|mg|g|IU)\s+"
    r"(?P<frequency>once daily|twice daily|once weekly|every (?:\d{1,3}) (?:hours?|days?|weeks?))\s+"
    r"(?P<route>orally|by mouth|subcutaneously|intravenously)"
    r"(?:\s+for\s+(?P<duration>\d{1,4})\s+(?P<duration_unit>days?|weeks?))?(?!\w)", re.I)
CAUTION = re.compile(r"\b(?:up to|at least|at most|approximately|maximum|minimum|initial|loading|"
                     r"titra\w*|increase\w*|decrease\w*|adjust\w*|as needed|or|range|"
                     r"renal|hepatic|children|pediatric|weight|body surface|infusion|over \d+)\b|"
                     r"(?:mg|mcg|g|IU)\s*/\s*(?:kg|m2|m²)|\d\s*[-–—]\s*\d", re.I)
ROUTE = {"orally": "oral", "by mouth": "oral", "subcutaneously": "subcutaneous", "intravenously": "intravenous"}
ORAL = re.compile(r"(таблетки(?: с пролонгированным высвобождением|, покрытые пленочной оболочкой)?|капсулы(?: твердые| мягкие)?),\s*"
                  r"("+AMOUNT+r")\s*(мг|мкг|г),\s*(\d+)\s*шт\.\s*[—–-]\s*"
                  r"(?:блистер\w*|упаковк\w* ячейков\w* контурн\w*|контурн\w* ячейков\w* упаковк\w*|флакон\w*|банк\w*)\s*"
                  r"\((\d+)\)\s*[—–-]\s*пачк\w* картонн\w*")
SOLUTION = re.compile(r"раствор для (подкожного|внутривенного) введения,\s*("+AMOUNT+r")\s*(мг|мкг|ме)/мл,\s*"
                      r"("+AMOUNT+r")\s*мл\s*[—–-]\s*(шприц\w*|флакон\w*|ампул\w*)\s*\((\d+)\)"
                      r"(?:\s*[—–-]\s*пачк\w* картонн\w*)?")


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fixed_schedules(chunks, label, *, as_of=None):
    """Only explicit fixed dose, route and interval in one literal statement.

    No assumption that the sentence applies to the requested indication. Full
    source remains in local cache; the sidecar carries only tokens and offsets.
    """
    as_of = as_of or date.today()
    if label.get("identity_scope") != "exact_active_ingredient_candidate" or not stamp(label.get("source_date"), as_of):
        return []
    if not isinstance(chunks, list):
        return []
    out = []
    for idx, chunk in enumerate(chunks[:80]):
        if not isinstance(chunk, str) or len(chunk) > 20000:
            continue
        chunk = " ".join(chunk.split())
        matches = sorted([*SCHEDULE.finditer(chunk), *SCHEDULE_REVERSED.finditer(chunk)], key=lambda m: m.start())
        for m in matches:
            context = chunk[max(0, m.start()-250):min(len(chunk), m.end()+250)]
            flags = []
            if CAUTION.search(context) or re.search(r"(?:[-–—+<>≤≥~]|\b(?:to|between))\s*$", chunk[max(0,m.start()-30):m.start()], re.I):
                flags.append("complex_or_conditional_schedule")
            if re.search(r"\d(?:[.,]\s*|\s+)$", chunk[max(0,m.start()-30):m.start()]):
                flags.append("incomplete_numeric_token")
            if re.match(r"\s*(?:for\b|until\b|/|and\b|followed\b|then\b)", chunk[m.end():], re.I):
                flags.append("unparsed_continuation")
            freq = m["frequency"].lower()
            hours = {"once daily":24, "twice daily":12, "once weekly":168}.get(freq)
            if hours is None:
                parts = freq.split(); hours = int(parts[1])*({"hour":1,"day":24,"week":168}[parts[2].rstrip("s")])
            duration = int(m["duration"])*(7 if m["duration_unit"].lower().startswith("week") else 1) if m["duration"] else None
            try:
                dose = number(m["dose"])
                if not 1 <= hours <= 87600 or (duration is not None and not 1 <= duration <= 3660):
                    raise ValueError("Schedule out of range")
            except ValueError:
                continue
            unit = MASS.get(m["unit"].lower(), "IU")
            source = label.get("source") or {}
            loc = dict(section="SPL 34068-7 / dosage_and_administration", chunk=idx, start=m.start(), end=m.end(), text_sha256=sha256(chunk.encode()).hexdigest())
            row = dict(label_set_id=label.get("set_id"), version=label.get("version"), source_date=label["source_date"],
                       source=source, url=label.get("url"), active_ingredients=label.get("active_ingredients", []),
                       jurisdiction="US", dose=decimal_text(dose), dose_unit=unit, route=ROUTE[m["route"].lower()],
                       interval_hours=hours, explicit_duration_days=duration, locator=loc, flags=flags,
                       status="source_candidate", indication_confirmed=False, usable_in_financial_model=False)
            row["id"] = digest(row)
            out.append(row)
            if len(out) >= 40:
                return out
    return out


def parse_pack(presentation):
    """Recognize only exact single-strength, count-bearing retail presentations."""
    if not isinstance(presentation, str) or len(presentation) > 500:
        return None
    p = re.sub(r"(?<=\d),(?=\d)", ".", key(presentation))
    try:
        m = ORAL.fullmatch(p)
        if m:
            count = int(m[4])*int(m[5]); strength = number(m[2]); unit = MASS[m[3]]
            form = "capsule" if m[1].startswith("капсул") else "extended_release_tablet" if "пролонгированным" in m[1] else "tablet"
            route, kind = "oral", "capsule" if form == "capsule" else "tablet"
        else:
            m = SOLUTION.fullmatch(p)
            if not m:
                return None
            count = int(m[6]); strength = number(m[2])*number(m[4]); unit = "IU" if m[3] == "ме" else MASS[m[3]]
            route = "subcutaneous" if m[1] == "подкожного" else "intravenous"
            kind = "syringe" if m[5].startswith("шприц") else "vial" if m[5].startswith("флакон") else "ampoule"
            form = "solution_"+kind
        if not 1 <= count <= 100000:
            return None
        return dict(form=form, unit_kind=kind, route=route, strength_per_unit=decimal_text(strength),
                    strength_unit=unit, units_per_pack=count)
    except (ValueError, ArithmeticError):
        return None


def pack_candidates(anchors, *, as_of=None):
    as_of = as_of or date.today(); rows = []
    for a in anchors:
        if a.get("kind") != "registered_ceiling" or a.get("status") != "observed_not_net":
            continue
        if not all(isinstance(a.get(k), str) and a[k].strip() for k in ("inn", "registration", "registry_id", "presentation")) or not stamp(a.get("source_date"), as_of, legacy=True):
            continue
        ref = a.get("source") or {}
        if not isinstance(ref, dict) or not str(ref.get("url", "")).startswith("https://") or not re.fullmatch(r"[0-9a-f]{64}", str(ref.get("sha256", ""))) or not ref.get("retrieved_at"):
            continue
        parsed = parse_pack(a["presentation"])
        row = dict(inn=a["inn"], role=a.get("role"), presentation=a["presentation"], registration=a["registration"],
                   registry_id=a["registry_id"], source=ref, source_date=a["source_date"], parsed=parsed,
                   status="pack_candidate" if parsed else "unparsed_presentation", presentation_verified=False,
                   usable_in_financial_model=False)
        row["id"] = digest(row); rows.append(row)
    return rows


def prepare_import(schedules, packs, decision, indication, *, as_of=None):
    """Prepare one reviewed simple whole-unit regimen from offline-replayed candidates."""
    as_of = as_of or date.today()
    if not isinstance(decision, dict) or concept(decision.get("indication")) != concept(indication):
        raise ValueError("Explicit same indication required")
    def one(rows, field):
        found = {r["id"]:r for r in rows if r["id"] == text(decision, field)}
        if len(found) != 1:
            raise ValueError("Candidate missing from replay: " + field)
        return next(iter(found.values()))
    s, p = one(schedules, "schedule_id"), one(packs, "pack_id")
    if s.get("flags") or not p.get("parsed") or p.get("role") != "target" or key(p["inn"]) != key(text(decision,"inn")):
        raise ValueError("Ambiguous schedule, unparsed pack or identity mismatch")
    if not re.fullmatch(r"[0-9a-f]{64}", str((s.get("source") or {}).get("sha256", ""))):
        raise ValueError("Replayable original label receipt required")
    for k in ("source_checked", "identity_confirmed", "clinical_scope_confirmed", "presentation_verified", "ru_applicability_confirmed", "route_confirmed", "horizon_confirmed"):
        if decision.get(k) is not True:
            raise ValueError("Missing explicit confirmation: " + k)
    if s.get("jurisdiction") == "RU":
        from .ru_regimen_candidates import official
        loc = s.get("locator") or {}
        ref = s.get("source") or {}
        if (decision.get("ru_currentness_confirmed") is not True or not official(s.get("url"))
                or not official(ref.get("url")) or loc.get("document_sha256") != ref.get("sha256")
                or len(s.get("active_ingredients") or []) != 1 or key(s["active_ingredients"][0]) != key(p["inn"])):
            raise ValueError("Russian candidate requires exact ingredient, original PDF receipt and currentness review")
        ru = dict(status="estimate", source_date=s.get("source_date"), method="Reviewed official Russian guideline directive",
                  source=dict(ref, locator="PDF " + str(s.get("code_version")) + " page " + str(loc.get("pdf_page")), directive_locator=loc))
    else:
        ru = decision.get("ru_regimen_evidence")
    if not evidence(ru, as_of):
        raise ValueError("Independent dated Russian regimen source required")
    reviewer, reviewed_at = text(decision,"reviewer"), text(decision,"reviewed_at")
    if date.fromisoformat(reviewed_at) > as_of:
        raise ValueError("Future review date")
    criteria = decision.get("criteria")
    if not isinstance(criteria, dict) or set(criteria) != set(CRITERIA) or any(text(criteria,k).casefold() in {"unknown", "unresolved", "not known"} for k in CRITERIA):
        raise ValueError("Defined clinical cohort required")
    period = text(decision,"period")
    if not re.fullmatch(r"\d{4}",period) or not 1900 <= int(period) <= as_of.year:
        raise ValueError("Invalid observation year")
    basis = text(decision,"basis"); days = s["explicit_duration_days"]
    if basis == "52_week_equivalents" and days is None and decision.get("maintenance_confirmed") is True:
        days = 364
    elif basis != "single_course" or days is None:
        raise ValueError("Need explicit course duration or confirmed maintenance reference horizon")
    if s["route"] != p["parsed"]["route"]:
        raise ValueError("Route mismatch")
    if p["source_date"][2:3] == "." and len(p["source_date"]) == 10:
        day, month, year = p["source_date"].split("."); pack_date = year+"-"+month+"-"+day
    else:
        pack_date = p["source_date"]
    pack_source = dict(p["source"], locator="Registry row " + p["registry_id"])
    common = dict(status="estimate", source_date=ru["source_date"], source=ru["source"], method=text(decision,"method"))
    phase = dict(common, kind="scheduled", days=days, interval_hours=s["interval_hours"], dose=s["dose"], dose_unit=s["dose_unit"])
    pack = dict(p["parsed"], presentation=p["presentation"], registry_id=p["registry_id"], registration=p["registration"],
                status="estimate", source_date=pack_date, source=pack_source, method="Reviewed literal presentation", presentation_verified=True)
    record = dict(common, kind="regimen_pack", inn=p["inn"], indication=indication, territory="RU", period=period,
        population_id=text(decision,"population_id"), criteria=criteria, basis=basis, clinical_scope_confirmed=True,
        regimen_id=s["id"], presentation_id=p["id"], pack=pack,
        regimen=dict(common, route=s["route"], days=days, consumption_policy="whole_unit_exact", phases=[phase]),
        label_candidate=s, pack_candidate_id=p["id"], review=dict(reviewer=reviewer, reviewed_at=reviewed_at, confirmations=decision))
    preview = calculate(record, as_of)
    return dict(schema=SCHEMA, records=[record], preview=preview, target_definition_required=True,
                status="prepared_for_local_import", usable_in_financial_model=False)

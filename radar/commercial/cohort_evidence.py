"""Commercial normalization boundary for reviewed cohort evidence.

The cache bundle is a data-only input, not a source adapter or model approval.
No text snippet, trial enrollment or registration is converted to a count.
"""
from datetime import date
from hashlib import sha256
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from datetime import datetime, timezone
from .market_reference import concept, key

SCHEMA = "pharmaradar.commercial.normalized_cohort_evidence.v1"
CRITERIA = ("age", "subtype", "severity", "treatment_line", "contraindications")
MEASURES = {"eligible_prevalent_patients": "patients", "eligible_new_starts": "patients_per_year",
            "eligible_episodes": "episodes_per_year", "eligible_courses": "courses_per_year"}


def _load_cache_bundle(cache, *, allow_demo_records=False):
    path = Path(cache) / "cohort_evidence.json" if cache is not None else None
    if path is None or not path.is_file():
        return {"status": "no_normalized_bundle", "records": [], "source": None}
    try:
        raw = path.read_bytes()
        if len(raw) > 8*1024*1024:
            raise ValueError("Bundle exceeds size limit")
        data = json.loads(raw)
        if data.get("schema") != SCHEMA or not isinstance(data.get("records"), list):
            raise ValueError("Invalid cohort evidence schema")
        demo_records = [r for r in data["records"] if isinstance(r, dict) and
                        (r.get("provenance") == "synthetic_demo" or r.get("test_fixture") is True)]
        records = data["records"] if allow_demo_records else [
            r for r in data["records"] if r not in demo_records
        ]
        return {"status": "loaded_demo_profile" if demo_records and allow_demo_records else
                         "loaded_with_demo_records_filtered" if demo_records else "loaded",
                "records": records,
                "demo_records_loaded": len(demo_records) if allow_demo_records else 0,
                "demo_records_filtered": 0 if allow_demo_records else len(demo_records),
                "source": {"filename": path.name, "sha256": sha256(raw).hexdigest()}}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return {"status": "invalid_bundle", "records": [], "source": None, "error": str(exc)}


def load_bundle(cache, *, statistics_root=None, allow_demo_records=False):
    """Load the shipped reviewed evidence index plus optional user/cache evidence.
    Index entries are dated transcriptions, not live source responses.
    """
    bundle = _load_cache_bundle(cache, allow_demo_records=allow_demo_records)
    path = Path(__file__).with_name("cohort_publications.json")
    try:
        raw = path.read_bytes()
        index = json.loads(raw)
        if index.get("schema") != "pharmaradar.commercial.published_cohort_index.v1" or not isinstance(index.get("records"), list):
            raise ValueError("Invalid published cohort index")
        bundle["published_records"] = index["records"]
        bundle["published_index"] = {"status": "loaded", "filename": path.name,
                                     "sha256": sha256(raw).hexdigest(), "basis": "dated_reviewed_transcription"}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        bundle["published_records"] = []
        bundle["published_index"] = {"status": "unavailable", "error": str(exc)}
    # New open-publication context is not the old reviewed cohort index.
    from .cohort_reference_seed import records as reference_records
    try:
        bundle["reference_records"] = reference_records()
        bundle["reference_index"] = {"status": "loaded_reference_only",
                                     "records": len(bundle["reference_records"]),
                                     "basis": "attributed_open_publication_transcription"}
    except (ValueError, TypeError) as exc:
        bundle["reference_records"] = []
        bundle["reference_index"] = {"status": "needs_manual_review", "reason": type(exc).__name__}
    from .official_statistics import load as load_statistics
    from .official_statistics_seed import records as statistical_facts
    from .official_statistics_dermatology import records as dermatology_facts
    facts = [*statistical_facts(), *dermatology_facts()]
    root = statistics_root if statistics_root is not None else (Path(cache) / "official_statistics" if cache is not None else None)
    rows, receipt = load_statistics(root) if root is not None else ([], {"status": "not_installed", "records": 0})
    if {r["id"] for r in facts} & {r["id"] for r in rows}:
        rows, receipt = [], {"status": "needs_manual_review", "records": 0, "reason": "duplicate_builtin_id"}
    bundle["official_statistics_records"] = facts + rows
    bundle["official_statistics_index"] = dict(status="reference_only", built_in_facts=len(facts), local=receipt)
    return bundle


def matching_publications(bundle, names, indication):
    """Data-driven exact indication aliases and exact substance names.
    Disease denominators intentionally do not claim drug applicability.
    """
    terms = {key(x) for x in names if key(x)}
    condition = concept(indication)
    for r in bundle.get("published_records", []):
        if not isinstance(r, dict) or condition not in {concept(x) for x in r.get("indications", [])}:
            continue
        if r.get("kind") in {"denominator_observation", "clinical_subgroup_estimate", "fraction_context", "measurement_coverage", "measurement_denominator"}:
            yield r
        elif r.get("kind") in {"published_model", "clinical_criteria_reference"} and terms.intersection(key(x) for x in r.get("inn_terms", [])):
            yield r


def publication_priority(bundle, names, indication):
    return max((2 if r["kind"] == "published_model" else 1
                for r in matching_publications(bundle, names, indication) if r.get("kind") not in {"clinical_criteria_reference", "measurement_denominator"}), default=0)


def source_ok(r):
    s = r.get("source")
    return (isinstance(s, dict) and isinstance(s.get("url"), str) and s["url"].startswith("https://")
            and bool(s.get("locator")) and bool(r.get("method"))
            and isinstance(r.get("status"), str) and r.get("status") in {"verified", "estimate"})


def dated_record(record, as_of):
    """Preserve source precision; reject future or absent dates, not old dates."""
    source = record.get("source") or {}
    if not isinstance(source, dict):
        return False
    stamp = record.get("source_date") or record.get("observation_date") or source.get("source_date")
    if not isinstance(stamp, str):
        return False
    try:
        if len(stamp) == 4 and stamp.isdecimal():
            return 1900 <= int(stamp) <= as_of.year
        if len(stamp) == 7:
            return date.fromisoformat(stamp + "-01") <= as_of
        return date.fromisoformat(stamp) <= as_of
    except ValueError:
        return False




def _criteria_tokens(value):
    return {x for x in re.findall(r"[a-z0-9а-яё]+", str(value or "").casefold())
            if (len(x) > 2 or x.isdigit() or x == "no")
            and x not in {"and", "the", "with", "for", "from", "aged", "years", "year",
                          "patient", "patients", "disease", "therapy", "treatment"}}




CRITERION_STATES = {"required", "not_applicable", "unknown"}
_CRITERION_NA = {"not_applicable", "not applicable", "n/a", "na", "неприменимо", "не применимо"}
_CRITERION_UNKNOWN = {"", "unknown", "unresolved", "not known", "неизвестно", "не определено"}


def criterion_states(definition):
    """Return explicit source-defined applicability for every target criterion.

    Legacy records with five populated criteria remain fully required. A
    criterion is skipped only when the source explicitly marks it
    not_applicable; absent/unknown criteria remain unresolved.
    """
    definition = definition if isinstance(definition, dict) else {}
    criteria = definition.get("criteria") or {}
    supplied = definition.get("criteria_applicability")
    supplied = supplied if isinstance(supplied, dict) else {}
    states = {}
    for field in CRITERIA:
        if field in supplied:
            state = str(supplied.get(field) or "").strip().casefold()
            states[field] = state if state in CRITERION_STATES else "unknown"
            continue
        value = criteria.get(field)
        normalized = str(value or "").strip().casefold()
        if normalized in _CRITERION_NA:
            states[field] = "not_applicable"
        elif isinstance(value, str) and normalized not in _CRITERION_UNKNOWN:
            states[field] = "required"
        else:
            states[field] = "unknown"
    return states


def _age_range(value):
    """Parse age bounds into days, supporting years, months, weeks and days."""
    text = str(value or "").casefold().replace(",", ".")
    numbers = list(re.finditer(r"\d+(?:\.\d+)?", text))
    if not numbers:
        if re.search(r"\b(?:adult|adults|совершеннолетн\w*)\b", text):
            return round(18 * 365.25, 4), None
        return None

    unit_patterns = (
        (r"days?|d\b|дн\w*", 1.0),
        (r"weeks?|w\b|недел\w*", 7.0),
        (r"months?|mos?|mo\b|месяц\w*", 365.25 / 12.0),
        (r"years?|yrs?|yr\b|y\b|лет|год\w*", 365.25),
    )
    parsed = []
    explicit_units = []
    for match in numbers:
        tail = text[match.end():match.end() + 16]
        unit_value = None
        for pattern, days in unit_patterns:
            unit_match = re.match(r"\s*(?:" + pattern + r")", tail)
            if unit_match:
                unit_value = days
                explicit_units.append(days)
                break
        parsed.append(float(match.group(0)))

    if explicit_units:
        common_unit = explicit_units[0] if len(set(explicit_units)) == 1 else None
        values = []
        for number, match in zip(parsed, numbers):
            tail = text[match.end():match.end() + 16]
            unit_value = None
            for pattern, days in unit_patterns:
                if re.match(r"\s*(?:" + pattern + r")", tail):
                    unit_value = days
                    break
            if unit_value is None:
                unit_value = common_unit or 365.25
            values.append(round(number * unit_value, 4))
    else:
        values = [round(number * 365.25, 4) for number in parsed]

    if len(values) >= 2:
        return values[0], values[1]
    if re.search(r"\b(?:under|younger than|less than|up to|below|до|младше)\b", text):
        return None, values[0]
    return values[0], None

def _text_match(expected, observed, threshold=0.75):
    left, right = _criteria_tokens(expected), _criteria_tokens(observed)
    if not left or not right:
        return False, 0.0
    overlap = len(left & right) / len(left)
    required_numbers = {x for x in left if x.isdigit()}
    negation_tokens = {"no", "not", "without", "exclude", "excluded", "excluding",
                       "не", "без", "исключая", "исключен", "исключены"}
    required_negation = left & negation_tokens
    observed_negation = right & negation_tokens
    if not required_numbers.issubset(right) or (required_negation and not observed_negation):
        return False, overlap
    return overlap >= threshold, overlap


def _exclusion_text(value):
    text = str(value or "")
    match = re.search(
        r"(?:key\s+)?exclusion\s+criteria\s*:?(.*?)(?=(?:key\s+)?inclusion\s+criteria\s*:|$)",
        text, re.I | re.S,
    )
    return match.group(1).strip() if match else ""


def _protocol_age(value):
    parsed = _age_range(value)
    if not parsed:
        return None
    return parsed[0] if parsed[0] is not None else parsed[1]




def _source_date_fields(source):
    source = source if isinstance(source, dict) else {}
    raw = source.get("source_date") or source.get("retrieved_at") or source.get("as_of")
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    value = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T.*", value):
        return value[:10], "day"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value, "day"
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return value, "month"
    if re.fullmatch(r"\d{4}", value):
        return value, "year"
    return value, None


def assess_protocol_applicability(trial, definition, indication):
    """Match only source-required criteria; explicit N/A fields are not blockers.

    Exact structured protocol criteria are preferred. Otherwise the matcher
    uses registry age/conditions and explicit eligibility text. It never uses
    the trial title, enrollment, or the requested indication itself as proof.
    """
    trial = trial if isinstance(trial, dict) else {}
    criteria = (definition or {}).get("criteria") or {}
    states = criterion_states(definition)
    source = trial.get("source")
    matched, missing, mismatches, not_applicable = [], [], [], []
    required = [field for field in CRITERIA if states[field] == "required"]
    method = (
        "Source-defined criterion applicability plus exact age-range comparison, "
        "trial condition/eligibility text and explicit exclusion-text matching; "
        "trial enrollment is not used as a Russian patient denominator."
    )

    if not definition:
        missing = list(CRITERIA)
        return {"status": "missing", "match_status": "partial", "matched_criteria": [], "required_criteria": list(CRITERIA),
                "not_applicable_criteria": [], "missing_criteria": missing,
                "mismatches": [], "source": source, "method": method,
                "reason": "No unique source-defined target cohort criteria are available."}

    for field in CRITERIA:
        if states[field] == "not_applicable":
            not_applicable.append(field)
        elif states[field] == "unknown":
            missing.append(field)

    structured = (trial.get("cohort_criteria") or trial.get("market_criteria")
                  or trial.get("protocol_criteria"))
    if isinstance(structured, dict):
        for field in required:
            expected, observed = criteria.get(field), structured.get(field)
            if not isinstance(expected, str) or not expected.strip():
                if field not in missing:
                    missing.append(field)
                continue
            if not isinstance(observed, str) or not observed.strip():
                if field not in missing:
                    missing.append(field)
                continue
            if field == "age":
                target_range, protocol_range = _age_range(expected), _age_range(observed)
                if target_range is not None and target_range == protocol_range:
                    matched.append(field)
                elif target_range is not None and protocol_range is not None:
                    mismatches.append({"field": field, "target": expected, "protocol": observed})
                else:
                    missing.append(field)
                continue
            ok, overlap = _text_match(expected, observed, threshold=0.8)
            if ok:
                matched.append(field)
            elif overlap < 0.35:
                mismatches.append({"field": field, "target": expected, "protocol": observed})
            else:
                missing.append(field)
    else:
        eligibility = str(trial.get("eligibility") or "")
        conditions = trial.get("conditions") or []
        if isinstance(conditions, str):
            conditions = [conditions]
        condition_text = " ".join(str(x) for x in conditions if x)
        protocol_text = " ".join([condition_text, eligibility])
        protocol_norm = protocol_text.casefold()

        if "age" in required:
            target_range = _age_range(criteria.get("age"))
            min_age, max_age = _protocol_age(trial.get("age_min")), _protocol_age(trial.get("age_max"))
            if min_age is None and max_age is None:
                # The free-text age field is not a substitute for structured
                # registry age bounds when the population is being quantified.
                missing.append("age")
            else:
                protocol_range = (min_age, max_age)
                if target_range is not None and target_range == protocol_range:
                    matched.append("age")
                elif target_range is not None:
                    mismatches.append({"field": "age", "target": criteria.get("age"),
                                       "protocol": {"age_min": trial.get("age_min"),
                                                    "age_max": trial.get("age_max")}})
                else:
                    missing.append("age")

        if "subtype" in required:
            expected = criteria.get("subtype")
            ok, overlap = _text_match(expected, protocol_text, threshold=0.6)
            if ok:
                matched.append("subtype")
            else:
                missing.append("subtype")

        if "severity" in required:
            ok, overlap = _text_match(criteria.get("severity"), protocol_text, threshold=0.6)
            if ok:
                matched.append("severity")
            else:
                missing.append("severity")

        if "treatment_line" in required:
            ok, overlap = _text_match(criteria.get("treatment_line"), protocol_text, threshold=0.6)
            if ok:
                matched.append("treatment_line")
            else:
                missing.append("treatment_line")

        if "contraindications" in required:
            exclusions = _exclusion_text(eligibility)
            # The section heading itself gives exclusion semantics; normalize
            # that context so equivalent "no"/"excluded" wording can match.
            exclusions = "excluded " + exclusions if exclusions else ""
            ok, overlap = _text_match(criteria.get("contraindications"), exclusions, threshold=0.6)
            if ok:
                matched.append("contraindications")
            else:
                missing.append("contraindications")

    # Keep deterministic field order and avoid duplicates.
    missing = [field for field in CRITERIA if field in set(missing)]
    matched = [field for field in CRITERIA if field in set(matched)]
    match_status = "mismatch" if mismatches else "verified" if not missing and len(matched) == len(required) else "partial"
    evidence_status = "verified" if match_status == "verified" else "missing"
    reason = (
        "All source-required target criteria are matched; explicitly non-applicable criteria were excluded."
        if match_status == "verified" else
        "The trial conflicts with the source-defined target cohort."
        if match_status == "mismatch" else
        "Trial criteria are only partially mapped; do not promote the candidate count to eligible patients."
    )
    return {"status": evidence_status, "match_status": match_status, "matched_criteria": matched,
            "required_criteria": required, "not_applicable_criteria": not_applicable,
            "missing_criteria": missing, "mismatches": mismatches,
            "source": source, "method": method, "reason": reason}



DEFINITION_REVIEW_SCHEMA = "pharmaradar.commercial.target_definition_review.v1"
DEFINITION_CHECKS = (
    "source_checked", "identity_confirmed", "indication_match_confirmed",
    "national_ru_scope_confirmed", "clinical_scope_confirmed", "criteria_source_defined",
)


def _review_text(record, name, *, maximum=4000):
    value = record.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("Required nonempty reviewed field: " + name)
    return value.strip()


def _review_date(value, name, today, *, allow_year=False):
    if allow_year and re.fullmatch(r"\d{4}", value):
        parsed = date(int(value), 1, 1)
    else:
        try:
            parsed = date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(name + " must be YYYY-MM-DD" + (" or YYYY" if allow_year else "")) from exc
        if parsed.isoformat() != value:
            raise ValueError(name + " must be an ISO date")
    if parsed > today:
        raise ValueError(name + " cannot be in the future")
    return value


def prepare_definition_import(decision, *, resolved_names, indication, today=None):
    """Prepare a human-attested target definition for the existing local cohort import.

    This validates scope, provenance and explicit review decisions. It does not
    fetch or independently certify the source document, establish RU registration,
    or approve financial assumptions.
    """
    today = today or date.today()
    if not isinstance(decision, dict) or decision.get("schema") != DEFINITION_REVIEW_SCHEMA:
        raise ValueError("Expected a target-definition review packet")
    if decision.get("test_fixture") is True:
        raise ValueError("Synthetic fixtures cannot be imported")
    inn = _review_text(decision, "inn", maximum=200)
    allowed = {key(name) for name in resolved_names if isinstance(name, str) and key(name)}
    if key(inn) not in allowed:
        raise ValueError("Reviewed molecule must match the resolved identity terms")
    selected_indication = _review_text(decision, "indication", maximum=400)
    if concept(selected_indication) != concept(indication):
        raise ValueError("Reviewed indication must match the selected dossier indication")
    if decision.get("territory") != "RU":
        raise ValueError("Target definition must explicitly cover RU")
    period = _review_text(decision, "period", maximum=4)
    if not re.fullmatch(r"\d{4}", period) or period != str(today.year):
        raise ValueError("Target definition period must match the current calculation year")
    population_id = _review_text(decision, "population_id", maximum=200)
    metric = _review_text(decision, "metric", maximum=80)
    unit = _review_text(decision, "unit", maximum=80)
    if metric not in MEASURES or MEASURES[metric] != unit:
        raise ValueError("Target demand metric and unit do not match")
    if decision.get("clinical_scope") != "drug_specific_market_eligibility":
        raise ValueError("Target definition must describe drug-specific clinical eligibility")
    criteria = decision.get("criteria")
    if not isinstance(criteria, dict) or set(criteria) != set(CRITERIA):
        raise ValueError("All five drug-specific clinical criteria are required")
    criteria = {name: _review_text(criteria, name) for name in CRITERIA}
    for name, value in criteria.items():
        if value.casefold() in {"unknown", "unresolved", "not known"}:
            raise ValueError("Clinical criterion is unresolved: " + name)
    source = decision.get("source")
    if not isinstance(source, dict):
        raise ValueError("Reviewed source URL and locator are required")
    source_url = _review_text(source, "url", maximum=2000)
    parsed = urlsplit(source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Reviewed source must use an HTTPS URL without credentials")
    source_locator = _review_text(source, "locator", maximum=1000)
    source_date = _review_date(_review_text(decision, "source_date", maximum=10),
                               "source_date", today, allow_year=True)
    source_sha = source.get("sha256")
    if source_sha not in (None, ""):
        source_sha = str(source_sha).lower()
        if not re.fullmatch(r"[a-f0-9]{64}", source_sha):
            raise ValueError("Optional source SHA-256 must contain 64 hexadecimal characters")
    method = _review_text(decision, "method")
    reviewer = _review_text(decision, "reviewer", maximum=200)
    reviewed_at = _review_date(_review_text(decision, "reviewed_at", maximum=10),
                               "reviewed_at", today)
    rationale = _review_text(decision, "rationale")
    checks = decision.get("checks")
    if not isinstance(checks, dict) or any(checks.get(name) is not True for name in DEFINITION_CHECKS):
        raise ValueError("All source, identity, indication, RU and clinical-scope checks must be confirmed")
    source_record = {"url": source_url, "locator": source_locator, "source_date": source_date}
    if source_sha:
        source_record["sha256"] = source_sha
    record = dict(
        kind="target_definition", inn=inn, indication=selected_indication,
        territory="RU", period=period, population_id=population_id,
        metric=metric, unit=unit, criteria=criteria,
        clinical_scope="drug_specific_market_eligibility",
        status="verified", source_date=source_date, method=method,
        source=source_record,
        review={"reviewer": reviewer, "reviewed_at": reviewed_at,
                "rationale": rationale, "checks": {name: True for name in DEFINITION_CHECKS}},
        usable_in_financial_model=False,
    )
    return dict(
        schema=SCHEMA, records=[record], review_status="prepared_for_local_import",
        target_definition_required=False, usable_in_financial_model=False,
        warning=("Human-attested preliminary target definition. The source content is not independently "
                 "certified; RU registration, numeric cohort counts and both financial approvals remain separate."),
    )


def assemble_chains(target, definition, records):
    """Join independently reviewed clinical observations; no statistical inference.

    Every transition must name its denominator and numerator. Only exact national
    year/indication/INN matches previously passed normalize's source checks.
    A path ends only at the explicitly defined target population. No access,
    prescribing, foreign rates or trial enrollment enter clinical eligibility.
    """
    audit, chains = [], []
    if target["metric"] != "eligible_prevalent_patients" or target["unit"] != "patients":
        return chains, [{"kind": "assembled_chain", "decision": "reference_only",
                         "reason": "Separate flow/episode/course demand is not prevalent patient stock"}]
    bases, edges = [], {}
    for r in records:
        if r.get("kind") == "population_count":
            if (r.get("metric") == "population_count" and r.get("unit") == "patients"
                    and r.get("population_basis") == "prevalent_patient_stock"
                    and isinstance(r.get("population_id"), str) and r["population_id"].strip()
                    and r["population_id"] != target["population_id"]):
                bases.append(r)
            else:
                audit.append({"kind": "assembled_chain", "candidate": r, "decision": "rejected",
                              "reason": "Need explicit non-target population count in patients"})
        elif r.get("kind") == "clinical_filter":
            parent, child = r.get("denominator_population_id"), r.get("numerator_population_id")
            if (r.get("metric") == "clinical_eligibility_filter" and r.get("unit") == "fraction"
                    and isinstance(parent,str) and parent.strip() and isinstance(child,str) and child.strip()
                    and parent != child and r.get("filter_basis") == "conditional_clinical_eligibility"
                    and (child != target["population_id"] or (r.get("criteria") == definition["criteria"] and criterion_states(r) == criterion_states(definition)))):
                edges.setdefault(parent, []).append(r)
            else:
                audit.append({"kind": "assembled_chain", "candidate": r, "decision": "rejected",
                              "reason": "Need clinical conditional transition and exact final criteria; no access/share"})
    # Bound the search deterministically; never take a partial subset of paths.
    if len(bases) + sum(map(len, edges.values())) > 100:
        return [], audit + [{"kind":"assembled_chain","decision":"rejected","reason":"Observation graph exceeds 100 nodes/edges; narrow reviewed scope"}]
    visits = 0
    exhausted = False
    def walk(base, current, steps, seen):
        nonlocal visits, exhausted
        visits += 1
        if visits > 500 or len(chains) >= 32:
            exhausted = True
            return
        if current == target["population_id"]:
            chains.append({"denominator": base, "filters": steps, "source": [base["source"], *[f["source"] for f in steps]],
                           "assembly": "exact_reviewed_population_transitions"})
            return
        if len(steps) >= 8:
            if edges.get(current): exhausted = True
            return
        for step in edges.get(current, []):
            child = step["numerator_population_id"]
            if child in seen:
                audit.append({"kind":"assembled_chain","decision":"rejected","reason":"Cyclic population transition","candidate":step})
                continue
            walk(base,child,[*steps,step],seen|{child})
            if exhausted: return
    for base in bases:
        walk(base,base["population_id"],[],{base["population_id"]})
        if exhausted: break
    if exhausted:
        return [], audit + [{"kind":"assembled_chain","decision":"rejected","reason":"Path limit exceeded; no partial selection"}]
    audit.append({"kind":"assembled_chain","decision":"candidate" if chains else "incomplete",
                  "reason":"Exact reviewed conditional paths; numeric validation follows" if chains else
                           "No complete linked population path; missing denominator or clinical transition",
                  "denominator_count":len(bases),"transition_count":sum(map(len,edges.values())),"path_count":len(chains)})
    return chains, audit



def normalize(row, names, bundle, *, as_of=None, observation_year=None):
    """Derive candidate scope from dossier; accept explicit target definitions
    only from normalized reviewed source records, never from trial age alone."""
    as_of = as_of or date.today()
    if observation_year is not None and (isinstance(observation_year, bool) or
            not isinstance(observation_year, int) or not 1900 <= observation_year <= as_of.year):
        raise ValueError("Invalid historical observation year")
    period = str(observation_year if observation_year is not None else as_of.year)
    indication = concept(row["indication"])
    names = sorted({key(n) for n in names if key(n)})
    pair = sha256(json.dumps([names, indication], ensure_ascii=False).encode()).hexdigest()[:24]
    trial = (row.get("discovery") or {}).get("cohort") or {}
    record_last_update, record_last_update_precision = _source_date_fields(
        {"source_date": trial.get("last_update")}
    )
    protocol = {"age_min": trial.get("age_min"), "age_max": trial.get("age_max"),
                "sex": trial.get("sex"), "eligibility": trial.get("eligibility"),
                "conditions": trial.get("conditions") or [],
                "cohort_criteria": trial.get("cohort_criteria") or trial.get("market_criteria") or trial.get("protocol_criteria"),
                "record_last_update": record_last_update,
                "record_last_update_precision": record_last_update_precision,
                "source": trial.get("source"), "anchor_nct": row["anchor_nct"],
                "status": "protocol_criteria_pending"}
    target = {"indication": indication, "territory": "RU", "period": period,
              "population_id": "unresolved:"+pair, "pair_id": pair,
              "metric": "eligible_prevalent_patients", "unit": "patients",
              "anchor_nct": row["anchor_nct"], "inn_terms": names,
              "as_of": as_of.isoformat(), "definition_status": "unresolved"}
    records = list(bundle.get("records", []))
    # Common adapters can emit the same normalized records directly into the
    # dossier. Unstructured lexical candidates are not interpreted as records.
    records += (row.get("discovery") or {}).get("normalized_cohort_evidence", [])
    audit, definitions, scoped = [], [], []
    for record in records:
        if not isinstance(record, dict):
            audit.append({"kind": "normalization", "candidate": record, "decision": "rejected",
                          "reason": "Expected structured evidence record"})
            continue
        r = dict(record)
        if r.get("kind") in {"commercial_input", "foreign_price_reference", "regimen_pack", "regimen_multi_pack"}:
            # These have their own scope/unit validation at the market boundary.
            continue
        if key(r.get("inn")) not in names or concept(r.get("indication")) != indication:
            # Do not copy unrelated personal records into the dossier.
            continue
        r["indication"] = indication
        if (r.get("territory") != "RU" or str(r.get("period")) != period or not source_ok(r)
                or not dated_record(r, as_of)):
            audit.append({"kind": "normalization", "candidate": r, "decision": "rejected",
                          "reason": "Need dated national RU scope, source URL/locator, method and reviewed evidence status"})
            continue
        r["period"] = period
        if r.get("kind") == "target_definition":
            c = r.get("criteria")
            states = criterion_states(r)
            required_fields = [field for field in CRITERIA if states[field] == "required"]
            criteria_invalid = (not isinstance(c, dict) or states.get("subtype") != "required"
                or any(not isinstance(c.get(field), str) or not c[field].strip()
                       or c[field].strip().casefold() in (_CRITERION_UNKNOWN | _CRITERION_NA)
                       for field in required_fields))
            if (criteria_invalid or not r.get("population_id")
                    or MEASURES.get(r.get("metric")) != r.get("unit")
                    or r.get("clinical_scope") != "drug_specific_market_eligibility"):
                audit.append({"kind": "target_definition", "candidate": r, "decision": "rejected",
                              "reason": "Missing drug-specific age/subtype/severity/line/contraindications or demand unit"})
            else:
                definitions.append(r)
        else:
            scoped.append(r)
    signature = lambda r: json.dumps([r["population_id"], r["metric"], r["unit"], r["criteria"],
                                      criterion_states(r)], sort_keys=True)
    definition = definitions[0] if definitions and len({signature(r) for r in definitions}) == 1 else None
    for r in definitions:
        audit.append({"kind": "target_definition", "candidate": r,
                      "decision": "accepted" if definition else "rejected",
                      "reason": "Source-defined clinical scope" if definition else "Conflicting target definitions"})
    if not definition:
        applicability = assess_protocol_applicability(trial, None, indication)
        protocol_date, protocol_date_precision = _source_date_fields(trial.get("source"))
        applicability.update({"unit": "protocol_criteria_match", "country": target.get("territory"),
                               "date": protocol_date, "date_precision": protocol_date_precision})
        protocol["applicability"] = applicability
        protocol["status"] = "protocol_criteria_partial"
        target["protocol_applicability"] = applicability
        for r in scoped:
            audit.append({"kind": "normalization", "candidate": r, "decision": "rejected",
                          "reason": "No unique source-defined target eligibility; cannot map count to trial context"})
        return target, protocol, None, [], [], audit
    target.update({k: definition[k] for k in ("population_id", "metric", "unit")})
    target["definition_status"] = "source_defined_preliminary"
    target["criteria"] = definition["criteria"]
    target["criteria_applicability"] = criterion_states(definition)
    applicability = assess_protocol_applicability(trial, definition, indication)
    protocol_date, protocol_date_precision = _source_date_fields(trial.get("source"))
    applicability.update({"unit": "protocol_criteria_match", "country": target.get("territory"),
                           "date": protocol_date, "date_precision": protocol_date_precision})
    target["protocol_applicability"] = applicability
    protocol["applicability"] = applicability
    protocol["status"] = "protocol_criteria_" + applicability["status"]
    direct, chains, observations = [], [], []
    for r in scoped:
        if r.get("kind") == "direct":
            # A target population identifier is not enough if criteria differ.
            if (r.get("criteria") == definition["criteria"]
                    and criterion_states(r) == criterion_states(definition)):
                direct.append(r)
                continue
            reason = "Direct count clinical criteria mismatch"
        elif r.get("kind") in {"population_count", "clinical_filter"}:
            observations.append(r)
            continue
        elif r.get("kind") == "chain":
            base, filters = r.get("denominator"), r.get("filters")
            if (isinstance(base, dict) and isinstance(filters, list) and filters
                    and all(isinstance(f, dict) for f in filters)
                    and all(source_ok(x) and dated_record(x, as_of) and key(x.get("inn")) in names
                            and concept(x.get("indication")) == indication for x in [base, *filters])
                    and filters[-1].get("criteria") == definition["criteria"]
                    and criterion_states(filters[-1]) == criterion_states(definition)):
                # Each nested step retains its own territory, year and unit.
                def normalize_step(x):
                    return {**x, "indication": concept(x["indication"]),
                            "period": str(x["period"]) if x.get("period") is not None else None}
                chains.append({"denominator": normalize_step(base),
                               "filters": [normalize_step(f) for f in filters], "source": r["source"]})
                continue
            reason = "Missing per-step source, identity, or final clinical criteria"
        else:
            reason = "Unsupported normalized evidence kind"
        audit.append({"kind": "normalization", "candidate": r, "decision": "rejected", "reason": reason})
    if observations:
        assembled, assembly_audit = assemble_chains(target, definition, observations)
        chains.extend(assembled)
        audit.extend(assembly_audit)
    return target, protocol, definition, direct, chains, audit


def demo_fixture_bundle():
    """Return a fully synthetic, aggregate-only fixture for an isolated demo home."""
    source = {"url": "https://example.invalid/pharmaradar-demo",
              "locator": "Synthetic demonstration record; not an external evidence source",
              "source_date": "2026-01-01"}
    criteria = {
        "age": "Adults aged 18 years and older",
        "subtype": "Atopic dermatitis",
        "severity": "Moderate-to-severe disease",
        "treatment_line": "Inadequate response to topical therapy",
        "contraindications": "No relevant contraindication to the illustrative regimen",
    }

    def demo(**row):
        return {**row, "provenance": "synthetic_demo", "test_fixture": True}

    records = [demo(
        id="demo-dupilumab-ad-definition", kind="target_definition", inn="dupilumab",
        indication="atopic dermatitis", territory="RU", period="2026",
        population_id="demo_dupilumab_ad_eligible", metric="eligible_prevalent_patients",
        unit="patients", clinical_scope="drug_specific_market_eligibility",
        criteria=dict(criteria), status="estimate", source_date="2026-01-01",
        source=source, method="Synthetic demo-only target definition; not a real clinical or market estimate.",
    )]
    denominator = demo(
        id="demo-ad-denominator", inn="dupilumab", indication="atopic dermatitis",
        territory="RU", period="2026", population_id="demo_ad_all",
        metric="population_count", unit="patients", value=10000, status="estimate",
        source_date="2026-01-01", source=source, method="Synthetic demo-only denominator.",
    )
    filters = [
        demo(id="demo-ad-adult-filter", inn="dupilumab", indication="atopic dermatitis",
             territory="RU", period="2026", denominator_population_id="demo_ad_all",
             numerator_population_id="demo_ad_adult", metric="clinical_eligibility_filter",
             unit="fraction", value=0.8, low=0.8, high=0.8, status="estimate",
             source_date="2026-01-01", source=source, method="Synthetic demo-only age filter."),
        demo(id="demo-ad-severity-filter", inn="dupilumab", indication="atopic dermatitis",
             territory="RU", period="2026", denominator_population_id="demo_ad_adult",
             numerator_population_id="demo_ad_moderate_severe", metric="clinical_eligibility_filter",
             unit="fraction", value=0.4, low=0.4, high=0.4, status="estimate",
             source_date="2026-01-01", source=source, method="Synthetic demo-only severity filter."),
        demo(id="demo-ad-treatment-line-filter", inn="dupilumab", indication="atopic dermatitis",
             territory="RU", period="2026", denominator_population_id="demo_ad_moderate_severe",
             numerator_population_id="demo_dupilumab_ad_eligible", metric="clinical_eligibility_filter",
             unit="fraction", value=0.25, low=0.25, high=0.25, criteria=dict(criteria),
             status="estimate", source_date="2026-01-01", source=source,
             method="Synthetic demo-only product-specific treatment-line filter."),
    ]
    records.append(demo(
        id="demo-dupilumab-ad-chain", kind="chain", inn="dupilumab",
        indication="atopic dermatitis", territory="RU", period="2026",
        status="estimate", source_date="2026-01-01", source=source,
        method="Synthetic demo chain: 10,000 × 0.8 × 0.4 × 0.25 = 800 eligible patients.",
        denominator=denominator, filters=filters,
    ))

    def commercial(record_id, field, value, unit, extra, method):
        records.append(demo(
            id=record_id, kind="commercial_input", inn="dupilumab",
            indication="atopic dermatitis", territory="RU", period="2026",
            population_id="demo_dupilumab_ad_eligible", criteria=dict(criteria),
            basis="52_week_equivalents", field=field, value=value, unit=unit,
            status="estimate", source_date="2026-01-01", source=source,
            method=method, **extra,
        ))

    commercial("demo-ad-access", "access_fraction", 0.5, "fraction_of_eligible",
               {"denominator_population_id": "demo_dupilumab_ad_eligible",
                "numerator_population_id": "demo_dupilumab_ad_accessible"},
               "Synthetic demo-only eligible-to-accessible transition.")
    commercial("demo-ad-share", "share_fraction", 0.2, "fraction_of_accessible",
               {"denominator_population_id": "demo_dupilumab_ad_accessible",
                "numerator_population_id": "demo_dupilumab_ad_treated"},
               "Synthetic demo-only accessible-to-treated transition.")
    commercial("demo-ad-packs", "packs_per_exposure", 13, "pack_equivalents_per_exposure",
               {"presentation_id": "demo-dupilumab-300mg-two-syringes",
                "regimen_id": "demo-adult-q2w"},
               "Synthetic demo-only 52-week pack coefficient.")
    commercial("demo-ad-net-price", "net_rub_per_pack", 10000, "RUB_per_pack_manufacturer_net",
               {"presentation_id": "demo-dupilumab-300mg-two-syringes",
                "regimen_id": "demo-adult-q2w", "price_basis": "manufacturer_net"},
               "Synthetic demo-only manufacturer net price; not a real commercial observation.")
    return {
        "schema": SCHEMA, "demo_only": True,
        "description": "Fully synthetic aggregate-only fixture; no patient data, real epidemiology, real price or licensed source text.",
        "records": records,
    }


def import_demo_profile(home, fixture_path=None, *, live_home=None):
    """Create a fresh, separate demo home and import synthetic evidence once."""
    home = Path(home).expanduser().resolve()
    live = live_home if live_home is not None else os.environ.get("PHARMARADAR_HOME")
    if "demo" not in home.name.casefold():
        raise ValueError("Demo profile directory name must contain 'demo'.")
    if live and home == Path(live).expanduser().resolve():
        raise ValueError("Refusing to write demo data into PHARMARADAR_HOME.")
    marker = home / ".pharmaradar-demo-profile"
    target = home / "cache" / "cohort_evidence.json"
    if marker.exists() or target.exists() or (home.exists() and any(home.iterdir())):
        raise FileExistsError("Demo home must be new and empty; existing profiles are never overwritten.")
    data = json.loads(Path(fixture_path).read_text(encoding="utf-8")) if fixture_path else demo_fixture_bundle()
    records = data.get("records")
    if data.get("schema") != SCHEMA or data.get("demo_only") is not True or not isinstance(records, list) or not records:
        raise ValueError("Fixture must be a nonempty demo-only cohort evidence bundle.")
    if any(not isinstance(row, dict) or row.get("provenance") != "synthetic_demo"
           or row.get("test_fixture") is not True for row in records):
        raise ValueError("Every demo record must be explicitly marked synthetic_demo and test_fixture.")
    home.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({
        "schema": "pharmaradar.demo_profile.v1", "demo_only": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "schema": SCHEMA, "demo_only": True, "records": records,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "imported", "profile": str(home), "marker": str(marker),
            "cohort_evidence": str(target), "records": len(records),
            "warning": "Synthetic values are visible only when the app is launched with this demo home."}


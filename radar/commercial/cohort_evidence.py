"""Commercial normalization boundary for reviewed cohort evidence.

The cache bundle is a data-only input, not a source adapter or model approval.
No text snippet, trial enrollment or registration is converted to a count.
"""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from .market_reference import concept, key

SCHEMA = "pharmaradar.commercial.normalized_cohort_evidence.v1"
CRITERIA = ("age", "subtype", "severity", "treatment_line", "contraindications")
MEASURES = {"eligible_prevalent_patients": "patients", "eligible_new_starts": "patients_per_year",
            "eligible_episodes": "episodes_per_year", "eligible_courses": "courses_per_year"}


def _load_cache_bundle(cache):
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
        return {"status": "loaded", "records": data["records"],
                "source": {"filename": path.name, "sha256": sha256(raw).hexdigest()}}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return {"status": "invalid_bundle", "records": [], "source": None, "error": str(exc)}


def load_bundle(cache, *, statistics_root=None):
    """Load the shipped reviewed evidence index plus optional user/cache evidence.
    Index entries are dated transcriptions, not live source responses.
    """
    bundle = _load_cache_bundle(cache)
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
    facts = statistical_facts()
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
                    and (child != target["population_id"] or r.get("criteria") == definition["criteria"])):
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
    protocol = {"age_min": trial.get("age_min"), "age_max": trial.get("age_max"),
                "sex": trial.get("sex"), "eligibility": trial.get("eligibility"),
                "source": trial.get("source"), "anchor_nct": row["anchor_nct"],
                "status": "trial_context_only_not_market_criteria"}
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
        if r.get("kind") in {"commercial_input", "foreign_price_reference", "regimen_pack"}:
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
            if (not isinstance(c, dict) or any(not isinstance(c.get(k), str) or not c[k].strip()
                    or c[k].strip().casefold() in {"unknown", "unresolved", "not known"} for k in CRITERIA)
                    or not r.get("population_id") or MEASURES.get(r.get("metric")) != r.get("unit")
                    or r.get("clinical_scope") != "drug_specific_market_eligibility"):
                audit.append({"kind": "target_definition", "candidate": r, "decision": "rejected",
                              "reason": "Missing drug-specific age/subtype/severity/line/contraindications or demand unit"})
            else:
                definitions.append(r)
        else:
            scoped.append(r)
    signature = lambda r: json.dumps([r["population_id"], r["metric"], r["unit"], r["criteria"]], sort_keys=True)
    definition = definitions[0] if definitions and len({signature(r) for r in definitions}) == 1 else None
    for r in definitions:
        audit.append({"kind": "target_definition", "candidate": r,
                      "decision": "accepted" if definition else "rejected",
                      "reason": "Source-defined clinical scope" if definition else "Conflicting target definitions"})
    if not definition:
        for r in scoped:
            audit.append({"kind": "normalization", "candidate": r, "decision": "rejected",
                          "reason": "No unique source-defined target eligibility; cannot map count to trial context"})
        return target, protocol, None, [], [], audit
    target.update({k: definition[k] for k in ("population_id", "metric", "unit")})
    target["definition_status"] = "source_defined_preliminary"
    target["criteria"] = definition["criteria"]
    direct, chains, observations = [], [], []
    for r in scoped:
        if r.get("kind") == "direct":
            # A target population identifier is not enough if criteria differ.
            if r.get("criteria") == definition["criteria"]:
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
                    and filters[-1].get("criteria") == definition["criteria"]):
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

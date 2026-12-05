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




def _criteria_tokens(value):
    return {x for x in re.findall(r"[a-z0-9а-яё]+", str(value or "").casefold())
            if len(x) > 2 and x not in {"and", "the", "with", "for", "from", "aged", "years", "year",
                                       "patient", "patients", "disease", "therapy", "treatment"}}


def _protocol_age(value):
    match = re.search(r"(\d+)\s*(?:years?|лет)", str(value or ""), re.I)
    return int(match.group(1)) if match else None


def assess_protocol_applicability(trial, definition, indication):
    """Match trial eligibility filters to a source-defined RU market cohort.

    Exact structured cohort_criteria are preferred. Otherwise the assessment
    conservatively checks protocol age, conditions, severity, prior-treatment
    language and exclusions. Unknown criteria remain partial, never inferred.
    """
    trial = trial if isinstance(trial, dict) else {}
    criteria = (definition or {}).get("criteria") or {}
    source = trial.get("source")
    structured = trial.get("cohort_criteria") or trial.get("market_criteria") or trial.get("protocol_criteria")
    matched, missing, mismatches = [], [], []
    method = "Conservative comparison of ClinicalTrials.gov age, conditions and eligibility text with source-defined target criteria; trial enrollment is not used."

    if not definition:
        return {"status": "partial", "matched_criteria": [], "missing_criteria": list(CRITERIA),
                "mismatches": [], "source": source, "method": method,
                "reason": "No unique source-defined target cohort criteria are available."}

    if isinstance(structured, dict):
        for field in CRITERIA:
            expected, observed = criteria.get(field), structured.get(field)
            if not isinstance(expected, str) or not isinstance(observed, str) or not observed.strip():
                missing.append(field)
                continue
            left, right = _criteria_tokens(expected), _criteria_tokens(observed)
            overlap = len(left & right) / max(1, len(left))
            if expected.strip().casefold() == observed.strip().casefold() or overlap >= 0.6:
                matched.append(field)
            else:
                mismatches.append({"field": field, "target": expected, "protocol": observed})
    else:
        eligibility = str(trial.get("eligibility") or "")
        conditions = trial.get("conditions") or []
        if isinstance(conditions, str):
            conditions = [conditions]
        protocol_text = " ".join([eligibility, *[str(x) for x in conditions]])
        protocol_norm = protocol_text.casefold()
        # Age: use the registry's structured minimum/maximum, never trial enrollment.
        age_min, age_max = _protocol_age(trial.get("age_min")), _protocol_age(trial.get("age_max"))
        target_age = str(criteria.get("age") or "").casefold()
        if age_min is not None and ("adult" in target_age or "18" in target_age):
            if age_min >= 18:
                matched.append("age")
            else:
                missing.append("age")  # the trial includes younger participants; adult-only effect is not isolated
        elif age_min is not None and any(x.isdigit() for x in target_age):
            target_min = _protocol_age(target_age)
            if target_min is not None and age_min >= target_min:
                matched.append("age")
            elif target_min is not None:
                mismatches.append({"field": "age", "target": criteria.get("age"), "protocol": trial.get("age_min")})
            else:
                missing.append("age")
        else:
            missing.append("age")
        # Disease/subtype must be represented by the exact study condition or eligibility text.
        subtype = str(criteria.get("subtype") or "")
        subtype_tokens = _criteria_tokens(subtype)
        condition_tokens = _criteria_tokens(" ".join([str(indication), *[str(x) for x in conditions], eligibility]))
        if subtype_tokens and len(subtype_tokens & condition_tokens) / max(1, len(subtype_tokens)) >= 0.5:
            matched.append("subtype")
        else:
            missing.append("subtype")
        # Severity and treatment line use explicit protocol terms; no assumptions from study title.
        severity_words = {"mild", "moderate", "severe", "symptomatic", "nyha", "bmi", "class", "stage", "score", "obstructive"}
        severity_target = _criteria_tokens(criteria.get("severity"))
        severity_hits = severity_target & severity_words & _criteria_tokens(protocol_text)
        if severity_hits:
            matched.append("severity")
        else:
            missing.append("severity")
        treatment_words = {"inadequate", "response", "failed", "failure", "refractory", "prior",
                           "previous", "topical", "diet", "attempt", "surgery", "septal", "reduction",
                           "naive", "line", "therapy"}
        treatment_target = _criteria_tokens(criteria.get("treatment_line")) & treatment_words
        treatment_hits = treatment_target & _criteria_tokens(protocol_text)
        if treatment_hits and (len(treatment_hits) >= 2 or len(treatment_target) <= 1):
            matched.append("treatment_line")
        else:
            missing.append("treatment_line")
        contraindications = str(criteria.get("contraindications") or "").casefold()
        contraindication_tokens = _criteria_tokens(contraindications)
        protocol_tokens = _criteria_tokens(protocol_text)
        has_exclusions = bool(re.search(r"exclusion criteria|exclusion|excluded|not eligible", protocol_norm))
        if has_exclusions and (
            "contraindication" in contraindications or "exclusion" in contraindications
            or bool(contraindication_tokens & protocol_tokens)
        ):
            matched.append("contraindications")
        else:
            missing.append("contraindications")

    status = "mismatch" if mismatches else "verified" if len(matched) == len(CRITERIA) else "partial"
    reason = ("All five target criteria are matched to the protocol." if status == "verified" else
              "Protocol criteria conflict with the source-defined target cohort." if status == "mismatch" else
              "Protocol criteria are only partially mapped; do not promote the candidate cohort to an eligible-patient estimate.")
    return {"status": status, "matched_criteria": matched, "missing_criteria": missing,
            "mismatches": mismatches, "source": source, "method": method, "reason": reason}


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
                "conditions": trial.get("conditions") or [],
                "cohort_criteria": trial.get("cohort_criteria") or trial.get("market_criteria") or trial.get("protocol_criteria"),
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
        applicability = assess_protocol_applicability(trial, None, indication)
        applicability.update({"unit": "protocol_criteria_match", "country": target.get("territory"),
                               "date": ((trial.get("source") or {}).get("source_date") or
                                        (trial.get("source") or {}).get("retrieved_at"))})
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
    applicability = assess_protocol_applicability(trial, definition, indication)
    applicability.update({"unit": "protocol_criteria_match", "country": target.get("territory"),
                           "date": ((trial.get("source") or {}).get("source_date") or
                                        (trial.get("source") or {}).get("retrieved_at"))})
    target["protocol_applicability"] = applicability
    protocol["applicability"] = applicability
    protocol["status"] = "protocol_criteria_" + applicability["status"]
    direct, chains = [], []
    for r in scoped:
        if r.get("kind") == "direct":
            # A target population identifier is not enough if criteria differ.
            if r.get("criteria") == definition["criteria"]:
                direct.append(r)
                continue
            reason = "Direct count clinical criteria mismatch"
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


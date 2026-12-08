"""Create a pending financial review packet from a direct molecule dossier.

The original registry and literature requests must replay from the same cache.
No synthetic CatBoost metadata or automatic human approvals are produced.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

from .catboost import discover_program
from .discovery import discover
from .molecule_dossier import _key, _terms
from .identity_resolution import resolve_molecule
from .therapeutic_alternatives import search_alternatives, select_related_ncts

SCHEMA = "pharmaradar.commercial.direct_selection.v1"


def canonical_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _one(rows, predicate, label):
    matches = [row for row in rows if isinstance(row, dict) and predicate(row)]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {label}; found {len(matches)}")
    return matches[0]


def _replayed_searches(original, replayed):
    """Preserve original failures when offline replay has no cached response.

    Only a failed request becoming the expected offline cache miss is equivalent.
    A successful request becoming unavailable, different receipt, unexpected
    error, changed candidate, or formerly failed request becoming successful
    still requires a new draft.
    """
    if not isinstance(original, list) or not isinstance(replayed, list) or len(original) != len(replayed):
        return False
    for old, new in zip(original, replayed):
        if not isinstance(old, dict) or not isinstance(new, dict):
            return False
        if old == new:
            continue
        if (old.get("status") == new.get("status") == "partial" and
                old.get("page_error") and new.get("page_error") == "No cached response; offline mode" and
                {k: v for k, v in old.items() if k != "page_error"} ==
                {k: v for k, v in new.items() if k != "page_error"}):
            continue
        if (old.get("status") != "error" or new.get("status") != "error"
                or new.get("error") != "No cached response; offline mode"
                or "source" in old or "source" in new):
            return False
        if {k: v for k, v in old.items() if k != "error"} != {
                k: v for k, v in new.items() if k != "error"}:
            return False
    return True


def _is_chembl_offline_cache_miss(error):
    """Recognize only the canonical offline miss, with SourceClient's host prefix."""
    if not isinstance(error, str):
        return False
    return error.strip() in {
        "No cached response; offline mode",
        "www.ebi.ac.uk · No cached response; offline mode",
        "ebi.ac.uk · No cached response; offline mode",
    }


def _replayed_identity(original, replayed):
    """Compare identity evidence while preserving failed ChEMBL cache semantics.

    ChEMBL errors are not identity evidence. Failed live requests are not cached,
    so the ordinary offline review replay can only report the expected cache miss.
    The same source/query must still be failed on both sides; a successful response,
    changed query, changed candidate, or any other identity-field change is rejected.
    """
    if original == replayed:
        return True
    if not isinstance(original, dict) or not isinstance(replayed, dict):
        return False
    old_errors, new_errors = original.get("errors"), replayed.get("errors")
    if not isinstance(old_errors, list) or not isinstance(new_errors, list) or len(old_errors) != len(new_errors):
        return False
    for old, new in zip(old_errors, new_errors):
        if old == new:
            continue
        if (
            isinstance(old, dict) and isinstance(new, dict)
            and old.get("source") == new.get("source") == "ChEMBL"
            and old.get("query") == new.get("query")
            and isinstance(old.get("error"), str) and old.get("error").strip()
            # A semantic crosswalk conflict is identity evidence, not a failed
            # transport request; it must never be normalized to an offline miss.
            and not old.get("error").startswith("ChEMBL ID did not confirm the crosswalk")
            and _is_chembl_offline_cache_miss(new.get("error"))
            and {key: value for key, value in old.items() if key != "error"}
                == {key: value for key, value in new.items() if key != "error"}
        ):
            continue
        return False
    return (
        {key: value for key, value in original.items() if key != "errors"}
        == {key: value for key, value in replayed.items() if key != "errors"}
    )


def _replayed_discovery(original, replayed):
    return (_replayed_searches(original.get("searches"), replayed.get("searches"))
            and {k: v for k, v in original.items() if k != "searches"} ==
                {k: v for k, v in replayed.items() if k != "searches"})


def _changed_paths(original, replayed, prefix="", limit=24):
    """Report changed field paths only; never leak cached source payloads into logs."""
    if type(original) is not type(replayed):
        return [prefix or "<root>"]
    if isinstance(original, dict):
        paths = []
        for key in sorted(set(original) | set(replayed)):
            child = f"{prefix}.{key}" if prefix else str(key)
            if key not in original or key not in replayed:
                paths.append(child)
            else:
                paths.extend(_changed_paths(original[key], replayed[key], child, limit - len(paths)))
            if len(paths) >= limit:
                return paths[:limit]
        return paths[:limit]
    if isinstance(original, list):
        if len(original) != len(replayed):
            return [f"{prefix}.length"]
        paths = []
        for index, (old, new) in enumerate(zip(original, replayed)):
            paths.extend(_changed_paths(old, new, f"{prefix}[{index}]", limit - len(paths)))
            if len(paths) >= limit:
                return paths[:limit]
        return paths[:limit]
    return [] if original == replayed else [prefix or "<root>"]


def _replay_discovery(client, nct, previous, terms, indication, page_size):
    config = previous.get("replay_config")
    if not isinstance(config, dict):
        raise ValueError("Selected discovery has no immutable replay configuration; regenerate the draft")
    original_terms = config.get("molecule_terms")
    if (
        not isinstance(original_terms, list) or not original_terms
        or any(not isinstance(value, str) or not value.strip() for value in original_terms)
    ):
        raise ValueError("Original clinical discovery molecule terms are missing or invalid")
    if not isinstance(terms, list) or not terms or original_terms != terms:
        raise ValueError("Original clinical discovery terms differ from the resolved molecule identity")
    if config.get("focus_condition") != indication:
        raise ValueError("Selected indication differs from the original discovery focus")
    if config.get("page_size") != page_size:
        raise ValueError("Clinical discovery page size differs from the original request")
    max_queries = config.get("max_queries")
    if isinstance(max_queries, bool) or not isinstance(max_queries, int) or not 1 <= max_queries <= 16:
        raise ValueError("Original clinical discovery query budget is missing or invalid")
    focus_aliases = config.get("focus_aliases")
    if not isinstance(focus_aliases, list) or len(focus_aliases) > 20 or any(
        not isinstance(value, str) or not value.strip() for value in focus_aliases
    ):
        raise ValueError("Original clinical discovery aliases are missing or invalid")
    return discover(
        client, nct, page_size, max_queries, molecule_terms=original_terms,
        focus_condition=indication, focus_aliases=focus_aliases,
    )


def prepare_direct_review(draft, client, indication, nct, *, page_size=None):
    """Replay cached evidence and build the shared, explicitly pending model input."""
    if (not isinstance(draft, dict) or
            draft.get("schema") != "pharmaradar.commercial.molecule_dossier.v1" or
            draft.get("status") != "preliminary_not_approved" or
            draft.get("selection_source") != "user_query" or
            draft.get("ranking_provenance") is not None or
            draft.get("review_gates") != {"identity": "pending", "commercial": "pending"}):
        raise ValueError("Expected a pending direct molecule dossier")
    if not isinstance(indication, str) or not indication.strip():
        raise ValueError("Select an exact indication from the draft")
    if not isinstance(nct, str) or not re.fullmatch(r"NCT[0-9]{8}", nct):
        raise ValueError("Select a valid NCT from the draft")
    terms = draft.get("search_terms")
    if not isinstance(terms, list) or not terms or terms != _terms(draft["molecule"], terms[1:]):
        raise ValueError("Invalid direct molecule search terms")
    identity = draft.get("identity_resolution")
    if identity is not None:
        if not isinstance(identity, dict) or identity.get("schema") != "pharmaradar.commercial.identity_resolution.v1":
            raise ValueError("Invalid identity resolution evidence")
        original_terms = identity.get("clinical_search_terms")
        if not isinstance(original_terms, list) or not original_terms or terms != _terms(original_terms[0], original_terms[1:]):
            raise ValueError("Draft search terms differ from the automatic identity suggestions")
        # Recompute the resolver from the same source cache and pinned GRLS.
        # No failed or changed resolver response may be promoted silently.
        replayed_identity = resolve_molecule(client, identity.get("query"))
        if not _replayed_identity(identity, replayed_identity):
            changed = _changed_paths(identity, replayed_identity)
            raise ValueError(
                "Automatic identity evidence changed; regenerate the draft "
                + "(" + ", ".join(changed[:16]) + ")"
            )
    stored_page_size = (draft.get("search_config") or {}).get("page_size")
    if page_size is None:
        page_size = stored_page_size if stored_page_size is not None else 20
    if stored_page_size is not None and stored_page_size != page_size:
        raise ValueError("Use the same page_size as the original molecule dossier")
    if not 1 <= page_size <= 50:
        raise ValueError("page_size must be 1..50")

    row = _one(draft.get("indication_dossiers", []),
        lambda x: x.get("indication") == indication and x.get("anchor_nct") == nct,
        "selected indication and anchor NCT")
    if row.get("error") is not None or row.get("selection_status") != "provisional_not_approved":
        raise ValueError("Selected indication did not complete preliminary discovery")
    previous = row.get("discovery")
    if not isinstance(previous, dict):
        raise ValueError("Selected indication has no discovery evidence")
    triage = previous.get("review_triage") or {}
    focus_terms = triage.get("focus_terms")
    if (triage.get("focus_condition") != indication or not isinstance(focus_terms, list)
            or not focus_terms or focus_terms[0] != indication):
        raise ValueError("Selected discovery must be scoped to the exact indication")

    stored_registry = draft.get("registry") or {}
    stored_match = _one(stored_registry.get("exact_matches", []),
        lambda x: x.get("nct") == nct, "exact registry match")
    registry = discover_program(client, {"label": terms[0], "search_terms": terms,
        "identity_status": "not_independently_verified"}, page_size)
    match = _one(registry["exact_matches"], lambda x: x.get("nct") == nct,
                 "replayed exact registry match")
    if match != stored_match or not _replayed_searches(stored_registry.get("searches"), registry["searches"]):
        raise ValueError("Registry evidence changed; use the original cache or regenerate the draft")
    identity_terms = identity.get("clinical_search_terms")
    evidence = _replay_discovery(client, nct, previous, identity_terms, indication, page_size)
    if not _replayed_discovery(previous, evidence):
        changed = _changed_paths(previous, evidence)
        detail = ", ".join(changed) if changed else "unclassified evidence fields"
        raise ValueError("Clinical/literature evidence changed at fields: " + detail +
                         "; use the original cache or regenerate the draft")
    alternatives = row.get("therapeutic_alternatives")
    if alternatives is not None:
        if not isinstance(alternatives, dict):
            raise ValueError("Invalid therapeutic alternative evidence")
        replayed = search_alternatives(client, evidence["cohort"], indication, terms,
            related_ncts=select_related_ncts(registry["exact_matches"], indication, nct, terms))
        # Sources with a failed original request may replay as an offline miss;
        # successful receipts, candidates, scopes and all other fields must match.
        old_sources, new_sources = alternatives.get("sources"), replayed.get("sources")
        if not isinstance(old_sources, list) or not isinstance(new_sources, list) or len(old_sources) != len(new_sources):
            raise ValueError("Therapeutic alternative evidence changed; regenerate the draft")
        sources_match = all(
            old == new or (
                old.get("status") == new.get("status") == "error"
                and old.get("receipt") is None and new.get("receipt") is None
                and new.get("error") == "No cached response; offline mode"
                and {k: v for k, v in old.items() if k != "error"} ==
                    {k: v for k, v in new.items() if k != "error"})
            for old, new in zip(old_sources, new_sources))
        if (not sources_match or
                {k: v for k, v in alternatives.items() if k != "sources"} !=
                {k: v for k, v in replayed.items() if k != "sources"}):
            raise ValueError("Therapeutic alternative evidence changed; use the original cache or regenerate the draft")
    # Retain original retrieval diagnostics, not the offline cache-miss wording.
    evidence = deepcopy(previous)

    candidate = {
        "nct": nct, "label": terms[0], "molecule_id": None, "indication": indication,
        "ranking_provenance": None,
        "selection_provenance": {
            "schema": SCHEMA, "source": "user_query", "query": terms[0],
            "search_terms": terms, "nct": nct, "indication": indication,
            "draft_sha256": canonical_digest(draft), "page_size": page_size,
            "registry_source": match["source"], "cohort_source": evidence["cohort"]["source"],
        },
        "registry_match": {**deepcopy(match), "exact_match": True,
            "searches": deepcopy(stored_registry["searches"]),
            "partial_candidates": deepcopy(registry["candidate_matches"])},
        "discovery": deepcopy(evidence),
        "research_context": {
            "russian_market_evidence": deepcopy(draft.get("russian_market_evidence", [])),
            "cointervention_candidates": deepcopy(row.get("cointervention_candidates", [])),
            "therapeutic_alternatives": deepcopy(row.get("therapeutic_alternatives")),
            "therapeutic_alternatives_replay_status": "replayed_context_only" if alternatives is not None else None,
            "global_literature": deepcopy(draft.get("global_literature")),
            "limitations": deepcopy(draft.get("limitations", [])),
            "warning": "Context only; no comparator, price, cohort, rights or clinical value is approved.",
        },
    }
    if identity is not None:
        candidate["identity_resolution"] = deepcopy(identity)
    validate_direct_selection(candidate)

    template = Path(__file__).with_name("templates") / "commercial_dossier.template.json"
    packet = json.loads(template.read_text(encoding="utf-8"))
    packet["candidate"].update(candidate)
    packet["candidate"]["review_decisions"]["nct"] = nct
    packet["review_packet"] = {
        "schema": "pharmaradar.commercial.review_packet.v1",
        "status": "pending_human_review",
        "required_gates": ["Confirm substance, intervention role, formulation and indication.",
                           "Review cohort, all commercial inputs and both cash-flow perspectives."],
        "warning": "No rank or financial input is inferred. Both approval digests are pending.",
    }
    return packet


def validate_direct_selection(candidate):
    """Validate explicit non-ranked provenance and scope; approvals remain separate."""
    origin = candidate.get("selection_provenance")
    if not isinstance(origin, dict) or origin.get("schema") != SCHEMA or origin.get("source") != "user_query":
        raise ValueError("Direct dossier requires explicit user-query selection provenance")
    if "ranking_provenance" not in candidate or candidate["ranking_provenance"] is not None:
        raise ValueError("Direct dossier must not contain CatBoost ranking provenance")
    if "molecule_id" not in candidate or candidate["molecule_id"] is not None:
        raise ValueError("Direct dossier must not claim an unverified external molecule ID")
    if any(origin.get(key) != candidate.get(field) for key, field in
           (("query", "label"), ("nct", "nct"), ("indication", "indication"))):
        raise ValueError("Direct selection provenance must match the candidate label, NCT and indication")
    if not re.fullmatch(r"[0-9a-f]{64}", str(origin.get("draft_sha256", ""))):
        raise ValueError("Direct selection requires a valid draft SHA-256")
    terms = origin.get("search_terms")
    if not isinstance(terms, list) or not terms or terms != _terms(candidate["label"], terms[1:]):
        raise ValueError("Direct search terms must match the candidate label")
    identity = candidate.get("identity_resolution")
    if identity is not None:
        if not isinstance(identity, dict) or identity.get("review_status") != "pending":
            raise ValueError("Invalid automatic identity evidence")
        proposed = identity.get("clinical_search_terms")
        if not isinstance(proposed, list) or not proposed or terms != _terms(proposed[0], proposed[1:]):
            raise ValueError("Automatic identity evidence does not match selected search terms")
    keys = {_key(term) for term in terms}
    registry = candidate.get("registry_match") or {}
    cohort = (candidate.get("discovery") or {}).get("cohort") or {}
    if registry.get("exact_match") is not True or any(
            part.get("nct") != candidate["nct"] for part in (registry, cohort)):
        raise ValueError("Direct selection requires an exact registry and individual NCT match")
    if (origin.get("registry_source") != registry.get("source") or
            origin.get("cohort_source") != cohort.get("source") or
            not origin.get("registry_source") or not origin.get("cohort_source")):
        raise ValueError("Direct selection source receipts do not match the retained evidence")
    matched_terms = registry.get("matched_search_terms") or []
    names = registry.get("matched_interventions") or []
    exact_names = {_key(name) for name in names} & keys & {_key(t) for t in matched_terms}
    if not exact_names or not set(registry.get("matched_intervention_types", [])) & {"DRUG", "BIOLOGICAL"}:
        raise ValueError("Direct selection requires an exact drug or biological intervention")
    if not any(isinstance(i, dict) and i.get("type") in {"DRUG", "BIOLOGICAL"}
               and _key(i.get("name", "")) in exact_names
               for i in cohort.get("interventions", [])):
        raise ValueError("Direct individual protocol does not contain the matched drug or biological")
    if candidate["indication"] not in cohort.get("conditions", []) or candidate["indication"] not in registry.get("conditions", []):
        raise ValueError("Direct indication must match the individual and search registry condition")
    discovery = candidate["discovery"]
    if (discovery.get("review_triage") or {}).get("focus_condition") != candidate["indication"]:
        raise ValueError("Direct literature evidence must match the selected indication")
    for hit in discovery.get("evidence_candidates", []):
        if hit.get("parameter") != "clinical_evidence" and hit.get("condition_query") != candidate["indication"]:
            raise ValueError("Direct dossier contains an epidemiology candidate from another indication")
    return origin

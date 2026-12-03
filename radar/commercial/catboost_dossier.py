"""Prepare an evidence-linked review packet from a CatBoost Top-10 selection.

The bridge revalidates the ranking file, the prior CatBoost batch, and the
selected exact ClinicalTrials.gov intervention match. It never approves
molecule identity or commercial assumptions automatically.
"""
from datetime import datetime
import math
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlparse

from .catboost import discover_program, from_catboost
from .discovery import discover


NCT_PATTERN = re.compile(r"^NCT[0-9]{8}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _normal(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(char for char in value if char.isalnum())


def _snapshot(source, name):
    if not isinstance(source, dict):
        raise ValueError(f"{name}: source snapshot is required")
    source_url = source.get("url")
    parsed = urlparse(source_url if isinstance(source_url, str) else "")
    if parsed.scheme != "https" or parsed.hostname != "clinicaltrials.gov":
        raise ValueError(f"{name}: expected a ClinicalTrials.gov source URL")
    if not SHA256_PATTERN.fullmatch(str(source.get("sha256", ""))):
        raise ValueError(f"{name}: expected a valid SHA-256")
    try:
        datetime.fromisoformat(str(source.get("retrieved_at", "")).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name}: invalid source retrieval timestamp") from exc
    return {
        "url": source["url"],
        "retrieved_at": source["retrieved_at"],
        "sha256": source["sha256"],
    }


def _find_one(rows, predicate, name):
    found = [row for row in rows if isinstance(row, dict) and predicate(row)]
    if len(found) != 1:
        raise ValueError(f"{name}: expected exactly one matching record, found {len(found)}")
    return found[0]


def prepare_dossier_packet(
    ranking_path,
    batch,
    molecule_id,
    nct,
    client,
    page_size=20,
    max_queries=16,
    *, focus_condition=None, focus_aliases=(),
):
    """Build a pending dossier input for one selected CatBoost molecule/NCT pair.

    The same cache directory used by catboost-batch should be supplied through
    the SourceClient so the intervention-search receipts can be replayed.
    """
    if not isinstance(molecule_id, str) or not molecule_id.strip():
        raise ValueError("molecule_id must be a non-empty string")
    molecule_id = molecule_id.strip()
    if not isinstance(nct, str) or not NCT_PATTERN.fullmatch(nct.strip().upper()):
        raise ValueError("nct must be NCT followed by eight digits")
    nct = nct.strip().upper()
    if not 1 <= page_size <= 50 or not 1 <= max_queries <= 16:
        raise ValueError("page_size must be 1..50 and max_queries 1..16")

    manifest = from_catboost(Path(ranking_path), limit=10)
    if not isinstance(batch, dict) or batch.get("schema") != "pharmaradar.commercial.catboost_batch.v1":
        raise ValueError("Expected a CatBoost batch result")
    for field in ("ranking_source", "ranking_type", "ranking_sha256", "ranking_date", "model_event"):
        if batch.get(field) != manifest.get(field):
            raise ValueError(f"CatBoost batch {field} does not match the ranking file")
    if not isinstance(batch.get("ranking_sha256"), str) or not SHA256_PATTERN.fullmatch(batch["ranking_sha256"]):
        raise ValueError("CatBoost batch is missing a valid ranking SHA-256")

    expected_programs = manifest["programs"]
    batch_programs = batch.get("programs")
    if not isinstance(batch_programs, list) or len(batch_programs) != len(expected_programs):
        raise ValueError("CatBoost batch must contain every row from the Top-10 manifest")

    for expected in expected_programs:
        row = _find_one(
            batch_programs,
            lambda item: item.get("molecule_id") == expected["molecule_id"],
            f"CatBoost batch molecule {expected['molecule_id']}",
        )
        try:
            row_score = float(row.get("catboost_score"))
        except (TypeError, ValueError) as exc:
            raise ValueError("CatBoost batch row has an invalid score") from exc
        if (
            row.get("rank") != expected["rank"]
            or row.get("label") != expected["label"]
            or row.get("id") != expected["id"]
            or row.get("identity_status") != expected["identity_status"]
            or not math.isclose(
                row_score, float(expected["catboost_score"]),
                rel_tol=0.0, abs_tol=1e-12,
            )
        ):
            raise ValueError("CatBoost batch row does not match the checksum-pinned ranking manifest")

    program = _find_one(
        expected_programs,
        lambda item: item.get("molecule_id") == molecule_id,
        f"Top-10 molecule {molecule_id}",
    )
    batch_row = _find_one(
        batch_programs,
        lambda item: item.get("molecule_id") == molecule_id,
        f"CatBoost batch molecule {molecule_id}",
    )
    if program.get("identity_status") == "manual_review_required":
        raise ValueError(
            "Molecule identity is flagged for manual review; resolve it before literature-to-market mapping"
        )

    prior_discovery = batch_row.get("discovery")
    if not isinstance(prior_discovery, dict):
        raise ValueError("Selected CatBoost batch row has no clinical discovery result")
    prior_matches = prior_discovery.get("exact_matches")
    if not isinstance(prior_matches, list):
        raise ValueError("Selected CatBoost batch row has no exact-match list")
    prior_match = _find_one(
        prior_matches,
        lambda item: item.get("nct") == nct,
        f"Exact NCT {nct} in the selected CatBoost batch row",
    )

    # Re-run the existing exact-name search from the checksum-pinned molecule
    # manifest. This prevents a hand-edited batch JSON from inventing a link.
    current_discovery = discover_program(client, program, page_size)
    current_matches = current_discovery.get("exact_matches") or []
    selected_match = _find_one(
        current_matches,
        lambda item: item.get("nct") == nct,
        f"Current exact ClinicalTrials.gov match {nct}",
    )
    prior_source = _snapshot(prior_match.get("source"), "batch exact-match source")
    current_source = _snapshot(selected_match.get("source"), "revalidated exact-match source")
    if prior_source["sha256"] != current_source["sha256"]:
        raise ValueError(
            "The selected registry snapshot differs from the CatBoost batch; reuse the same cache or rerun catboost-batch"
        )

    matched_terms = selected_match.get("matched_search_terms")
    matched_interventions = selected_match.get("matched_interventions")
    if not isinstance(matched_terms, list) or not matched_terms:
        raise ValueError("Exact match has no retained search-term provenance")
    if not isinstance(matched_interventions, list) or not matched_interventions:
        raise ValueError("Exact match has no retained intervention name")
    expected_terms = {_normal(term) for term in program.get("search_terms", [])}
    if not any(_normal(term) in expected_terms for term in matched_terms):
        raise ValueError("Exact match search term is not present in the selected molecule manifest")

    molecule_terms = [program.get("label")] + list(program.get("search_terms") or [])
    clinical_discovery = discover(
        client, nct, page_size, max_queries, molecule_terms=molecule_terms,
        **({"focus_condition": focus_condition, "focus_aliases": focus_aliases}
           if focus_condition is not None or focus_aliases else {}),
    )
    cohort = clinical_discovery.get("cohort") if isinstance(clinical_discovery, dict) else None
    if not isinstance(cohort, dict) or cohort.get("nct") != nct:
        raise ValueError("Clinical discovery did not return the selected NCT")
    cohort_source = _snapshot(cohort.get("source"), "clinical cohort source")

    ranking_provenance = {
        "schema": manifest["schema"],
        "ranking_type": manifest["ranking_type"],
        "ranking_source": manifest["ranking_source"],
        "ranking_sha256": manifest["ranking_sha256"],
        "ranking_date": manifest["ranking_date"],
        "rank": program["rank"],
        "molecule_id": program["molecule_id"],
        "label": program["label"],
        "catboost_score": program["catboost_score"],
        "baseline_phase": program["baseline_phase"],
        "historical_trial_count": program["historical_trial_count"],
        "days_since_last_post": program["days_since_last_post"],
        "model_event": manifest["model_event"],
        "score_interpretation": "Uncalibrated ranking score; not a probability of approval or commercial success.",
    }
    registry_match = {
        "nct": nct,
        "exact_match": True,
        "matched_search_terms": list(matched_terms),
        "matched_interventions": list(matched_interventions),
        "matched_intervention_types": list(selected_match.get("matched_intervention_types") or []),
        "title": selected_match.get("title"),
        "official_title": selected_match.get("official_title"),
        "conditions": list(selected_match.get("conditions") or []),
        "phases": list(selected_match.get("phases") or []),
        "overall_status": selected_match.get("overall_status"),
        "last_update": selected_match.get("last_update"),
        "lead_sponsor": selected_match.get("lead_sponsor"),
        "source": current_source,
        "searches": current_discovery.get("searches") or [],
        "unsearched": current_discovery.get("unsearched") or [],
        "partial_candidates": current_discovery.get("candidate_matches") or [],
        "limitations": [
            "An exact intervention-name match is not proof of active-ingredient identity.",
            "The reviewer must confirm the molecule, intervention role, formulation and indication.",
            "Clinical trial eligibility is not the Russian addressable population.",
        ],
    }

    def missing(reason):
        return {"value": None, "status": "missing", "missing_reason": reason}

    return {
        "schema_version": 1,
        "review_packet": {
            "schema": "pharmaradar.commercial.review_packet.v1",
            "status": "pending_human_review",
            "required_gates": [
                "Confirm the ranked molecule and exact intervention identity.",
                "Confirm the selected NCT and indication-specific cohort.",
                "Review every source candidate and every commercial scenario.",
                "Approve the complete model input only after all edits are finished.",
            ],
            "warning": (
                "CatBoost score is not an approval probability. This packet contains no inferred "
                "Russian patient count, price, market share, license terms or manufacturing costs."
            ),
        },
        "candidate": {
            "nct": nct,
            "molecule_id": program["molecule_id"],
            "label": program["label"],
            "indication": None,
            "ranking_provenance": ranking_provenance,
            "registry_match": registry_match,
            "identity_review": {
                "status": "pending",
                "reviewer": "",
                "reviewed_at": "",
                "rationale": "",
                "evidence_locator": "",
                "molecule_identity_confirmed": False,
                "intervention_identity_confirmed": False,
                "indication_match_confirmed": False,
                "approved_evidence_sha256": "",
            },
            "review": {
                "status": "pending",
                "reviewer": "",
                "reviewed_at": "",
                "rationale": "",
                "approved_input_sha256": "",
            },
            "discovery": clinical_discovery,
            "review_decisions": {
                "kind": None,
                "nct": nct,
                "reviews": {},
                "assumptions": {},
            },
        },
        "patient_forecast": {
            "inputs": {
                "base_year": missing("Set the first full treatment calendar year after launch."),
                "horizon_years": missing("Set an explicit forecast horizon."),
            }
        },
        "integration": {
            "currency": None,
            "treatment_unit": None,
            "price_basis": None,
            "launch_event_id": "commercial_launch",
        },
        "cashflow_coverage": {
            "izvarino": {
                "status": "incomplete",
                "reviewer": "",
                "reviewed_at": "",
                "rationale": "Pending review; add every known and explicitly missing Izvarino cash-flow item.",
            },
            "manufacturing_partner": {
                "status": "not_modelled",
                "reviewer": "",
                "reviewed_at": "",
                "rationale": "No manufacturing route or partner cash-flow terms have been confirmed.",
            },
        },
        "cashflow_model": {
            "currency": None,
            "base_year": None,
            "horizon_years": None,
            "money_basis": None,
            "discount_rate_basis": None,
            "tax_treatment": {"izvarino": None, "manufacturing_partner": None},
            "discount_rate": {
                "izvarino": missing("Supply a reviewed rate or explain why it is unavailable."),
                "manufacturing_partner": missing("Supply a reviewed partner rate or explain why it is unavailable."),
            },
            "routes": {"izvarino": None, "manufacturing_partner": None},
            "events": [{
                "id": "commercial_launch",
                "parent_event_id": None,
                "year": None,
                "conditional_probability": missing("Supply a program-specific probability or retain as unknown."),
            }],
            "cash_flows": [],
        },
    }

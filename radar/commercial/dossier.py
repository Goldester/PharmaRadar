"""Reviewed-candidate to patient forecast and cash-flow dossier pipeline."""
from copy import deepcopy
from datetime import date, datetime
from html import escape
import hashlib
import json
import math
import re
from urllib.parse import urlparse

from .cashflow_engine import calculate as calculate_cashflow
from .patient_cashflow_adapter import attach_patient_forecast_sales
from .patient_forecast import calculate_forecast
from .review import reviewed_inputs
from .direct_review import validate_direct_selection


SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _canonical_sha256(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def identity_approval_digest(payload):
    """Digest the ranking, registry match, indication and clinical evidence being approved."""
    if not isinstance(payload, dict) or not isinstance(payload.get("candidate"), dict):
        raise ValueError("A dossier candidate is required to calculate identity approval digest")
    candidate = payload["candidate"]
    keys = (
        "nct", "molecule_id", "label", "indication", "ranking_provenance",
        "registry_match", "discovery",
    )
    if "selection_provenance" in candidate:
        keys += ("selection_provenance",)
    if "identity_resolution" in candidate:
        keys += ("identity_resolution",)
    identity_bundle = {
        "schema_version": payload.get("schema_version"),
        "candidate": {key: candidate.get(key) for key in keys},
    }
    return _canonical_sha256(identity_bundle)


def candidate_approval_digest(payload):
    """Digest all dossier inputs except the approval record that stores this digest."""
    if not isinstance(payload, dict) or not isinstance(payload.get("candidate"), dict):
        raise ValueError("A dossier candidate is required to calculate candidate approval digest")
    unsigned = deepcopy(payload)
    unsigned["candidate"].pop("review", None)
    return _canonical_sha256(unsigned)


def _validate_snapshot_reference(source, name, *, allow_demo=False):
    if not isinstance(source, dict):
        raise ValueError(f"{name}: source snapshot is required")
    source_url = source.get("url")
    parsed = urlparse(source_url if isinstance(source_url, str) else "")
    official_registry = parsed.scheme == "https" and parsed.hostname == "clinicaltrials.gov"
    synthetic_placeholder = (
        allow_demo
        and source.get("synthetic_demo") is True
        and source.get("source_type") == "synthetic_clinicaltrials_api_cache"
        and parsed.scheme == "https"
        and parsed.hostname == "example.org"
        and "NCT99999999" in parsed.path
    )
    if not (official_registry or synthetic_placeholder):
        raise ValueError(f"{name}: expected a ClinicalTrials.gov source URL or an explicitly marked demo-only placeholder")
    if not SHA256_PATTERN.fullmatch(str(source.get("sha256", ""))):
        raise ValueError(f"{name}: expected a valid SHA-256")
    try:
        datetime.fromisoformat(str(source.get("retrieved_at", "")).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name}: invalid source retrieval timestamp") from exc



def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name}: a non-empty string is required")
    return value.strip()


def _reviewed_evidence(inputs):
    normalized = {}
    for field, raw in inputs.items():
        if not isinstance(raw, dict):
            raise ValueError(f"reviewed_inputs.{field}: expected an evidence object")
        item = deepcopy(raw)
        status = item.get("status")
        if status == "estimate":
            source = item.get("source")
            if not isinstance(source, dict):
                raise ValueError(f"reviewed_inputs.{field}: expected retained source details")
            publication = source.get("publication")
            parsed = urlparse(publication if isinstance(publication, str) else "")
            if parsed.scheme != "https" or parsed.hostname != "europepmc.org":
                raise ValueError(f"reviewed_inputs.{field}: invalid Europe PMC publication URL")
            review = item.get("review")
            if not isinstance(review, dict):
                raise ValueError(f"reviewed_inputs.{field}: reviewer record is required")
            _text(review.get("reviewer"), f"reviewed_inputs.{field}.review.reviewer")
            try:
                date.fromisoformat(_text(
                    review.get("reviewed_at"), f"reviewed_inputs.{field}.review.reviewed_at"
                ))
            except ValueError as exc:
                raise ValueError(f"reviewed_inputs.{field}: reviewed_at must be YYYY-MM-DD") from exc
            _text(item.get("method"), f"reviewed_inputs.{field}.method")
            item["source_detail"] = source
            item["source"] = f"Europe PMC source record: {publication}"
        elif status == "scenario":
            _text(item.get("assumption"), f"reviewed_inputs.{field}.assumption")
        else:
            raise ValueError(
                f"reviewed_inputs.{field}: only reviewed estimates or explicit scenarios are allowed"
            )
        normalized[field] = item
    return normalized


def _validate_candidate(candidate, payload, *, allow_demo=False):
    if not isinstance(candidate, dict):
        raise ValueError("candidate: expected an object")
    if not allow_demo:
        for field in ("identity_review", "review"):
            approval = candidate.get(field)
            if isinstance(approval, dict) and (
                approval.get("demo_only") is True
                or str(approval.get("reviewer") or "").strip().casefold().startswith("demo only")
            ):
                raise ValueError("Synthetic demo approvals are invalid outside the isolated demo profile")
    nct = _text(candidate.get("nct"), "candidate.nct").upper()
    if len(nct) != 11 or not nct.startswith("NCT") or not nct[3:].isdigit():
        raise ValueError("candidate.nct: expected NCT followed by eight digits")
    label = _text(candidate.get("label"), "candidate.label")
    indication = _text(candidate.get("indication"), "candidate.indication")

    direct = "selection_provenance" in candidate
    ranking = candidate.get("ranking_provenance")
    if direct:
        validate_direct_selection(candidate)
        molecule_id = None
    else:
        molecule_id = _text(candidate.get("molecule_id"), "candidate.molecule_id")
        if not isinstance(ranking, dict):
            raise ValueError("candidate.ranking_provenance is required for a CatBoost dossier")
        if ranking.get("schema") != "pharmaradar.commercial.catboost_manifest.v1":
            raise ValueError("candidate.ranking_provenance.schema is not a supported CatBoost manifest")
        if ranking.get("ranking_type") != "catboost_phase_transition":
            raise ValueError("candidate.ranking_provenance must identify the CatBoost phase-transition ranking")
        _text(ranking.get("ranking_source"), "candidate.ranking_provenance.ranking_source")
        if not SHA256_PATTERN.fullmatch(str(ranking.get("ranking_sha256", ""))):
            raise ValueError("candidate.ranking_provenance.ranking_sha256 must be a valid SHA-256")
        try:
            date.fromisoformat(_text(ranking.get("ranking_date"), "candidate.ranking_provenance.ranking_date"))
        except ValueError as exc:
            raise ValueError("candidate.ranking_provenance.ranking_date must be YYYY-MM-DD") from exc
        rank = ranking.get("rank")
        if isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= 10:
            raise ValueError("candidate.ranking_provenance.rank must be between 1 and 10")
        if ranking.get("molecule_id") != molecule_id or ranking.get("label") != label:
            raise ValueError("candidate molecule_id/label must match the CatBoost ranking provenance")
        try:
            score = float(ranking.get("catboost_score"))
            phase = float(ranking.get("baseline_phase"))
        except (TypeError, ValueError) as exc:
            raise ValueError("candidate ranking score and baseline phase must be numeric") from exc
        if not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError("candidate CatBoost score must be finite and between 0 and 1")
        if not math.isfinite(phase) or not 0 <= phase <= 4:
            raise ValueError("candidate baseline phase must be finite and between 0 and 4")
        _text(ranking.get("model_event"), "candidate.ranking_provenance.model_event")

    registry_match = candidate.get("registry_match")
    if not isinstance(registry_match, dict) or registry_match.get("nct") != nct:
        raise ValueError("candidate.registry_match.nct must match candidate.nct")
    if registry_match.get("exact_match") is not True:
        raise ValueError("candidate.registry_match must be an exact intervention-name match")
    for field in ("matched_search_terms", "matched_interventions"):
        values = registry_match.get(field)
        if not isinstance(values, list) or not values or not all(
            isinstance(value, str) and value.strip() for value in values
        ):
            raise ValueError(f"candidate.registry_match.{field} must contain retained exact-match values")
    _validate_snapshot_reference(registry_match.get("source"), "candidate.registry_match.source",
                                 allow_demo=allow_demo)

    identity_review = candidate.get("identity_review")
    if not isinstance(identity_review, dict) or identity_review.get("status") != "approved":
        raise ValueError("candidate.identity_review.status must be approved before dossier modeling")
    review = candidate.get("review")
    if not isinstance(review, dict) or review.get("status") != "approved":
        raise ValueError("candidate.review.status must be approved before financial modeling")
    _text(identity_review.get("reviewer"), "candidate.identity_review.reviewer")
    _text(identity_review.get("rationale"), "candidate.identity_review.rationale")
    _text(identity_review.get("evidence_locator"), "candidate.identity_review.evidence_locator")
    try:
        date.fromisoformat(_text(
            identity_review.get("reviewed_at"), "candidate.identity_review.reviewed_at"
        ))
    except ValueError as exc:
        raise ValueError("candidate.identity_review.reviewed_at must be YYYY-MM-DD") from exc
    for field in (
        "molecule_identity_confirmed",
        "intervention_identity_confirmed",
        "indication_match_confirmed",
    ):
        if identity_review.get(field) is not True:
            raise ValueError(f"candidate.identity_review.{field} must be explicitly confirmed")
    expected_identity_digest = identity_approval_digest(payload)
    if identity_review.get("approved_evidence_sha256") != expected_identity_digest:
        raise ValueError(
            "candidate identity evidence changed after review; recalculate identity-digest and obtain approval again"
        )

    _text(review.get("reviewer"), "candidate.review.reviewer")
    _text(review.get("rationale"), "candidate.review.rationale")
    try:
        date.fromisoformat(_text(review.get("reviewed_at"), "candidate.review.reviewed_at"))
    except ValueError as exc:
        raise ValueError("candidate.review.reviewed_at must be YYYY-MM-DD") from exc
    expected_approval_digest = candidate_approval_digest(payload)
    if review.get("approved_input_sha256") != expected_approval_digest:
        raise ValueError(
            "dossier inputs changed after approval; recalculate approval-digest and obtain approval again"
        )

    discovery = candidate.get("discovery")
    decisions = candidate.get("review_decisions")
    if not isinstance(discovery, dict) or not isinstance(decisions, dict):
        raise ValueError("candidate.discovery and candidate.review_decisions are required")
    cohort = discovery.get("cohort")
    if not isinstance(cohort, dict) or cohort.get("nct") != nct:
        raise ValueError("candidate.discovery.cohort.nct must match candidate.nct")
    _validate_snapshot_reference(cohort.get("source"), "candidate.discovery.cohort.source",
                                 allow_demo=payload.get("demo_profile") is True)
    if decisions.get("nct") != nct:
        raise ValueError("candidate.review_decisions.nct must match candidate.nct")
    reviewed = reviewed_inputs(discovery, decisions)
    if reviewed.get("nct") != nct:
        raise ValueError("reviewed input NCT does not match the selected candidate")
    return {
        "nct": nct,
        "molecule_id": molecule_id,
        "label": label,
        "indication": indication,
        "ranking_provenance": deepcopy(ranking),
        **({"selection_provenance": deepcopy(candidate["selection_provenance"]),
            "research_context": deepcopy(candidate.get("research_context"))} if direct else {}),
        **({"identity_resolution": deepcopy(candidate["identity_resolution"])} if direct and "identity_resolution" in candidate else {}),
        "registry_match": deepcopy(registry_match),
        "identity_review": deepcopy(identity_review),
        "review": deepcopy(review),
        "discovery": deepcopy(discovery),
        "review_decisions": deepcopy(decisions),
        "reviewed_inputs": reviewed,
    }

def _validate_cashflow_coverage(coverage, model):
    if not isinstance(coverage, dict):
        raise ValueError("cashflow_coverage must explicitly attest both economic perspectives")
    if not isinstance(model, dict) or not isinstance(model.get("cash_flows"), list):
        raise ValueError("cashflow_model.cash_flows must be supplied before coverage review")
    routes = model.get("routes")
    if not isinstance(routes, dict):
        raise ValueError("cashflow_model.routes must be supplied before coverage review")
    for perspective in ("izvarino", "manufacturing_partner"):
        record = coverage.get(perspective)
        if not isinstance(record, dict):
            raise ValueError(f"cashflow_coverage.{perspective}: review record is required")
        status = record.get("status")
        allowed = {"complete", "incomplete"}
        if perspective == "manufacturing_partner":
            allowed.add("not_modelled")
        if status not in allowed:
            raise ValueError(f"cashflow_coverage.{perspective}.status: expected one of {sorted(allowed)}")
        _text(record.get("reviewer"), f"cashflow_coverage.{perspective}.reviewer")
        _text(record.get("rationale"), f"cashflow_coverage.{perspective}.rationale")
        try:
            date.fromisoformat(_text(
                record.get("reviewed_at"), f"cashflow_coverage.{perspective}.reviewed_at"
            ))
        except ValueError as exc:
            raise ValueError(
                f"cashflow_coverage.{perspective}.reviewed_at must be YYYY-MM-DD"
            ) from exc
        owned = [
            flow for flow in model["cash_flows"]
            if isinstance(flow, dict) and flow.get("owner") == perspective
        ]
        if status == "not_modelled":
            if perspective != "manufacturing_partner" or routes.get(perspective) is not None or owned:
                raise ValueError(
                    "manufacturing_partner can be not_modelled only when its route is null and it has no cash-flow rows"
                )
            continue
        if not owned:
            raise ValueError(f"cashflow_coverage.{perspective}: add explicit owned cash-flow rows")
        missing_rows = [
            flow for flow in owned
            if isinstance(flow.get("amount"), dict) and flow["amount"].get("status") == "missing"
        ]
        if status == "incomplete" and not missing_rows:
            raise ValueError(
                f"cashflow_coverage.{perspective}: incomplete coverage requires at least one explicit missing cash-flow row"
            )
        if status == "complete" and missing_rows:
            raise ValueError(
                f"cashflow_coverage.{perspective}: complete coverage cannot contain missing cash-flow amounts"
            )



def _partial_cashflow(model, integration, coverage, forecast):
    model = model if isinstance(model, dict) else {}
    integration = integration if isinstance(integration, dict) else {}
    coverage = coverage if isinstance(coverage, dict) else {}
    flows = model.get("cash_flows") if isinstance(model.get("cash_flows"), list) else []
    routes = model.get("routes") if isinstance(model.get("routes"), dict) else {}
    global_missing = []
    for field in ("currency", "base_year", "horizon_years", "money_basis", "discount_rate_basis"):
        if model.get(field) is None:
            global_missing.append("cashflow_model." + field)
    for field in ("currency", "treatment_unit", "price_basis", "launch_event_id"):
        if integration.get(field) is None:
            global_missing.append("integration." + field)
    if not isinstance(model.get("tax_treatment"), dict):
        global_missing.append("cashflow_model.tax_treatment")
    else:
        for owner in ("izvarino", "manufacturing_partner"):
            if model["tax_treatment"].get(owner) is None:
                global_missing.append("cashflow_model.tax_treatment." + owner)
    if not isinstance(model.get("discount_rate"), dict):
        global_missing.append("cashflow_model.discount_rate")
    if not isinstance(model.get("routes"), dict):
        global_missing.append("cashflow_model.routes")
    else:
        for owner in ("izvarino", "manufacturing_partner"):
            if owner not in routes:
                global_missing.append("cashflow_model.routes." + owner)
    if not flows:
        global_missing.append("cashflow_model.cash_flows")
    for event in model.get("events") or []:
        if isinstance(event, dict):
            probability = event.get("conditional_probability")
            if not isinstance(probability, dict) or probability.get("status") == "missing" or probability.get("value") is None:
                global_missing.append("cashflow_model.events." + str(event.get("id")) + ".conditional_probability")
    metrics = {
        "expected_npv": None, "expected_inflows_pv": None, "expected_outflows_pv": None,
        "irr": None, "irr_note": None, "simple_payback_year": None,
        "discounted_payback_year": None, "peak_funding_expected": None,
        "probability_positive_npv": None, "npv_p10": None, "npv_p50": None,
        "npv_p90": None, "peak_funding_p90": None, "scenario_count": None,
    }
    perspectives = {}
    all_missing = list(global_missing)
    for owner in ("izvarino", "manufacturing_partner"):
        owned = [row for row in flows if isinstance(row, dict) and row.get("owner") == owner]
        partner_not_modelled = (
            owner == "manufacturing_partner" and isinstance(model.get("routes"), dict)
            and owner in routes and routes.get(owner) is None and not owned
        )
        missing = list(global_missing)
        if owner == "izvarino" and routes.get(owner) is None:
            missing.append("cashflow_model.routes.izvarino")
        rates = model.get("discount_rate") if isinstance(model.get("discount_rate"), dict) else {}
        rate = rates.get(owner)
        if not isinstance(rate, dict) or rate.get("status") == "missing" or rate.get("value") is None:
            missing.append("cashflow_model.discount_rate." + owner)
        if not partner_not_modelled and not owned:
            missing.append("cashflow_model.cash_flows." + owner)
        for row in owned:
            amount = row.get("amount")
            if not isinstance(amount, dict) or amount.get("status") == "missing" or amount.get("value") is None:
                missing.append("cashflow_model.cash_flows." + str(row.get("id")) + ".amount")
        record = coverage.get(owner)
        if not isinstance(record, dict) or not all(record.get(key) for key in ("status", "reviewer", "rationale", "reviewed_at")):
            missing.append("cashflow_coverage." + owner)
        missing = sorted(set(missing))
        if not partner_not_modelled:
            all_missing.extend(missing)
        perspectives[owner] = {
            "status": "not_modelled" if partner_not_modelled else "incomplete",
            "route": routes.get(owner),
            "missing_inputs": missing,
            "metrics": {} if partner_not_modelled else deepcopy(metrics),
            "expected_cash_flow_by_year": [],
        }
    return {
        "status": "incomplete",
        "perspectives": perspectives,
        "missing_inputs": sorted(set(all_missing)),
    }


def _finance_inputs_ready(forecast, integration, model, coverage):
    metadata = forecast.get("metadata") or {}
    if metadata.get("base_year") is None or metadata.get("horizon_years") is None or not forecast.get("annual_schedule"):
        return False
    if not isinstance(integration, dict) or not all(integration.get(key) for key in (
        "currency", "treatment_unit", "price_basis", "launch_event_id"
    )):
        return False
    if integration.get("price_basis") == "per_sku_pack" and not isinstance(model, dict):
        return False
    if not isinstance(model, dict) or not all(model.get(key) is not None for key in (
        "currency", "base_year", "horizon_years", "money_basis", "discount_rate_basis"
    )):
        return False
    tax = model.get("tax_treatment")
    rates = model.get("discount_rate")
    routes = model.get("routes")
    if not isinstance(tax, dict) or any(tax.get(owner) not in {"pre_tax", "tax_cash_flows_included"}
                                       for owner in ("izvarino", "manufacturing_partner")):
        return False
    if not isinstance(rates, dict) or any(not isinstance(rates.get(owner), dict)
                                          for owner in ("izvarino", "manufacturing_partner")):
        return False
    if (not isinstance(routes, dict) or routes.get("izvarino") not in
            {"own_development", "license_in", "rights_acquisition"} or
            "manufacturing_partner" not in routes or
            routes.get("manufacturing_partner") not in {None, "contract_manufacturing"}):
        return False
    if not isinstance(model.get("events"), list):
        return False
    if not isinstance(model.get("cash_flows"), list) or not model["cash_flows"]:
        return False
    if not isinstance(coverage, dict) or any(
        not isinstance(coverage.get(owner), dict) or
        not all(coverage[owner].get(key) for key in ("status", "reviewer", "rationale", "reviewed_at"))
        for owner in ("izvarino", "manufacturing_partner")
    ):
        return False
    return True


def _partial_dossier(payload, candidate, reviewed, forecast, integration, model, coverage):
    cashflow = _partial_cashflow(model, integration, coverage, forecast)
    missing = ["patient_forecast." + key for key in forecast.get("missing_inputs") or []]
    missing.extend(cashflow.get("missing_inputs") or [])
    return {
        "schema_version": 1,
        "status": "incomplete",
        **({"demo_profile": True, "demo_disclaimer": payload.get("demo_disclaimer")}
           if payload.get("demo_profile") is True else {}),
        "candidate": candidate,
        "reviewed_forecast_inputs": reviewed,
        "patient_forecast": forecast,
        "integration": deepcopy(integration) if isinstance(integration, dict) else {},
        "cashflow_coverage": deepcopy(coverage) if isinstance(coverage, dict) else {},
        "cashflow_model": deepcopy(model) if isinstance(model, dict) else {},
        "cashflow": cashflow,
        "missing_inputs": sorted(set(missing)),
        "warnings": [
            "The identity and commercial approval gates passed, but the financial model is incomplete.",
            "Missing inputs remain null. No NPV, IRR or payback value is inferred from an empty field.",
            "Supply the forecast period, integration basis, both owner ledgers, discount rates and coverage attestations; then recalculate both SHA-256 approvals.",
        ],
    }


def build_dossier(payload, *, allow_demo=False):
    """Run the deterministic, evidence-gated pipeline for one approved candidate."""
    if isinstance(payload, dict) and payload.get("demo_profile") is True and not allow_demo:
        raise ValueError("demo_profile approvals are valid only in the demo profile")
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("Dossier input must be an object with schema_version=1")
    candidate = _validate_candidate(payload.get("candidate"), payload, allow_demo=allow_demo)

    patient_config = payload.get("patient_forecast")
    if not isinstance(patient_config, dict) or not isinstance(patient_config.get("inputs"), dict):
        raise ValueError("patient_forecast.inputs must be an evidence-object map")
    supplied = deepcopy(patient_config["inputs"])
    for field, evidence in supplied.items():
        if field in {"access_fraction_by_year", "share_fraction_by_year"}:
            if not isinstance(evidence, list):
                raise ValueError(f"patient_forecast.inputs.{field}: expected annual evidence objects")
            entries = evidence
        else:
            entries = [evidence]
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"patient_forecast.inputs.{field}: expected an evidence object")
            if entry.get("status") == "missing" and entry.get("value") is not None:
                raise ValueError(f"patient_forecast.inputs.{field}: missing values require null")

    reviewed = _reviewed_evidence(candidate["reviewed_inputs"]["inputs"])
    duplicates = sorted(set(reviewed) & set(supplied))
    if duplicates:
        raise ValueError(
            "Do not duplicate reviewed candidate inputs in patient_forecast.inputs: "
            + ", ".join(duplicates)
        )
    forecast_inputs = {**reviewed, **supplied}
    forecast = calculate_forecast(candidate["reviewed_inputs"]["kind"], forecast_inputs)
    integration = payload.get("integration")
    cashflow_model = payload.get("cashflow_model")
    coverage = payload.get("cashflow_coverage")
    if (not _finance_inputs_ready(forecast, integration, cashflow_model, coverage) or
            (isinstance(integration, dict) and integration.get("price_basis") == "per_sku_pack"
             and not isinstance(payload.get("sku_finance"), dict))):
        return _partial_dossier(payload, candidate, reviewed, forecast, integration, cashflow_model, coverage)
    sku = None
    if integration.get("price_basis") == "per_sku_pack":
        from .sku_finance import annual_rows, attach
        sku_config = payload.get("sku_finance")
        exposure_basis = sku_config.get("exposure_basis") if isinstance(sku_config, dict) else None
        required_unit = {"full_treatment_courses": "full_treatment_course", "active_patient_months": "active_patient_month"}.get(exposure_basis)
        if integration.get("currency") != "RUB" or required_unit is None or integration.get("treatment_unit") != required_unit:
            raise ValueError("SKU mode requires explicit RUB and matching course or active-month treatment unit")
        if any((forecast_inputs.get(k) or {}).get("value") is not None for k in (
                "units_per_month", "net_price_per_unit", "variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost")):
            raise ValueError("SKU mode forbids duplicate scalar economics; royalty and fixed cash flows must be explicit ledger rows")
        reviewed_at = date.fromisoformat(candidate["review"]["reviewed_at"])
        if reviewed_at > date.today():
            raise ValueError("SKU financial approval cannot be future dated")
        scope = payload.get("commercial_scope")
        if scope is not None and (not isinstance(scope, dict) or scope.get("territory") != "RU"
                or not isinstance(sku_config, dict) or scope.get("population_id") != sku_config.get("population_id")):
            raise ValueError("SKU population must match explicit commercial scope")
        sku = annual_rows(sku_config, forecast, candidate, as_of=reviewed_at)
        integrated_model = attach(cashflow_model, sku, integration.get("launch_event_id"))
        # The existing approval digest covers all SKU assumptions and evidence.
        # Coverage must attest the actual ledger, including generated missing lines.
        _validate_cashflow_coverage(coverage, integrated_model)
    else:
        if "sku_finance" in payload:
            raise ValueError("SKU finance requires per_sku_pack integration")
        _validate_cashflow_coverage(coverage, cashflow_model)
        integrated_model = attach_patient_forecast_sales(
            cashflow_model,
            forecast,
            currency=integration.get("currency"),
            treatment_unit=integration.get("treatment_unit"),
            price_basis=integration.get("price_basis"),
            launch_event_id=integration.get("launch_event_id"),
        )
    cashflow = calculate_cashflow(integrated_model)
    perspectives = cashflow["perspectives"]
    statuses = [
        sku["status"] if sku is not None else forecast["status"],
        perspectives["izvarino"]["status"],
        perspectives["manufacturing_partner"]["status"],
    ]
    overall = (
        "incomplete" if "incomplete" in statuses else
        "complete" if all(status == "complete" for status in statuses) else
        "partial"
    )
    return {
        "schema_version": 1,
        "status": overall,
        **({"demo_profile": True, "demo_disclaimer": payload.get("demo_disclaimer")}
           if payload.get("demo_profile") is True else {}),
        "candidate": candidate,
        "reviewed_forecast_inputs": reviewed,
        "patient_forecast": forecast,
        **({"sku_finance": sku} if sku is not None else {}),
        "integration": deepcopy(integration),
        "cashflow_coverage": deepcopy(coverage),
        "cashflow_model": integrated_model,
        "cashflow": cashflow,
        "warnings": [
            ("SKU mode maps full-course or reviewed active-month volume to separate net sales, owned variable costs and, when enabled, paired manufacturing fees; scalar forecast economics remain unused."
             if sku is not None else "Only product sales are mapped from the patient forecast, to Izvarino and conditional on launch success."),
            "Patient forecast manufacturing cost, royalty, fixed cost and operating contribution outputs are not mapped to either owner's cash flow.",
            "Manufacturing partner economics require explicit owner-labelled cash-flow rows and contract terms.",
            "Missing evidence remains null and blocks valuation metrics; scenario inputs are assumptions, not verified facts.",
        ],
    }


def _h(value):
    if value is None:
        return "Нет данных"
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return escape(str(value), quote=True)


def _fmt(value):
    if value is None:
        return "Нет данных"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, float):
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return _h(value)


def _link(url, label):
    parsed = urlparse(url if isinstance(url, str) else "")
    if parsed.scheme == "https" and parsed.netloc:
        return f'<a href="{_h(url)}" rel="noopener noreferrer">{_h(label)}</a>'
    return _h(label)


def _table(headers, rows):
    if not rows:
        return "<p>Нет данных.</p>"
    head = "".join(f"<th>{_h(item)}</th>" for item in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<div class='table-wrap'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def _evidence_rows(evidence):
    rows = []
    for field, raw in evidence.items():
        values = raw if isinstance(raw, list) else [raw]
        for index, item in enumerate(values):
            if not isinstance(item, dict):
                continue
            name = f"{field}[{index}]" if isinstance(raw, list) else field
            source = item.get("source_detail") or item.get("source")
            if isinstance(source, dict):
                source_label = source.get("publication") or source.get("candidate_id")
                quote = source.get("quote")
            else:
                source_label, quote = source, None
            review = item.get("review") or {}
            rows.append([
                _h(name), _fmt(item.get("value")), _h(item.get("status")),
                _h(source_label), _h(item.get("method") or item.get("assumption")),
                _h(review.get("reviewer")), _h(review.get("reviewed_at")),
                _h(quote),
            ])
    return rows


def _perspective_html(title, perspective, currency):
    metrics = perspective.get("metrics") or {}
    status = perspective.get("status")
    out = [
        f"<section><h3>{_h(title)}</h3>",
        f"<p>Status: <strong>{_h(status)}</strong> · route: {_h(perspective.get('route'))}</p>",
    ]
    missing = perspective.get("missing_inputs") or []
    if missing:
        out.append("<p class='warn'>Недостающие входы: " + _h(", ".join(missing)) + "</p>")
    metric_labels = [
        ("expected_npv", "Ожидаемый NPV"), ("expected_inflows_pv", "PV поступлений"),
        ("expected_outflows_pv", "PV выплат"), ("irr", "IRR"),
        ("simple_payback_year", "Простой срок окупаемости"),
        ("discounted_payback_year", "Дисконтированный срок окупаемости"),
        ("peak_funding_expected", "Ожидаемая пиковая потребность в финансировании"),
        ("probability_positive_npv", "P(NPV > 0)"),
        ("npv_p10", "NPV P10"), ("npv_p50", "NPV P50"), ("npv_p90", "NPV P90"),
        ("peak_funding_p90", "Пиковое финансирование P90"),
        ("scenario_count", "Число сценариев"),
    ]
    metric_rows = []
    for key, label in metric_labels:
        value = metrics.get(key)
        if key in {"irr", "probability_positive_npv"} and isinstance(value, (int, float)):
            display = f"{value:.2%}"
        elif key in {
            "expected_npv", "expected_inflows_pv", "expected_outflows_pv",
            "peak_funding_expected", "npv_p10", "npv_p50", "npv_p90", "peak_funding_p90",
        } and value is not None:
            display = f"{_fmt(value)} {_h(currency)}"
        else:
            display = _fmt(value)
        metric_rows.append([_h(label), display])
    out.append(_table(["Показатель", "Значение"], metric_rows))
    if metrics.get("irr_note"):
        out.append(f"<p><small>{_h(metrics['irr_note'])}</small></p>")
    schedule_rows = []
    for row in perspective.get("expected_cash_flow_by_year", []):
        schedule_rows.append([
            _fmt(row.get("calendar_year")),
            _fmt(row.get("expected_inflows")),
            _fmt(row.get("expected_outflows")),
            _fmt(row.get("expected_net_cash_flow")),
            _fmt(row.get("cumulative_expected_net_cash_flow")),
            _fmt(row.get("discounted_expected_net_cash_flow")),
            _fmt(row.get("known_components_only")),
        ])
    out.append("<h4>Годовой денежный поток</h4>")
    out.append(_table(
        ["Год", "Поступления", "Выплаты", "Чистый поток", "Накопленный поток", "Дисконтированный поток", "Только известные компоненты"],
        schedule_rows,
    ))
    if status == "not_modelled":
        out.append("<p class='warn'>Экономика этой перспективы не задана; результат не означает нулевые затраты или нулевую прибыль.</p>")
    out.append("</section>")
    return "".join(out)


def render_dossier(result):
    """Render one self-contained, offline HTML dossier from a pipeline result."""
    if not isinstance(result, dict) or not isinstance(result.get("candidate"), dict):
        raise ValueError("A completed dossier result is required")
    candidate = result["candidate"]
    discovery = candidate.get("discovery") or {}
    cohort = discovery.get("cohort") or {}
    forecast = result.get("patient_forecast") or {}
    cashflow = result.get("cashflow") or {}
    currency = (cashflow.get("metadata") or {}).get("currency")
    out = [
        "<!doctype html><html lang='ru'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>PharmaRadar — Commercial Dossier</title>",
        "<style>",
        "body{font:15px/1.5 system-ui,sans-serif;max-width:1240px;margin:28px auto;padding:0 18px;color:#183148}",
        "section{margin:24px 0;padding:18px;border:1px solid #cad4df;border-radius:10px}",
        ".table-wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px;margin:12px 0}",
        "td,th{border-bottom:1px solid #d8e0e8;padding:8px;text-align:left;vertical-align:top;overflow-wrap:anywhere}",
        "th{background:#f1f5f8}small,.muted{color:#5d6b79}.warn{background:#fff4d8;padding:10px;border-radius:6px}",
        ".status{display:inline-block;padding:3px 9px;border-radius:14px;background:#edf1f5}",
        "a{color:#176193}h1,h2,h3{line-height:1.2}details{margin:10px 0}",
        "</style></head><body>",
        "<h1>PharmaRadar · коммерческое досье</h1>",
        f"<p><span class='status'>Общий статус: {_h(result.get('status'))}</span></p>",
        "<p class='warn'>Сценарные значения являются допущениями, а не подтверждёнными фактами. Отсутствующие входы не заменяются нулями. NPV и риск-метрики не рассчитываются при незакрытых обязательных пробелах.</p>",
        "<section><h2>Кандидат и решение о моделировании</h2>",
        f"<h3>{_h(candidate.get('label'))} · {_h(candidate.get('nct'))}</h3>",
        *([
            f"<p>Прямой поиск по молекуле: {_h(candidate.get('label'))}; рейтинг CatBoost не использован.</p>",
            f"<p>SHA-256 предварительного досье: {_h((candidate.get('selection_provenance') or {}).get('draft_sha256'))}</p>",
        ] if candidate.get("selection_provenance") else [
            f"<p>CatBoost Top-10: место {_h((candidate.get('ranking_provenance') or {}).get('rank'))}; molecule_id: {_h(candidate.get('molecule_id'))}; score: {_h((candidate.get('ranking_provenance') or {}).get('catboost_score'))} (не вероятность)</p>",
            f"<p>Срез рейтинга: {_h((candidate.get('ranking_provenance') or {}).get('ranking_date'))}; SHA-256: {_h((candidate.get('ranking_provenance') or {}).get('ranking_sha256'))}</p>",
        ]),
        f"<p>Проверка идентичности: {_h((candidate.get('identity_review') or {}).get('status'))}; reviewer: {_h((candidate.get('identity_review') or {}).get('reviewer'))}; дата: {_h((candidate.get('identity_review') or {}).get('reviewed_at'))}</p>",
        f"<p>Обоснование идентичности: {_h((candidate.get('identity_review') or {}).get('rationale'))}; evidence locator: {_h((candidate.get('identity_review') or {}).get('evidence_locator'))}</p>",
        f"<p>Подтверждения reviewer: молекула — {_h((candidate.get('identity_review') or {}).get('molecule_identity_confirmed'))}; вмешательство — {_h((candidate.get('identity_review') or {}).get('intervention_identity_confirmed'))}; показание — {_h((candidate.get('identity_review') or {}).get('indication_match_confirmed'))}</p>",
        f"<p>Подтверждённое вмешательство: {_h(', '.join((candidate.get('registry_match') or {}).get('matched_interventions') or []))}; поисковые термины: {_h(', '.join((candidate.get('registry_match') or {}).get('matched_search_terms') or []))}</p>",
        f"<p>Снимок точного поиска ClinicalTrials.gov: {_h(((candidate.get('registry_match') or {}).get('source') or {}).get('retrieved_at'))}; SHA-256: {_h(((candidate.get('registry_match') or {}).get('source') or {}).get('sha256'))}</p>",
        f"<p>Показание: {_h(candidate.get('indication'))}</p>",
        f"<p>Решение: {_h((candidate.get('review') or {}).get('status'))}; reviewer: {_h((candidate.get('review') or {}).get('reviewer'))}; дата: {_h((candidate.get('review') or {}).get('reviewed_at'))}</p>",
        f"<p>Обоснование допуска: {_h((candidate.get('review') or {}).get('rationale'))}</p>",
        f"<p>Протокол: {_h(cohort.get('title'))}; фаза: {_h(cohort.get('phase') or ', '.join(cohort.get('phases') or []))}; статус: {_h(cohort.get('status') or (candidate.get('registry_match') or {}).get('overall_status'))}</p>",
        f"<p>Условия: {_h(', '.join(cohort.get('conditions') or []))}</p>",
        f"<p>Критерии когорты: {_h(cohort.get('eligibility'))}</p>",
    ]
    snapshot = cohort.get("source") or {}
    out.append(
        f"<p><small>Снимок ClinicalTrials.gov: {_h(snapshot.get('retrieved_at'))}; SHA-256: {_h(snapshot.get('sha256'))}</small></p>"
    )
    out.append("</section>")

    registry = candidate.get("registry_match") or {}
    partial_matches = registry.get("partial_candidates") or []
    if partial_matches:
        partial_rows = []
        for item in partial_matches:
            intervention_values = item.get("matched_interventions") or item.get("interventions") or []
            intervention_names = []
            for value in intervention_values:
                if isinstance(value, dict):
                    name = value.get("name")
                    kind = value.get("type")
                    if name:
                        intervention_names.append(f"{name} ({kind})" if kind else str(name))
                elif value:
                    intervention_names.append(str(value))
            partial_rows.append([
                _h(item.get("nct")),
                _link(item.get("url"), item.get("title") or item.get("nct") or "Registry record"),
                _h(item.get("lead_sponsor")),
                _h(", ".join(intervention_names)),
                _h(item.get("overall_status")),
                _h(item.get("last_update")),
            ])
        out += [
            "<section><h2>Неоднозначные совпадения реестра</h2>",
            "<p class='warn'>Эти записи не прошли точное сопоставление вмешательства. Они не подтверждают идентичность молекулы, не включены в выбранную клиническую когорту и требуют отдельной ручной проверки.</p>",
            _table(["NCT", "Исследование", "Спонсор", "Вмешательство", "Статус", "Последнее обновление"], partial_rows),
            "</section>",
        ]

    candidates = discovery.get("evidence_candidates") or []
    evidence_rows = []
    for item in candidates:
        evidence_rows.append([
            _h(item.get("parameter")), _h(item.get("raw_value")),
            _link(item.get("url"), item.get("article_title") or item.get("id") or "Источник"),
            _h(item.get("quote")), _h(item.get("publication_year")),
            _h(item.get("status")),
        ])
    out += [
        "<section><h2>Источники и проверенные входы</h2>",
        "<h3>Численные фрагменты-кандидаты</h3>",
        _table(["Параметр", "Значение из источника", "Публикация", "Цитата", "Год", "Статус"], evidence_rows),
        "<h3>Входы, допущенные после review</h3>",
        _table(
            ["Поле", "Значение", "Статус", "Источник", "Метод / допущение", "Проверяющий", "Дата", "Цитата"],
            _evidence_rows(result.get("reviewed_forecast_inputs") or {}),
        ),
        "</section>",
    ]

    forecast_rows = []
    for row in forecast.get("annual_schedule", []):
        forecast_rows.append([
            _fmt(row.get("calendar_year")), _fmt(row.get("eligible_population")),
            _fmt(row.get("treatment_starts")), _fmt(row.get("patient_months")),
            _fmt(row.get("treatment_courses")), _fmt(row.get("treatment_units")),
            _fmt(row.get("gross_net_price_revenue")),
            _fmt(row.get("variable_manufacturing_cost")), _fmt(row.get("royalty")),
            _fmt(row.get("fixed_annual_cost")), _fmt(row.get("operating_contribution")),
        ])
    out += [
        "<section><h2>Patient Forecast</h2>",
        f"<p>Тип спроса: {_h(forecast.get('kind'))}; статус: {_h(forecast.get('status'))}; единица популяции: {_h((forecast.get('metadata') or {}).get('eligible_population_unit'))}</p>",
        f"<p>Пробелы входных данных: {_h(', '.join(forecast.get('missing_inputs') or []))}</p>",
        _table(
            ["Год", "Eligible population", "Starts", "Patient-months", "Courses", "Treatment units", "Выручка", "Variable cost (не распределён)", "Royalty (не распределён)", "Fixed cost (не распределён)", "Operating contribution (не NPV)"],
            forecast_rows,
        ),
        "<details><summary>Допущения модели спроса</summary><ul>",
    ]
    for assumption in forecast.get("assumptions", []):
        out.append(f"<li>{_h(assumption)}</li>")
    out += ["</ul></details>", "<h3>Provenance всех входов прогноза</h3>",
            _table(
                ["Поле", "Значение", "Статус", "Источник", "Метод / допущение", "Проверяющий", "Дата", "Цитата"],
                _evidence_rows(forecast.get("input_evidence") or {}),
            ),
            "</section>"]

    event_rows = []
    for event_id, item in (cashflow.get("event_probabilities") or {}).items():
        event_rows.append([
            _h(event_id), _fmt(item.get("year")), _h(item.get("parent_event_id")),
            _fmt(item.get("conditional_probability")), _fmt(item.get("success_probability")),
            _h(item.get("status")),
        ])
    coverage_rows = []
    for perspective, item in (result.get("cashflow_coverage") or {}).items():
        coverage_rows.append([
            _h(perspective), _h(item.get("status")), _h(item.get("reviewer")),
            _h(item.get("reviewed_at")), _h(item.get("rationale")),
        ])
    out += [
        "<section><h2>Финансовая модель</h2>",
        "<h3>Подтверждение полноты денежных потоков</h3>",
        _table(["Перспектива", "Статус покрытия", "Проверяющий", "Дата", "Обоснование"], coverage_rows),
        f"<p>Валюта: {_h(currency)}; valuation year: {_fmt((cashflow.get('metadata') or {}).get('base_year'))}; horizon: {_fmt((cashflow.get('metadata') or {}).get('horizon_years'))}; money basis: {_h((cashflow.get('metadata') or {}).get('money_basis'))}</p>",
        "<h3>Клинические, регуляторные и launch events</h3>",
        _table(["Событие", "Год модели", "Родительское событие", "Условная вероятность", "Вероятность успеха по дереву", "Статус"], event_rows),
        _perspective_html("Изварино Фарма", (cashflow.get("perspectives") or {}).get("izvarino", {}), currency),
        _perspective_html("Контрактный производитель", (cashflow.get("perspectives") or {}).get("manufacturing_partner", {}), currency),
    ]

    ledger_rows = []
    for flow in cashflow.get("cash_flow_ledger", []):
        amount = flow.get("amount_evidence") or {}
        condition = flow.get("conditional_on") or {}
        ledger_rows.append([
            _h(flow.get("id")), _h(flow.get("owner")), _h(flow.get("category")),
            _fmt(flow.get("year")), _h(flow.get("direction")), _fmt(amount.get("value")),
            _h(amount.get("status")), _h(condition.get("event_id")),
            _h(condition.get("outcome")), _h(flow.get("transaction_id")),
        ])
    out += [
        "<h3>Реестр денежных потоков</h3>",
        _table(["ID", "Владелец", "Категория", "Год", "Направление", "Сумма", "Статус", "Event", "Outcome", "Transaction ID"], ledger_rows),
        "<h3>Внутренние платежи</h3>",
        _table(
            ["Transaction ID", "Год", "Сумма", "Валюта", "Примечание"],
            [[_h(item.get("transaction_id")), _fmt(item.get("year")), _fmt(item.get("amount")),
              _h(item.get("currency")), _h(item.get("note"))]
             for item in cashflow.get("internal_transfers", [])],
        ),
        "<h3>Методология финансового движка</h3><ul>",
    ]
    for item in cashflow.get("methodology", []):
        out.append(f"<li>{_h(item)}</li>")
    out.append("</ul></section>")

    out.append("<section><h2>Ограничения и следующие доказательства</h2><ul>")
    for warning in result.get("warnings", []):
        out.append(f"<li>{_h(warning)}</li>")
    out.append("</ul></section>")
    out.append("</body></html>")
    return "\n".join(out)


SCENARIO_NAMES = ("pessimistic", "base", "optimistic")
SCENARIO_SCHEMA = "pharmaradar.commercial.scenarios.v1"


def build_scenarios(payload, *, allow_demo=False):
    """Run three separately approved cases through the existing full gate pipeline.

    This is a sensitivity envelope for the same route and valuation basis;
    no scenario weighting, auto-approval, or route selection is performed.
    """
    if isinstance(payload, dict) and payload.get("demo_profile") is True and not allow_demo:
        raise ValueError("demo_profile approvals are valid only in the demo profile")
    if not isinstance(payload, dict) or payload.get("schema") != SCENARIO_SCHEMA:
        raise ValueError("Expected scenario envelope")
    cases = payload.get("cases")
    if not isinstance(cases, dict) or set(cases) != set(SCENARIO_NAMES):
        raise ValueError("Supply exactly pessimistic, base and optimistic cases")
    signature = None
    for name in SCENARIO_NAMES:
        case = cases[name]
        if not isinstance(case, dict):
            raise ValueError("Expected full dossier case")
        candidate = case.get("candidate") or {}
        identity = candidate.get("identity_review") or {}
        review = candidate.get("review") or {}
        evidence_sha = identity_approval_digest(case)
        if (identity.get("status") != "approved" or
                identity.get("approved_evidence_sha256") != evidence_sha or
                review.get("status") != "approved" or
                review.get("approved_input_sha256") != candidate_approval_digest(case)):
            raise ValueError(f"{name}: both current approvals required for this scenario")
        model = case.get("cashflow_model") or {}
        integration = case.get("integration") or {}
        current = (evidence_sha, (candidate.get("review_decisions") or {}).get("kind"),
                   tuple((key, model.get(key)) for key in (
                       "currency", "base_year", "horizon_years", "money_basis",
                       "discount_rate_basis", "tax_treatment", "routes")),
                   tuple((key, integration.get(key)) for key in (
                       "currency", "treatment_unit", "price_basis", "launch_event_id")))
        if integration.get("price_basis") == "per_sku_pack":
            sku_config = case.get("sku_finance")
            if not isinstance(sku_config, dict):
                raise ValueError("SKU scenario requires a reviewed allocation and terms")
            current += (tuple((key, sku_config.get(key)) for key in (
                "population_id", "allocation_record", "approved_phase_allocations", "dispensing_plan", "cost_basis", "exposure_basis")),)
        if signature is not None and current != signature:
            raise ValueError("Scenarios must use the same evidence, route, valuation basis and SKU allocation")
        signature = current
    # build_dossier repeats and enforces all original validations, not merely
    # the digest/status preflight above. Failure returns no scenario envelope.
    results = {}
    for name in SCENARIO_NAMES:
        try:
            results[name] = build_dossier(cases[name], allow_demo=allow_demo)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"{name}: {exc}") from None
    metadata = [(r["patient_forecast"]["kind"],
                 r["patient_forecast"]["metadata"]) for r in results.values()]
    if any(m != metadata[0] for m in metadata[1:]):
        raise ValueError("Scenarios must use the same demand model and treatment-year horizon")
    return {"schema": SCENARIO_SCHEMA, "status": "reviewed_scenarios",
            "cases": results, "weights": None,
            "decision_limit": "Sensitivity cases, not probabilities or automatic route approval."}


ROUTE_COMPARISON_SCHEMA = "pharmaradar.commercial.route_comparison.v1"
COMPARISON_ROUTES = ("development", "licensing", "localization", "rights_acquisition")
ROUTE_REQUIREMENTS = {
    "development": ("clinical_benefit", "freedom_to_operate", "development_budget", "development_capability"),
    "licensing": ("clinical_benefit", "territorial_rights", "license_terms", "freedom_to_operate"),
    "localization": ("clinical_benefit", "manufacturing_rights", "site_qualification", "transfer_requirements",
                     "contract_terms", "territorial_rights", "freedom_to_operate"),
    "rights_acquisition": ("clinical_benefit", "territorial_rights", "acquisition_terms", "freedom_to_operate"),
}
_ROUTE_ENGINE = {"development": "own_development", "licensing": "license_in",
                 "rights_acquisition": "rights_acquisition"}
_COMPARISON_METRICS = ("expected_npv", "expected_inflows_pv", "expected_outflows_pv", "irr",
                       "discounted_payback_year", "peak_funding_expected", "peak_funding_p90",
                       "probability_positive_npv")


def _route_feasibility(case, route):
    """Evidence is inside each commercially approved packet, not unsigned metadata."""
    raw = case.get("route_evidence") or {}
    if not isinstance(raw, dict):
        raise ValueError("route_evidence must be an object")
    missing, negative, accepted = [], [], {}
    for field in ROUTE_REQUIREMENTS[route]:
        evidence = raw.get(field)
        if not isinstance(evidence, dict):
            missing.append(field)
            continue
        source = evidence.get("source")
        try:
            observed = date.fromisoformat(evidence.get("date"))
            dated = observed <= date.today()
        except (TypeError, ValueError):
            dated = False
        if (not dated or not isinstance(source, dict) or
                not isinstance(source.get("locator"), str) or not source["locator"].strip() or
                not isinstance(source.get("reference"), str) or not source["reference"].strip() or
                not isinstance(evidence.get("method"), str) or not evidence["method"].strip() or
                evidence.get("status") not in ("confirmed_positive", "confirmed_negative")):
            missing.append(field)
            continue
        accepted[field] = deepcopy(evidence)
        if evidence["status"] == "confirmed_negative":
            negative.append(field)
    return dict(status="blocked" if negative else "needs_evidence" if missing else "reviewed_positive",
                missing_evidence=missing, blocking_evidence=negative, accepted=accepted)


def _comparison_basis(case):
    model = case["cashflow_model"]
    integration = case["integration"]
    decisions = case["candidate"]["review_decisions"]
    scope = case.get("commercial_scope")
    if not isinstance(scope, dict) or scope.get("territory") != "RU":
        raise ValueError("A Russian commercial scope is required for route comparison")
    population = {k: _text(scope.get(k), "commercial_scope." + k) for k in (
        "population_id", "population_definition")}
    return dict(identity_sha256=identity_approval_digest(case), demand_kind=decisions["kind"],
                territory="RU", **population,
                currency=model["currency"], base_year=model["base_year"], horizon_years=model["horizon_years"],
                money_basis=model["money_basis"], discount_rate_basis=model["discount_rate_basis"],
                tax_treatment=model["tax_treatment"], treatment_unit=integration["treatment_unit"],
                price_basis=integration["price_basis"])


def _comparison_rate(case, owner):
    record = case["cashflow_model"]["discount_rate"].get(owner) or {}
    value = record.get("value")
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        return None
    return value


def _route_metrics(result, owner):
    p = result["cashflow"]["perspectives"][owner]
    return dict(status=p["status"], route=p.get("route"), missing_inputs=p.get("missing_inputs", []),
                **{k: p.get("metrics", {}).get(k) if p["status"] == "complete" else None
                   for k in _COMPARISON_METRICS})



def _evidence_number(record):
    if not isinstance(record, dict):
        return None
    value = record.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _scenario_value(record):
    if isinstance(record, dict):
        return record.get("value")
    if isinstance(record, list):
        return [_scenario_value(item) for item in record]
    return record


def _scenario_sensitivity_fields(option):
    cases = option.get("cases") if isinstance(option, dict) else None
    if not isinstance(cases, dict):
        return []
    snapshots = {}
    for scenario_name in SCENARIO_NAMES:
        case = cases.get(scenario_name)
        if not isinstance(case, dict):
            continue
        snapshot = {}
        forecast_inputs = (case.get("patient_forecast") or {}).get("inputs") or {}
        if isinstance(forecast_inputs, dict):
            for field, value in forecast_inputs.items():
                snapshot["patient_forecast.inputs." + str(field)] = _scenario_value(value)
        model = case.get("cashflow_model") or {}
        if isinstance(model, dict):
            for owner, value in (model.get("discount_rate") or {}).items():
                snapshot["cashflow_model.discount_rate." + str(owner)] = _scenario_value(value)
            for event in model.get("events") or []:
                if isinstance(event, dict):
                    snapshot["cashflow_model.events." + str(event.get("id")) + ".conditional_probability"] = _scenario_value(
                        event.get("conditional_probability")
                    )
            for flow in model.get("cash_flows") or []:
                if isinstance(flow, dict):
                    snapshot["cashflow_model.cash_flows." + str(flow.get("id")) + ".amount"] = _scenario_value(
                        flow.get("amount")
                    )
        for field, evidence in (case.get("route_evidence") or {}).items():
            if isinstance(evidence, dict):
                snapshot["route_evidence." + str(field) + ".status"] = evidence.get("status")
        snapshots[scenario_name] = snapshot
    if len(snapshots) < 2:
        return []
    fields = set().union(*(set(snapshot) for snapshot in snapshots.values()))
    changed = []
    for field in sorted(fields):
        values = [
            json.dumps(snapshot.get(field), ensure_ascii=False, sort_keys=True, allow_nan=False)
            for snapshot in snapshots.values()
        ]
        if len(set(values)) > 1:
            changed.append(field)
    return changed


def _break_even_thresholds(case):
    cashflow = case.get("cashflow") or {}
    perspective = (cashflow.get("perspectives") or {}).get("izvarino") or {}
    metrics = perspective.get("metrics") or {}
    if perspective.get("status") != "complete":
        return dict(
            status="blocked", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=list(perspective.get("missing_inputs") or ["Izvarino cash-flow perspective is incomplete"]),
            next_action="Complete the company-side price, cost, discount-rate and cash-flow inputs, then refresh both approvals.",
        )
    integration = case.get("integration") or {}
    if integration.get("price_basis") == "per_sku_pack":
        return dict(
            status="not_calculated", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["per-SKU presentation allocation is not yet linked to a route-level price/cohort sensitivity"],
            next_action="Provide reviewed per-SKU net prices, dispensing volumes and owner-specific variable costs before deriving route thresholds.",
        )
    model = case.get("cashflow_model") or {}
    flows = model.get("cash_flows") or []
    company_flows = [flow for flow in flows if isinstance(flow, dict) and flow.get("owner") == "izvarino"]
    sales = [flow for flow in company_flows if flow.get("category") == "sales_revenue"]
    if not sales or any(not str(flow.get("id", "")).startswith("patient_forecast_sales_") for flow in sales):
        return dict(
            status="not_calculated", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["A fully linked patient-forecast sales ledger is required to scale price and cohort."],
            next_action="Link the approved patient forecast to the Izvarino sales ledger; do not infer price or cohort scaling from unrelated inflows.",
        )
    other_inflows = [
        flow for flow in company_flows
        if flow.get("direction") == "inflow" and flow.get("category") != "sales_revenue"
    ]
    if other_inflows:
        return dict(
            status="not_calculated", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["Other company inflows are present; sales-only price/cohort scaling would not reconcile."],
            next_action="Separate sales revenue from grants, transfer revenue and other inflows before calculating a break-even threshold.",
        )
    variable_categories = {"product_cogs", "royalty", "manufacturing_service", "commercialization", "working_capital", "tax"}
    variable_flows = [
        flow for flow in company_flows
        if flow.get("direction") == "outflow" and flow.get("category") in variable_categories
    ]
    if variable_flows:
        return dict(
            status="not_calculated", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["Volume- or revenue-sensitive company costs require an explicit scaling relationship: "
                      + ", ".join(sorted({str(flow.get("category")) for flow in variable_flows}))],
            next_action="Model the cost-to-volume or royalty relationship explicitly before deriving a price/cohort break-even point.",
        )
    forecast = case.get("patient_forecast") or {}
    evidence = forecast.get("input_evidence") or {}
    price = _evidence_number(evidence.get("net_price_per_unit"))
    if price is None:
        return dict(
            status="blocked", expected_npv=metrics.get("expected_npv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["patient_forecast.inputs.net_price_per_unit"],
            next_action="Obtain and review the manufacturer net price per treatment unit; gross list price is not a substitute.",
        )
    if price == 0:
        return dict(
            status="not_calculated", current_net_price_per_unit=0,
            expected_npv=metrics.get("expected_npv"),
            expected_inflows_pv=metrics.get("expected_inflows_pv"),
            expected_outflows_pv=metrics.get("expected_outflows_pv"),
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["Net price is explicitly zero; there is no positive sales baseline to scale."],
            next_action="Confirm whether zero is the intended net price. If not, obtain a reviewed positive net price before deriving a price or cohort threshold.",
        )
    inflows_pv, outflows_pv = metrics.get("expected_inflows_pv"), metrics.get("expected_outflows_pv")
    if (isinstance(inflows_pv, bool) or not isinstance(inflows_pv, (int, float)) or
            not math.isfinite(inflows_pv) or inflows_pv <= 0 or
            isinstance(outflows_pv, bool) or not isinstance(outflows_pv, (int, float)) or
            not math.isfinite(outflows_pv) or outflows_pv < 0):
        return dict(
            status="blocked", expected_npv=metrics.get("expected_npv"),
            expected_inflows_pv=inflows_pv, expected_outflows_pv=outflows_pv,
            probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
            npv_basis=metrics.get("npv_basis"),
            blockers=["Positive sales PV and a complete company outflow PV are required."],
            next_action="Resolve the missing cohort, event probabilities or owner cash-flow amounts.",
        )
    ratio = outflows_pv / inflows_pv
    metadata = forecast.get("metadata") or {}
    population_fields = metadata.get("population_input_fields") or []
    population_rows, missing_population = [], []
    if not population_fields:
        missing_population.append("patient_forecast.metadata.population_input_fields")
    population_unit = metadata.get("eligible_population_unit") or "eligible units"
    for field in population_fields:
        value = _evidence_number(evidence.get(field))
        if value is None:
            missing_population.append("patient_forecast.inputs." + str(field))
            continue
        unit = population_unit + ("/year" if str(field).endswith("_annual") else "")
        population_rows.append(dict(
            field=field, current_value=value, break_even_value=value * ratio, unit=unit,
        ))
    cost_gaps = []
    for field in ("variable_cost_per_unit", "royalty_fraction", "fixed_annual_cost"):
        value = _evidence_number(evidence.get(field))
        if value is None:
            cost_gaps.append("patient_forecast.inputs." + field)
        elif value != 0:
            cost_gaps.append("patient_forecast.inputs." + field + " (not posted to the owner cash-flow ledger)")
    blockers = list(cost_gaps) + missing_population
    status = "lower_bound" if cost_gaps else "calculated"
    if missing_population:
        status = "partial" if status == "calculated" else "lower_bound"
    currency = integration.get("currency") or model.get("currency")
    treatment_unit = integration.get("treatment_unit") or "treatment unit"
    next_action = (
        "Add or explicitly confirm COGS, royalties and fixed costs in the owner cash-flow ledger, refresh both SHA-256 approvals, and recalculate."
        if cost_gaps else
        "Validate the threshold against current route terms and the independently reviewed cohort and net price."
    )
    return dict(
        status=status, basis="Izvarino discounted cash-flow ledger; patient-forecast sales scale linearly with price and population inputs.",
        current_net_price_per_unit=price, break_even_net_price_per_unit=price * ratio,
        price_unit=str(currency) + "/" + str(treatment_unit),
        cohort_scale_factor=ratio, break_even_population_inputs=population_rows,
        expected_npv=metrics.get("expected_npv"), expected_inflows_pv=inflows_pv,
        expected_outflows_pv=outflows_pv, probabilistic_model_specified=metrics.get("probabilistic_model_specified", False),
        npv_basis=metrics.get("npv_basis"), blockers=blockers, next_action=next_action,
        limitation=("Known-ledger lower bound: patient-forecast operating costs are not automatically posted to either owner ledger."
                    if cost_gaps else None),
    )


def _decision_comparables(ranking, rows, scenario_name, baseline):
    comparable, excluded = [], []
    baseline_available = isinstance(baseline, dict) and baseline.get("expected_npv") is not None
    for item in ranking.get("comparable") or []:
        route = item["route"]
        scenario = (rows.get(route) or {}).get("scenarios", {}).get(scenario_name) or {}
        partner = (scenario.get("perspectives") or {}).get("manufacturing_partner") or {}
        if route == "localization" and partner.get("status") != "complete":
            excluded.append(dict(route=route, reason="manufacturing_partner_" + str(partner.get("status", "not_modelled"))))
            continue
        if baseline_available:
            delta = item.get("delta_to_no_project")
            if delta is None or delta <= 0:
                excluded.append(dict(route=route, reason="does_not_beat_explicit_no_project_baseline"))
                continue
        comparable.append(item)
    return comparable, excluded


def _route_blockers(rows):
    result = {}
    for route, row in rows.items():
        scenario = (row.get("scenarios") or {}).get("base")
        blockers = []
        if not scenario:
            blockers.append(row.get("reason") or "base scenario not modelled")
        else:
            feasibility = scenario.get("feasibility") or {}
            company = (scenario.get("perspectives") or {}).get("izvarino") or {}
            partner = (scenario.get("perspectives") or {}).get("manufacturing_partner") or {}
            blockers.extend("route_evidence." + str(field) for field in feasibility.get("missing_evidence") or [])
            blockers.extend("route_evidence." + str(field) + ":confirmed_negative" for field in feasibility.get("blocking_evidence") or [])
            blockers.extend("izvarino." + str(field) for field in company.get("missing_inputs") or [])
            if route == "localization" and partner.get("status") != "complete":
                blockers.append("manufacturing_partner cash-flow schedule: " + str(partner.get("status", "not_modelled")))
                blockers.extend("manufacturing_partner." + str(field) for field in partner.get("missing_inputs") or [])
        result[route] = dict(
            status="blocked" if blockers else "available",
            blockers=blockers,
            next_action=("Resolve the listed route-evidence or owner cash-flow blockers before comparing this route."
                         if blockers else "Keep the approved route evidence and owner cash-flow ledger current."),
        )
    return result

def build_route_comparison(payload, *, allow_demo=False):
    """Compare mutually exclusive routes for one substance and indication.

    Missing routes and unmodelled partner economics are unknown, not zero.
    Each supplied route uses three complete, independently approved dossier
    inputs. No commercial recommendation is produced from unreviewed rights
    or incomparable discount assumptions.
    """
    if isinstance(payload, dict) and payload.get("demo_profile") is True and not allow_demo:
        raise ValueError("demo_profile approvals are valid only in the demo profile")
    if not isinstance(payload, dict) or payload.get("schema") != ROUTE_COMPARISON_SCHEMA:
        raise ValueError("Expected route comparison envelope")
    from .auto_route_draft import POLICY, NOTICE, validate_conditional_ledger, conditional_threshold
    conditional = payload.get("conditional_policy") == POLICY
    if payload.get("conditional_policy") and not conditional:
        raise ValueError("Unsupported conditional policy")
    options = payload.get("routes")
    if not isinstance(options, dict) or not options or set(options) - set(COMPARISON_ROUTES):
        raise ValueError("Unknown or missing route identifiers")
    basis, demand_population_basis = None, None
    rows, calculations, rates = {}, {}, {name: {} for name in SCENARIO_NAMES}
    for route in COMPARISON_ROUTES:
        option = options.get(route)
        if option is None:
            rows[route] = dict(status="not_modelled", reason="Route packet not supplied", scenarios={})
            continue
        if not isinstance(option, dict):
            raise ValueError("Expected route option object")
        if option.get("status") == "not_modelled":
            reason = option.get("reason")
            if not isinstance(reason, str) or not reason.strip() or "cases" in option:
                raise ValueError("Unmodelled route requires a reason and no cases")
            rows[route] = dict(status="not_modelled", reason=reason, scenarios={})
            continue
        cases = option.get("cases")
        if not isinstance(cases, dict) or set(cases) != set(SCENARIO_NAMES):
            raise ValueError("Each modelled route requires all three scenarios")
        for name in SCENARIO_NAMES:
            case = cases[name]
            context = ((case.get("candidate") or {}).get("research_context") or {}).get("conditional_model") or {}
            if conditional or context:
                if not conditional or context.get("policy_version") != POLICY:
                    raise ValueError("Conditional case requires matching envelope policy")
                if "conditional_refusal" not in case or case["conditional_refusal"] != payload.get("refusal"):
                    raise ValueError("Conditional no-project baseline changed after approval")
                validate_conditional_ledger(case, route, name)
        # Existing pipeline verifies BOTH digests and all evidence, not merely the envelope.
        try:
            result = build_scenarios(dict(schema=SCENARIO_SCHEMA, cases=cases), allow_demo=allow_demo)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Маршрут {route}: {exc}") from None
        summary = {}
        for name in SCENARIO_NAMES:
            case, calculated = cases[name], result["cases"][name]
            current = _comparison_basis(case)
            if basis is None:
                basis = current
            elif current != basis:
                raise ValueError("Routes must share identity, territory, population, valuation horizon, currency, tax and unit basis")
            metadata = calculated["patient_forecast"]["metadata"]
            current_population_basis = {k: metadata.get(k) for k in (
                "eligible_population_unit", "treatment_starts_unit", "treatment_courses_unit",
                "population_input_fields")}
            if demand_population_basis is None:
                demand_population_basis = current_population_basis
            elif current_population_basis != demand_population_basis:
                raise ValueError("Routes must use the same demand population units and model fields")
            engine = case["cashflow_model"]["routes"]
            if route == "localization":
                if engine.get("manufacturing_partner") != "contract_manufacturing":
                    raise ValueError("Localization requires an explicit manufacturing partner route")
            elif engine.get("izvarino") != _ROUTE_ENGINE[route]:
                raise ValueError("Route label contradicts approved Izvarino financial route")
            feasibility = _route_feasibility(case, route)
            metrics = {owner: _route_metrics(calculated, owner)
                       for owner in ("izvarino", "manufacturing_partner")}
            for owner, value in metrics.items():
                rate = _comparison_rate(case, owner)
                if value["status"] == "complete":
                    if rate is None:
                        raise ValueError("Complete perspective requires a discount rate")
                    prior = rates[name].setdefault(owner, rate)
                    if prior != rate:
                        raise ValueError("Comparable routes require equal owner discount rates within each scenario")
            summary[name] = dict(feasibility=feasibility, perspectives=metrics,
                                 launch_year=calculated["patient_forecast"]["metadata"]["base_year"])
        rows[route] = dict(status="modelled", scenarios=summary)
        calculations[route] = result
    if basis is None:
        raise ValueError("At least one reviewed financial route is required")

    # Refusal is only a decision baseline. Never invent zero obligations or
    # assume that an abandoned contract has no exit costs.
    refusal = payload.get("refusal")
    baseline = dict(status="not_modelled", expected_npv=None,
                    reason="Incremental no-project baseline not explicitly supplied")
    if refusal is not None:
        if not isinstance(refusal, dict):
            raise ValueError("Refusal baseline must be an object")
        if refusal.get("basis") != "incremental_no_project" or refusal.get("no_incremental_obligations") is not True:
            baseline["reason"] = "Exit costs/obligations need an explicit reviewed baseline"
        elif not isinstance(refusal.get("rationale"), str) or not refusal["rationale"].strip():
            raise ValueError("Explicit no-project baseline requires a rationale")
        else:
            baseline = dict(status="scenario_assumption", expected_npv=0, rationale=refusal["rationale"],
                            warning="User-supplied incremental zero convention, not an approved valuation")
    rankings = {}
    for name in SCENARIO_NAMES:
        owners = {}
        for owner in ("izvarino", "manufacturing_partner"):
            comparable, excluded = [], []
            for route, row in rows.items():
                scenario = row["scenarios"].get(name)
                if not scenario:
                    excluded.append(dict(route=route, reason="not_modelled"))
                    continue
                metric = scenario["perspectives"][owner]
                if scenario["feasibility"]["status"] != "reviewed_positive":
                    excluded.append(dict(route=route, reason=scenario["feasibility"]["status"]))
                elif metric["status"] != "complete" or metric["expected_npv"] is None:
                    excluded.append(dict(route=route, reason=metric["status"]))
                else:
                    comparable.append(dict(route=route, expected_npv=metric["expected_npv"],
                        delta_to_no_project=(metric["expected_npv"] - baseline["expected_npv"]
                            if owner == "izvarino" and baseline["expected_npv"] is not None else None)))
            comparable.sort(key=lambda x: (-x["expected_npv"], x["route"]))
            owners[owner] = dict(comparable=comparable, excluded=excluded,
                                 status="partial" if excluded else "compared",
                                 discount_rate=rates[name].get(owner))
        rankings[name] = owners
    sensitivity_drivers = {
        route: _scenario_sensitivity_fields(option)
        for route, option in options.items() if isinstance(option, dict) and option.get("status") != "not_modelled"
    }
    scenario_priority, priority_exclusions, study_order = {}, {}, []
    for name in SCENARIO_NAMES:
        comparable, excluded = _decision_comparables(rankings[name]["izvarino"], rows, name, baseline)
        if comparable:
            scenario_priority[name] = comparable[0]["route"]
        elif baseline.get("expected_npv") is not None and not conditional:
            scenario_priority[name] = "no_project"
        else:
            scenario_priority[name] = None
        priority_exclusions[name] = excluded
        if name == "base":
            study_order = comparable
    if not study_order and baseline.get("expected_npv") is not None and not conditional:
        study_order = [dict(route="no_project", expected_npv=baseline["expected_npv"], delta_to_no_project=0)]
    first_route = scenario_priority.get("base")
    break_even = {
        route: _break_even_thresholds(calculations[route]["cases"]["base"])
        for route in calculations
    }
    if conditional:
        for route, calculation in calculations.items():
            threshold = conditional_threshold(calculation["cases"]["base"])
            if threshold is not None:
                break_even[route] = threshold
    for route, row in rows.items():
        if route not in break_even:
            break_even[route] = dict(status="not_modelled", blockers=[row.get("reason") or "Route packet not supplied"],
                                     next_action="Supply the complete route packet and its two current approvals.")
    if baseline.get("expected_npv") is not None:
        break_even["no_project"] = dict(status="not_applicable", expected_npv=baseline["expected_npv"],
                                        blockers=[], next_action="Confirm that no incremental obligations remain.")
    route_blockers = _route_blockers(rows)
    if baseline.get("expected_npv") is not None:
        route_blockers["no_project"] = dict(status="available", blockers=[],
                                            next_action="Confirm that no incremental obligations remain.")
    winners = [route for route in scenario_priority.values() if route]
    distinct_winners = set(winners)
    if not winners:
        priority_status = "not_comparable"
    elif len(winners) < len(SCENARIO_NAMES):
        priority_status = "partial"
    elif len(distinct_winners) > 1:
        priority_status = "scenario_sensitive"
    else:
        priority_status = "stable_within_supplied_cases"
    all_drivers = sorted({field for fields in sensitivity_drivers.values() for field in fields})
    if not first_route:
        first_metric = {}
        first_route_reason = "No route has both positive feasibility and a complete company-side base-case cash-flow result."
        next_action = "Resolve route evidence, net price, owner costs, discount rate and missing cash-flow amounts before assigning a study priority."
    elif first_route == "no_project":
        first_metric = {"expected_npv": baseline.get("expected_npv")}
        first_route_reason = "No route beats the explicitly confirmed no-project baseline in the base case; study refusal/no-project first."
        next_action = "Confirm that no incremental obligations remain and revisit routes only when rights, price, cohort or cost evidence changes."
    else:
        first_metric = next((item for item in study_order if item["route"] == first_route), {})
        first_route_reason = (
            "Highest base-case Izvarino NPV among routes with reviewed-positive feasibility and complete company cash flows; this is a study priority, not an investment decision."
            if len(study_order) > 1 else
            "Only route with reviewed-positive feasibility and complete company cash flows in the base case; this is a study priority, not an investment decision."
        )
        if priority_status == "scenario_sensitive":
            first_route_reason += " The first-ranked route changes across the supplied sensitivity cases."
        threshold = break_even.get(first_route) or {}
        next_action = threshold.get("next_action") or route_blockers[first_route]["next_action"]
    decision = dict(
        action="review_alternatives", automatic_selection=False,
        ranking_basis="base_scenario_izvarino_expected_npv",
        first_route_to_study=first_route,
        first_route_expected_npv=first_metric.get("expected_npv") if first_route else None,
        first_route_expected_npv_basis=(
            "explicit_no_project_baseline" if first_route == "no_project" else
            (calculations[first_route]["cases"]["base"]["cashflow"]["perspectives"]["izvarino"]["metrics"] or {}).get("npv_basis")
            if first_route else None
        ),
        first_route_reason=first_route_reason,
        route_study_order=[
            dict(route=item["route"], expected_npv=item["expected_npv"], delta_to_no_project=item["delta_to_no_project"])
            for item in study_order
        ],
        scenario_priority=scenario_priority, priority_exclusions=priority_exclusions,
        priority_status=priority_status, priority_stable=(priority_status == "stable_within_supplied_cases"),
        sensitivity_drivers=sensitivity_drivers, sensitivity_parameters=all_drivers,
        break_even=break_even, route_blockers=route_blockers,
        next_action=next_action,
        reconsider_if=["Changed clinical benefit or eligible cohort",
                       "New territorial rights or contractual obligations",
                       "Changed costs, access, price or financing assumptions"],
        note="Expected NPV is probability-weighted only where the cash-flow engine confirms a complete relevant event-probability model. Scenario cases are not probability weights.",
    )
    if conditional:
        numerical = {}
        for name in SCENARIO_NAMES:
            candidates = []
            for route, item in rows.items():
                scenario = item["scenarios"].get(name)
                if not scenario or scenario["feasibility"]["status"] == "blocked":
                    continue
                company = scenario["perspectives"]["izvarino"]
                partner = scenario["perspectives"]["manufacturing_partner"]
                if company["status"] != "complete" or company.get("expected_npv") is None:
                    continue
                if route == "localization" and partner["status"] != "complete":
                    continue
                candidates.append(dict(route=route, expected_npv=company["expected_npv"],
                    feasibility_status=scenario["feasibility"]["status"],
                    partner_expected_npv=partner.get("expected_npv"),
                    blockers=route_blockers[route]["blockers"]))
            if baseline.get("expected_npv") is not None:
                candidates.append(dict(route="no_project", expected_npv=baseline["expected_npv"],
                    feasibility_status="scenario_assumption", partner_expected_npv=None,
                    blockers=["Confirm no incremental obligations."]))
            candidates.sort(key=lambda x: (-x["expected_npv"], x["route"]))
            numerical[name] = dict(first=candidates[0] if candidates else None, order=candidates)
        decision["conditional_scenario_priority"] = numerical
        decision["conditional_notice"] = NOTICE
        decision["next_action"] = "Compare hypothetical economics, then verify the leading route's actual cohort, price, terms, rights and partner economics. No conditional ranking is a feasible-route approval."
    return dict(schema=ROUTE_COMPARISON_SCHEMA, status="reviewed_comparison_not_decision",
                **({"conditional_policy": POLICY, "conditional_notice": NOTICE} if conditional else {}),
                **({"financial_admission": {
                    "status": "conditional_sensitivity_calculated",
                    "can_calculate_npv": True,
                    "scenario_inputs_complete": True,
                    "both_independent_gates_approved": True,
                    "mode": "explicit_conditional_sensitivity",
                    "source_facts_promoted": False,
                    "note": "The range helper itself does not authorize NPV. This route calculation passed independent input-admission, ledger and two-gate checks; all synthetic/stress inputs remain scenario-only and do not establish commercial feasibility.",
                }} if conditional else {}),
                **({"demo_profile": True, "demo_disclaimer": payload.get("demo_disclaimer")}
                   if payload.get("demo_profile") is True else {}),
                basis={**basis, "demand_population_basis": demand_population_basis},
                routes=rows, refusal=baseline, rankings=rankings,
                calculations=calculations, weights=None, decision=decision,
                limitations=["Rankings compare only positive-feasibility, complete owner perspectives.",
                             "The first route is a study priority based on base-case Izvarino NPV, not an automatic selection or investment decision.",
                             "Localization is a contract manufacturing configuration, not a separate legal-rights route; partner economics must be complete before it can lead the study priority.",
                             "No summation of owner NPVs or scenario weighting. Probability of positive NPV and quantiles require a complete relevant event-probability model.",
                             "Break-even thresholds use the recorded company ledger; unposted patient-forecast costs make them lower bounds."])

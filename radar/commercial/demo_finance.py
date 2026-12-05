"""Synthetic, explicitly gated four-route finance demonstration.

Every amount, source locator, reviewer and approval in this module is invented
for UI/engine acceptance. The Retatrutide / obesity identity and NCT99999999 are synthetic placeholders only; no real protocol text is included. It is not a market estimate, expert opinion or
investment recommendation. The ordinary finance pipeline and cashflow engine
still perform every calculation and validation.
"""
from copy import deepcopy
from hashlib import sha256

from .dossier import candidate_approval_digest, identity_approval_digest


DEMO_PROFILE = True
DEMO_NCT = "NCT99999999"
SCENARIOS = {
    "pessimistic": {"eligible": 8000, "revenue": 2_000_000},
    "base": {"eligible": 10000, "revenue": 2_500_000},
    "optimistic": {"eligible": 12000, "revenue": 3_000_000},
}
DEMO_NET_PRICE_PER_PATIENT_MONTH = 2_000_000 / 13_000
ROUTES = ("development", "licensing", "localization", "rights_acquisition")
ROUTE_LABELS = {
    "development": "Разработка",
    "licensing": "Лицензирование",
    "localization": "Локализация",
    "rights_acquisition": "Покупка прав",
}
REVIEW_DATE = "2026-12-05"
DISCLAIMER = (
    "ДЕМО: все числа, когорты, источники, вероятности, договорные условия и "
    "подтверждения условные. Подтверждения созданы только для проверки "
    "демопрофиля и не являются экспертными или коммерческими одобрениями."
)


def _sha(label):
    return sha256(("PharmaRadar demo only · " + label).encode("utf-8")).hexdigest()


def _evidence(value, label, unit=None):
    item = {
        "value": value,
        "status": "scenario",
        "assumption": "Условное демонстрационное значение; не рыночный факт.",
    }
    if unit:
        item["unit"] = unit
    return item


def _snapshot():
    return {
        "url": "https://example.org/pharmaradar-demo/clinicaltrials/" + DEMO_NCT,
        "sha256": _sha("synthetic registry snapshot · Retatrutide · obesity · NCT99999999"),
        "retrieved_at": REVIEW_DATE + "T00:00:00Z",
        "synthetic_demo": True,
        "source_type": "synthetic_clinicaltrials_api_cache",
        "note": "Placeholder only; no real ClinicalTrials.gov record or protocol text is represented."
    }


def _candidate():
    source = _snapshot()
    candidate = {
        "molecule_id": "DEMO-RETATRUTIDE-OBESITY-001",
        "label": "Retatrutide · синтетическое демо",
        "indication": "Ожирение · синтетическая демо-когорта",
        "nct": DEMO_NCT,
        "ranking_provenance": {
            "schema": "pharmaradar.commercial.catboost_manifest.v1",
            "ranking_type": "catboost_phase_transition",
            "ranking_source": "DEMO ONLY · synthetic Retatrutide / obesity ranking manifest",
            "ranking_sha256": _sha("synthetic ranking"),
            "ranking_date": REVIEW_DATE,
            "rank": 1,
            "molecule_id": "DEMO-RETATRUTIDE-OBESITY-001",
            "label": "Retatrutide · синтетическое демо",
            "catboost_score": 0.5,
            "baseline_phase": 2.0,
            "model_event": "demo_phase_transition",
        },
        "registry_match": {
            "nct": DEMO_NCT,
            "exact_match": True,
            "matched_search_terms": ["retatrutide"],
            "matched_interventions": ["retatrutide"],
            "source": source,
            "synthetic_placeholder": True,
        },
        "discovery": {
            "cohort": {"nct": DEMO_NCT, "source": source, "title": "Retatrutide / obesity · synthetic cache placeholder"},
            "evidence_candidates": [],
        },
        "review_decisions": {"kind": "chronic", "nct": DEMO_NCT, "reviews": {}, "assumptions": {}},
        "identity_review": {
            "status": "approved",
            "reviewer": "DEMO ONLY — не эксперт",
            "demo_only": True,
            "rationale": "Синтетическая отметка для проверки интерфейса; не экспертное заключение.",
            "evidence_locator": "DEMO/identity",
            "reviewed_at": REVIEW_DATE,
            "molecule_identity_confirmed": True,
            "intervention_identity_confirmed": True,
            "indication_match_confirmed": True,
            "approved_evidence_sha256": None,
        },
        "review": {
            "status": "approved",
            "reviewer": "DEMO ONLY — не эксперт",
            "demo_only": True,
            "rationale": "Синтетическая отметка для проверки расчёта; не коммерческое одобрение.",
            "reviewed_at": REVIEW_DATE,
            "approved_input_sha256": None,
        },
    }
    return candidate


def _route_evidence(route):
    requirements = {
        "development": (
            "clinical_benefit", "freedom_to_operate", "development_budget", "development_capability",
        ),
        "licensing": (
            "clinical_benefit", "territorial_rights", "license_terms", "freedom_to_operate",
        ),
        "localization": (
            "clinical_benefit", "manufacturing_rights", "site_qualification", "transfer_requirements",
            "contract_terms", "territorial_rights", "freedom_to_operate",
        ),
        "rights_acquisition": (
            "clinical_benefit", "territorial_rights", "acquisition_terms", "freedom_to_operate",
        ),
    }[route]
    return {
        field: {
            "status": "confirmed_positive",
            "date": REVIEW_DATE,
            "method": "DEMO synthetic acceptance fixture",
            "source": {
                "url": f"https://example.org/pharmaradar-demo/{route}/{field}",
                "locator": f"DEMO/{route}/{field}",
                "reference": f"DEMO-{route.upper()}-{field.upper()}",
            },
        }
        for field in requirements
    }


def _flow(flow_id, owner, category, year, direction, amount, *,
          internal=False, transaction_id=None):
    return {
        "id": flow_id,
        "owner": owner,
        "category": category,
        "year": year,
        "direction": direction,
        "amount": _evidence(amount, flow_id, "RUB"),
        "currency": "RUB",
        "conditional_on": None,
        "internal_transfer": internal,
        "transaction_id": transaction_id,
    }


def _cashflow_model(route, revenue):
    izvarino_route = {
        "development": "own_development",
        "licensing": "license_in",
        "localization": "own_development",
        "rights_acquisition": "rights_acquisition",
    }[route]
    partner_enabled = route == "localization"
    flows = []
    if route == "development":
        flows.extend([
            _flow("development_clinical_budget", "izvarino", "clinical_development", 0, "outflow", 100_000),
            _flow("development_regulatory_budget", "izvarino", "regulatory", 0, "outflow", 30_000),
        ])
    elif route == "licensing":
        flows.extend([
            _flow("license_upfront", "izvarino", "license_upfront", 0, "outflow", 200_000),
            _flow("license_milestone", "izvarino", "license_milestone", 0, "outflow", 150_000),
            _flow("license_royalty", "izvarino", "royalty", 1, "outflow", 100_000),
        ])
    elif route == "localization":
        fee = revenue * 0.02
        transfer = 30_000
        production_cost = revenue * 0.004
        flows.extend([
            _flow("local_clinical_budget", "izvarino", "clinical_development", 0, "outflow", 20_000),
            _flow("local_transfer_fee", "izvarino", "technology_transfer_fee", 0, "outflow",
                  transfer, internal=True, transaction_id="demo-transfer-001"),
            _flow("local_manufacturing_service", "izvarino", "manufacturing_service", 1, "outflow",
                  fee, internal=True, transaction_id="demo-manufacturing-001"),
            _flow("local_regulatory_budget", "izvarino", "regulatory", 0, "outflow", 30_000),
            _flow("partner_transfer_revenue", "manufacturing_partner", "technology_transfer_revenue", 0,
                  "inflow", transfer, internal=True, transaction_id="demo-transfer-001"),
            _flow("partner_manufacturing_revenue", "manufacturing_partner", "manufacturing_revenue", 1,
                  "inflow", fee, internal=True, transaction_id="demo-manufacturing-001"),
            _flow("partner_capex", "manufacturing_partner", "capex", 0, "outflow", 25_000),
            _flow("partner_production_cost", "manufacturing_partner", "production_cogs", 1, "outflow",
                  production_cost),
        ])
    elif route == "rights_acquisition":
        flows.extend([
            _flow("rights_upfront", "izvarino", "rights_acquisition", 0, "outflow", 1_700_000),
            _flow("rights_milestone", "izvarino", "acquisition_milestone", 0, "outflow", 400_000),
        ])
    return {
        "currency": "RUB",
        "base_year": 2027,
        "horizon_years": 1,
        "money_basis": "nominal",
        "discount_rate_basis": "nominal",
        "tax_treatment": {"izvarino": "pre_tax", "manufacturing_partner": "pre_tax"},
        "discount_rate": {
            owner: _evidence(0.0, owner + " discount rate", "fraction")
            for owner in ("izvarino", "manufacturing_partner")
        },
        "routes": {
            "izvarino": izvarino_route,
            "manufacturing_partner": "contract_manufacturing" if partner_enabled else None,
        },
        "events": [{
            "id": "commercial_launch",
            "parent_event_id": None,
            "year": 0,
            "conditional_probability": _evidence(1.0, "launch probability", "fraction"),
        }],
        "cash_flows": flows,
    }


def _case(route, scenario, values):
    revenue = values["revenue"]
    candidate = _candidate()
    payload = {
        "schema_version": 1,
        "demo_profile": True,
        "demo_disclaimer": DISCLAIMER,
        "candidate": candidate,
        "commercial_scope": {
            "territory": "RU",
            "population_id": "demo-cohort",
            "population_definition": "Условная когорта PharmaRadar; не реальная популяция.",
        },
        "route_evidence": _route_evidence(route),
        "patient_forecast": {
            "inputs": {
                "base_year": _evidence(2027, "base year", "year"),
                "horizon_years": _evidence(1, "horizon", "years"),
                "existing_eligible": _evidence(values["eligible"], "eligible patients", "patients"),
                "new_eligible_annual": _evidence(0, "new eligible patients", "patients/year"),
                "access_fraction": _evidence(0.5, "access fraction", "fraction"),
                "share_fraction_by_year": [
                    _evidence(0.0, "pre-launch share", "fraction"),
                    _evidence(0.5, "launch-year share", "fraction"),
                ],
                "units_per_month": _evidence(1.0, "units per episode", "units/episode"),
                "duration_months": _evidence(12, "chronic treatment duration", "months"),
                "monthly_discontinuation_fraction": _evidence(0.0, "monthly discontinuation", "fraction"),
                "net_price_per_unit": _evidence(DEMO_NET_PRICE_PER_PATIENT_MONTH, "net price per patient-month", "RUB/patient_month"),
                "variable_cost_per_unit": _evidence(0.0, "variable cost", "RUB/unit"),
                "royalty_fraction": _evidence(0.0, "forecast royalty", "fraction"),
                "fixed_annual_cost": _evidence(0.0, "fixed cost", "RUB/year"),
            }
        },
        "integration": {
            "currency": "RUB",
            "treatment_unit": "patient_month",
            "price_basis": "per_treatment_unit",
            "launch_event_id": "commercial_launch",
        },
        "cashflow_model": _cashflow_model(route, revenue),
        "cashflow_coverage": {
            "izvarino": {
                "status": "complete",
                "reviewer": "DEMO ONLY — не эксперт",
                "rationale": "Условный полный ledger для демонстрации; не реальная проверка.",
                "reviewed_at": REVIEW_DATE,
            },
            "manufacturing_partner": {
                "status": "complete" if route == "localization" else "not_modelled",
                "reviewer": "DEMO ONLY — не эксперт",
                "rationale": "Условные денежные потоки партнёра." if route == "localization"
                    else "Партнёр не моделируется на этом маршруте.",
                "reviewed_at": REVIEW_DATE,
            },
        },
    }
    candidate["identity_review"]["approved_evidence_sha256"] = identity_approval_digest(payload)
    candidate["review"]["approved_input_sha256"] = candidate_approval_digest(payload)
    return payload


def build_demo_package():
    """Return twelve full, separately signed synthetic cases for the existing route engine."""
    routes = {}
    for route in ROUTES:
        routes[route] = {
            "cases": {
                scenario: _case(route, scenario, values)
                for scenario, values in SCENARIOS.items()
            }
        }
    return {
        "schema": "pharmaradar.commercial.route_comparison.v1",
        "demo_profile": True,
        "demo_disclaimer": DISCLAIMER,
        "molecule": "Retatrutide · синтетическое демо",
        "indication": "Ожирение · синтетическая демо-когорта",
        "routes": routes,
        "refusal": {
            "basis": "incremental_no_project",
            "no_incremental_obligations": True,
            "rationale": "Условная нулевая база для сравнения; реальные обязательства нужно проверить отдельно.",
        },
    }

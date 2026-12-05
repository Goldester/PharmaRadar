"""Explicit human review records; never approve finance or populate assumptions."""
from copy import deepcopy
from datetime import date

from radar.commercial.dossier import candidate_approval_digest, identity_approval_digest

CHECKS = ("molecule_identity_confirmed", "intervention_identity_confirmed", "indication_match_confirmed")


def required_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > 10000:
        raise ValueError("Заполни поле: " + key)
    return value.strip()


def identity_current(packet):
    candidate = packet.get("candidate") or {}
    review = candidate.get("identity_review") or {}
    if not isinstance(review, dict):
        return False
    try:
        stamp = required_text(review, "reviewed_at")
        if date.fromisoformat(stamp).isoformat() != stamp:
            return False
        for key in ("reviewer", "rationale", "evidence_locator"):
            required_text(review, key)
        return (review.get("status") == "approved"
                and all(review.get(k) is True for k in CHECKS)
                and review.get("approved_evidence_sha256") == identity_approval_digest(packet))
    except (ValueError, TypeError):
        return False


def _conditional_route_approval(packet, gate, record):
    from radar.commercial.auto_route_draft import POLICY, SCENARIOS, ROUTES
    from radar.commercial.dossier import ROUTE_COMPARISON_SCHEMA
    if (packet.get("schema") != ROUTE_COMPARISON_SCHEMA or packet.get("conditional_policy") != POLICY
            or packet.get("demo_profile") or packet.get("test_fixture")
            or not isinstance(record, dict) or record.get("all_cases_confirmed") is not True):
        raise ValueError("Подтверди явным действием проверку всех 12 условных пакетов.")
    if gate not in ("identity", "commercial"):
        raise ValueError("Неизвестный этап проверки.")
    if gate == "commercial" and record.get("conditional_coverage_confirmed") is not True:
        raise ValueError("Подтверди полноту условного перечня денежных потоков; это не подтверждение реальных договоров.")
    routes = packet.get("routes")
    if not isinstance(routes, dict) or set(routes) != set(ROUTES):
        raise ValueError("Ожидаются четыре маршрута.")
    result = deepcopy(packet)
    cases = []
    for route in ROUTES:
        option = result["routes"][route]
        rows = option.get("cases") if isinstance(option, dict) else None
        if not isinstance(rows, dict) or set(rows) != set(SCENARIOS):
            raise ValueError("Ожидаются три сценария каждого маршрута.")
        for name in SCENARIOS:
            case = rows[name]
            if not isinstance(case, dict) or case.get("demo_profile") or case.get("test_fixture"):
                raise ValueError("Демо и тестовые пакеты не утверждаются.")
            candidate = case.get("candidate") or {}
            context = (candidate.get("research_context") or {}).get("conditional_model") or {}
            if (context.get("policy_version") != POLICY or context.get("route") != route
                    or context.get("scenario") != name):
                raise ValueError("Маршрут или сценарий не совпадает с пакетом.")
            cases.append((rows, name, route, case))
    if len({identity_approval_digest(case) for _, _, _, case in cases}) != 1:
        raise ValueError("Все сценарии должны относиться к одной идентичности и показанию.")
    if gate == "identity":
        result.pop("refusal", None)
    else:
        if not all(identity_current(case) for _, _, _, case in cases):
            raise ValueError("Первое подтверждение отсутствует или устарело хотя бы в одном сценарии.")
        if record.get("no_project_confirmed") is True:
            result["refusal"] = {
                "basis": "incremental_no_project", "no_incremental_obligations": True,
                "rationale": "Эксперт явно подтвердил условное отсутствие дополнительных обязательств при отказе: "
                             + required_text(record, "rationale"),
            }
        else:
            result.pop("refusal", None)
    for rows, name, route, case in cases:
        if gate == "commercial":
            coverage = case.get("cashflow_coverage")
            if not isinstance(coverage, dict) or set(coverage) != {"izvarino", "manufacturing_partner"}:
                raise ValueError("Не указан перечень денежных потоков обеих сторон.")
            for owner, value in coverage.items():
                if not isinstance(value, dict):
                    raise ValueError("Некорректный перечень денежных потоков.")
                value.update(status="complete" if owner == "izvarino" or route == "localization" else "not_modelled",
                    reviewer=required_text(record, "reviewer"), reviewed_at=required_text(record, "reviewed_at"),
                    rationale="Подтверждён перечень условных потоков, не действительные договоры. "
                              + required_text(record, "rationale"))
            case["conditional_refusal"] = deepcopy(result.get("refusal"))
        else:
            case.pop("conditional_refusal", None)
        rows[name] = record_approval(case, gate, record)
    return result


def record_approval(packet, gate, record):
    if isinstance(packet, dict) and packet.get("conditional_policy"):
        return _conditional_route_approval(packet, gate, record)
    if not isinstance(packet, dict) or not isinstance(packet.get("candidate"), dict) or not isinstance(record, dict):
        raise ValueError("Нужен исходный пакет проверки и заполненная форма.")
    if packet.get("test_fixture") is True or packet.get("candidate", {}).get("test_fixture") is True:
        raise ValueError("Тестовый пример нельзя утверждать.")
    result = deepcopy(packet)
    candidate = result["candidate"]
    if not all(isinstance(candidate.get(k), dict) and candidate[k] for k in ("registry_match", "discovery", "review_decisions")):
        raise ValueError("Сначала подготовь полный пакет проверки выбранного показания.")
    for key in ("label", "nct", "indication"):
        required_text(candidate, key)
    stamp = required_text(record, "reviewed_at")
    if date.fromisoformat(stamp).isoformat() != stamp:
        raise ValueError("Дата проверки должна быть YYYY-MM-DD.")
    approval = {"status":"approved", "reviewer":required_text(record,"reviewer"),
                "reviewed_at":stamp, "rationale":required_text(record,"rationale")}
    if gate == "identity":
        if not all(record.get(key) is True for key in CHECKS):
            raise ValueError("Подтверди все три признака идентичности.")
        approval.update({key:True for key in CHECKS})
        approval["evidence_locator"] = required_text(record,"evidence_locator")
        approval["approved_evidence_sha256"] = identity_approval_digest(result)
        candidate["identity_review"] = approval
        candidate["review"] = {"status":"pending"}
    elif gate == "commercial":
        if not identity_current(result):
            raise ValueError("Первое подтверждение отсутствует или устарело. Повтори проверку идентичности.")
        if record.get("assumptions_confirmed") is not True:
            raise ValueError("Подтверди проверку коммерческих предпосылок и источников.")
        approval["approved_input_sha256"] = candidate_approval_digest(result)
        candidate["review"] = approval
    else:
        raise ValueError("Неизвестный этап проверки.")
    return result

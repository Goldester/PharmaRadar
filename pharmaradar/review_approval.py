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


def record_approval(packet, gate, record):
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

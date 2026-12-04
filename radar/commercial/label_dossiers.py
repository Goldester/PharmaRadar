"""Independent label-based research when trial evidence is incomplete."""
from hashlib import sha256
import json
import re

from .market_reference import concept

SCHEMA = "pharmaradar.commercial.label_indication_dossier.v1"
DIRECT = re.compile(r"\bis\s+indicated\s+(?:for\s+(?:the\s+)?treatment\s+of|to\s+treat)\s+([^.;:\n]{3,180})(?=[.;:]|$)", re.I)
COMPLEX = re.compile(r"\b(?:and|or|except|including|following|with|without|in combination|adjunctive|not|only)\b|[,/()]", re.I)


def _id(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def label_topics(record):
    """Keep literal short topics; complex indication text needs a human scope decision."""
    if record.get("identity_scope") != "exact_active_ingredient_candidate":
        return []
    active = record.get("active_ingredients") or []
    if len(active) != 1 or not record.get("set_id") or not record.get("url"):
        return []
    source = {k:record.get(k) for k in ("set_id", "version", "source_date", "url", "source", "active_ingredients")}
    chunks = record.get("indication_text_candidates") or []
    if not isinstance(chunks, list):
        return []
    out = []
    for idx, chunk in enumerate(chunks[:4]):
        if not isinstance(chunk, str) or not chunk.strip():
            continue
        normalized = " ".join(chunk.split())
        matches = list(DIRECT.finditer(normalized))
        for m in matches:
            topic = m[1].strip()
            flags = []
            if COMPLEX.search(topic) or len(matches) != 1:
                flags.append("compound_or_qualified_scope")
            if not record.get("source_date"):
                flags.append("undated_label")
            loc = dict(section="SPL 34067-9", chunk=idx, start=m.start(1), end=m.end(1),
                       text_sha256=sha256(normalized.encode()).hexdigest())
            out.append(dict(id=_id([source,loc]), topic=topic, flags=flags, source=source, locator=loc,
                            status="label_topic_candidate", indication_confirmed=False))
    return out


def build_label_dossiers(result, *, requested_indication=None, requested_nct=None, max_topics=3):
    """Never insert label evidence into the NCT-bound finance/review packet."""
    if not 1 <= max_topics <= 10:
        raise ValueError("max_topics must be 1..10")
    label = result.get("label_evidence") or {}
    records = label.get("records") or []
    topics = [c for r in records if isinstance(r, dict) for c in label_topics(r)]
    topics = list({c["id"]:c for c in topics}.values())
    trial_topics = {concept(r.get("indication")) for r in result.get("indication_dossiers", [])}
    # Keep label-only topics distinct from registry rows; do not treat a similar
    # name as confirmation of the registry cohort or split combination labels.
    candidates = [c for c in topics if not c["flags"] and concept(c["topic"]) not in trial_topics]
    if requested_indication:
        candidates = [c for c in candidates if concept(c["topic"]) == concept(requested_indication)]
    groups = {}
    for c in candidates:
        groups.setdefault(concept(c["topic"]), []).append(c)
    rows = []
    for group in list(groups.values())[:max_topics]:
        topic = group[0]["topic"]
        rows.append(dict(schema=SCHEMA, indication=topic, anchor_nct=None, evidence_basis="label_topic_only",
                         status="preliminary_not_approved", label_topics=group, registry_coverage=result.get("registry_coverage"),
                         review_gates=dict(identity="pending", commercial="pending"),
                         financial_inputs=None, usable_in_financial_model=False,
                         first_blocked_stage="indication_and_cohort_review"))
    if requested_indication and concept(requested_indication) not in trial_topics and not rows and not requested_nct:
        rows.append(dict(schema=SCHEMA, indication=requested_indication, anchor_nct=None,
                         evidence_basis="user_requested_unverified_scope", status="preliminary_not_approved",
                         label_topics=[], registry_coverage=result.get("registry_coverage"),
                         review_gates=dict(identity="pending", commercial="pending"), financial_inputs=None,
                         usable_in_financial_model=False, first_blocked_stage="indication_and_cohort_review"))
    if requested_nct:
        rows = []  # Never substitute a label for an explicitly selected NCT.
    return dict(schema=SCHEMA, status="partial_dossiers" if rows else "manual_label_scope_review" if records else
                "no_label_evidence_in_checked_sources", dossiers=rows, topics=topics,
                deferred_topics=max(0,len(groups)-max_topics), registry_coverage=result.get("registry_coverage"),
                label_coverage=label.get("status"), usable_in_financial_model=False)

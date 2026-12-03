"""Explicit condition-scoped search and lexical review triage.

Hints help reviewers navigate candidates; they never certify relevance,
geography, units, cohort fit, rights, or any numerical model input.
"""
from collections import Counter
import hashlib
import json
import re


RUSSIAN_METRICS = {
    "annual_incidence": ("заболеваемость", "впервые выявленные"),
    "prevalence": ("распространенность", "распространённость", "популяция"),
    "eligible_fraction": ("тяжесть заболевания", "критерии включения", "биомаркер"),
    "treatment_access": ("доступность лечения", "охват лечением"),
    "treatment_duration": ("длительность лечения", "прекращение лечения"),
}
RUSSIAN_SIGNALS = {
    "annual_incidence": r"заболеваемост|впервые выявлен",
    "prevalence": r"распростран[её]н|популяци",
    "eligible_fraction": r"тяжест|критери|биомаркер|стади",
    "treatment_access": r"доступност|охват|получа\w* лечен",
    "treatment_duration": r"длительност|продолжительност|прекращен",
}
RU_TERMS = ("Russia", "Russian Federation", "Russian", "Россия", "России", "Российская Федерация", "РФ")
RU_MENTION = re.compile(r"\b(?:russia|russian|росси\w*|рф)\b", re.I)
CAUTION = re.compile(
    r"\b(?:globally|worldwide|global|BRICS|confidence interval|uncertainty interval|"
    r"95\s*%\s*(?:CI|UI)|p\s*[=<]|odds ratio|hazard ratio|relative risk|"
    r"доверительн\w*\s+интервал|отношение шансов)\b", re.I
)


def _normalize(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def _contains(text, terms):
    text = _normalize(text)
    return any(re.search(r"(?<!\w)" + re.escape(_normalize(term)) + r"(?!\w)", text)
               for term in terms)


def focus_terms(cohort, condition, aliases=()):
    if not isinstance(condition, str) or not condition.strip():
        raise ValueError("An explicit focus condition is required")
    matches = [x for x in cohort.get("conditions", [])
               if isinstance(x, str) and _normalize(x) == _normalize(condition)]
    if len(matches) != 1:
        raise ValueError("Focus condition must match exactly one registered cohort condition")
    if isinstance(aliases, (str, bytes)) or len(aliases) > 6:
        raise ValueError("Supply up to six individual condition aliases")
    terms = [matches[0]]
    for alias in aliases:
        if (not isinstance(alias, str) or not 1 <= len(alias.strip()) <= 100
                or not re.fullmatch(r"[\w ,.-]+", alias.strip(), flags=re.UNICODE)
                or not any(char.isalpha() for char in alias)):
            raise ValueError("Condition aliases must be plain words or phrases")
        if _normalize(alias) not in {_normalize(x) for x in terms}:
            terms.append(alias.strip())
    return matches[0], terms


def focused_plan(cohort, condition, aliases=()):
    # Import lazily to reuse the existing metric definitions and escaping.
    from .discovery import PARAMETERS, phrase
    selected, terms = focus_terms(cohort, condition, aliases)
    def field(values):
        return "(" + " OR ".join("TITLE_ABS:" + phrase(value) for value in values) + ")"
    return [{
        "parameter": parameter,
        "condition": selected,
        "focus_terms": terms,
        "query": f"{field(terms)} AND {field(RU_TERMS)} AND "
                 f"{field(metric.split(' OR ') + list(RUSSIAN_METRICS[parameter]))}",
    } for parameter, metric in PARAMETERS.items()]


def review_hints(hit, terms):
    title = hit.get("article_title") or ""
    quote = hit.get("quote") or ""
    title_match = _contains(title, terms)
    quote_match = _contains(quote, terms)
    ru_quote = bool(RU_MENTION.search(quote))
    caution = bool(CAUTION.search(quote))
    if quote_match and ru_quote and not caution:
        priority = "direct_text_signal"
    elif title_match or quote_match:
        priority = "context_required"
    else:
        priority = "weak_condition_signal"
    return {
        "priority": priority,
        "condition_in_title": title_match,
        "condition_in_quote": quote_match,
        "russia_in_quote": ru_quote,
        "global_or_statistical_context": caution,
        "rights_status": "not_reviewed",
        "warning": "Lexical hints only; no relevance, geography, denominator, rights or cohort approval.",
    }


def triage(discovery, condition, aliases=()):
    """Sidecar index of every source candidate, never a filtered input set."""
    selected, terms = focus_terms(discovery["cohort"], condition, aliases)
    rows = discovery.get("evidence_candidates")
    if not isinstance(rows, list):
        raise ValueError("Discovery must contain an evidence candidate list")
    entries = []
    seen = set()
    for hit in rows:
        if (not isinstance(hit, dict) or not isinstance(hit.get("id"), str)
                or not hit["id"] or hit["id"] in seen
                or hit.get("status") != "candidate" or hit.get("usable_in_model") is not False):
            raise ValueError("Expected distinct unapproved source candidates")
        seen.add(hit["id"])
        hints = review_hints(hit, terms)
        if hit.get("parameter") == "clinical_evidence":
            hints["priority"] = "clinical_evidence_separate"
            hints["warning"] = "Global clinical evidence; not Russian epidemiology or a market input."
        entries.append({
            "candidate_id": hit["id"],
            "publication": hit.get("url"),
            "pmid": hit.get("pmid"),
            "parameter": hit.get("parameter"),
            "source_condition": hit.get("condition_query"),
            "source_sha256": (hit.get("source") or {}).get("sha256"),
            **hints,
        })
    order = {"direct_text_signal": 0, "context_required": 1, "weak_condition_signal": 2,
             "clinical_evidence_separate": 3}
    entries.sort(key=lambda row: (order[row["priority"]], row["publication"] or "", row["candidate_id"]))
    counts = Counter(row["priority"] for row in entries)
    return {
        "schema": "pharmaradar.commercial.evidence_triage.v1",
        "nct": discovery["cohort"]["nct"],
        "focus_condition": selected,
        "focus_terms": terms,
        "source_candidate_count": len(rows),
        "source_candidates_sha256": hashlib.sha256(json.dumps(
            rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")).hexdigest(),
        "unique_publications": len({row["publication"] for row in entries if row["publication"]}),
        "counts": {key: counts[key] for key in order},
        "entries": entries,
        "warning": "Review order only. All candidates remain unapproved; no numerical input is produced.",
    }

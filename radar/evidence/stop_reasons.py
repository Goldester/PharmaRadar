"""Build and freeze the ClinicalTrials.gov stopping-reason audit without later outcomes."""

import argparse
import csv
from collections import Counter
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
from radar.editions.release_history import load_issue_versions, load_json, posted_date, save_json, version_available


FIELD = "protocolSection.statusModule.whyStopped"
SEPTEMBER = ROOT / "data/clinical_issues/2026-09-14_2026-09-21"
AUDIT = ROOT / "reports/stop_reasons"
SALT = "pharmaradar-stopping-reason-holdout-v1|"
MONTHLY_RANDOM_N = 28
MONTHLY_ENRICHED_N = 8
HIGH_CONSEQUENCE_TERMS = re.compile(
    r"\b(?:adverse|safety|toxic\w*|futil\w*|effic\w*|benefit\w*|interim|risk\w*|harm\w*)\b", re.I)
RULE_VERSION = "1.0"
LABELS = ("safety", "efficacy", "enrollment", "resources", "sponsor_priority", "business", "mixed", "no_reason", "unknown")
SUBSETS = ("september_census", "november_random", "november_text_enriched")
CLINICAL = frozenset({"safety", "efficacy"})
REASONS = {
    "safety": (
        r"\badverse (?:events?|reactions?|effects?)\b", r"\b(?:safety (?:signals?|concerns?|issues?|problems?|reasons?)|concerns? (?:about|regarding|over) safety)\b",
        r"\b(?:dose[ -]limiting |unacceptable |excessive )?toxicit(?:y|ies)\b",
        r"\b(?:poor|limited|insufficient|unacceptable) tolerability\b",
        r"\b(?:poorly|not well|not adequately) tol(?:er|ear)ated\b",
        r"\b(?:unable to tolerate|intolerab(?:le|ility))\b",
        r"\b(?:greater|more|higher) than (?:expected|anticipated) lymphodepletion\b",
        r"(?:(?<=due to )|(?<=because of )|(?<=stopped for ))(?:participant |patient )?safety\b"
        r"(?! (?:monitoring|follow[- ]up|review|assessment))",
    ),
    "efficacy": (
        r"\bfutil(?:e|ity)\b(?! (?:of|in|due to) (?:further |low |slow |poor )?(?:accrual|enrol+ment|recruitment))",
        r"\b(?:lack of|insufficient|poor|inadequate|minimal|suboptimal|low|marginal|limited) "
        r"(?:clinical efficacy|efficacy|(?:clinical|anti[- ]?tumo[u]?r) activity|(?:treatment|clinical|tumo[u]?r) response)\b",
        r"\bdid not (?:meet|achieve|reach|support) (?:its |the )?(?:pre[- ]?specified |primary |study |efficacy )*(?:endpoints?|efficacy (?:target|threshold|objective)s?)\b",
        r"\b(?:failed to meet|failure to (?:meet|achieve)) (?:its |the )?(?:primary |efficacy )+(?:endpoint|target|threshold)s?\b",
        r"\bdid not achieve statistical significance in\b", r"\b(?:nonresponse|no clinical (?:response|benefit)|no evidence of (?:benefit|clinical efficacy))\b",
    ),
    "enrollment": (
        r"\b(?:slow|poor|low|insufficient|limited|inadequate|unable to meet|lack of(?: timely)?|difficulty with) (?:(?:participant|patient|subject|timely) )?(?:enrol+ment|accrual|recruitment)\b",
        r"\b(?:enrol+ment|accrual|recruitment) (?:has declined|challenges?|(?:rate |target )?too low|was (?:slow|poor|low|insufficient|inadequate)|difficulties|delays?)\b",
        r"\b(?:difficulty|difficulties|challenges|lack of success) (?:with |in )?(?:enrol+ing|accruing|recruiting)\b",
        r"\b(?:unable|failed|failure) to (?:accrue|enrol+|recruit|retain)\b",
        r"\b(?:no|zero) (?:participants?|patients?|subjects?) (?:could be|were) enrol+ed\b",
        r"\bno enrol+ment\b(?! (?:is|was) (?:planned|anticipated))",
        r"\b(?:low|poor|insufficient) (?:participant |patient )?retention\b", r"<\s*\d+%\s+participation\b",
    ),
    "resources": (
        r"\b(?:lack|loss|withdrawal|shortage|unavailability) of (?:(?:external|anticipated|financial|research|staff|drug) )?(?:funding|support|resources?|staff|budget|(?:drug|product) supply|access to (?:drug|study sites?))\b",
        r"\b(?:funding (?:issues?|problems?|disruptions?|constraints?|cuts?|lost|was withdrawn)|funder withdrew|budget(?:ary)? constraints?|resource limitations?)\b",
        r"\b(?:(?:did not|failed to) receive|waiting for|until new) (?:(?:the|new|anticipated) ){0,2}funding\b",
        r"(?<=due to )(?:(?:the|new|anticipated) ){0,2}funding\b",
        r"\b(?:study|drug|product|equipment|funding|staff|resources?) (?:was |were |is |are )?(?:no longer available|unavailable|not available)\b",
        r"\b(?:drugs?|equipment)(?:\s*[/&]\s*(?:drugs?|equipment))? (?:was |were |is |are )?(?:no longer available|unavailable|not available)\b",
        r"\b(?:no|stopped the) (?:supply of drugs|drug supply)\b",
        r"\b(?:was|were) no longer available for (?:newly )?enrol+ed (?:participants|patients)\b",
        r"\b(?:IMP|study (?:drug|product)) (?:has )?expired\b",
        r"\b(?:site closure|sites? (?:was |were )?closed due to lack of resources|staffing shortages?)\b",
        r"^(?:budgeting\s*/\s*)?funding\.?$", r"\(funding\)",
    ),
    "sponsor_priority": (
        r"\b(?:re[- ]?prioriti[sz]\w+|changes? in (?:company |sponsor |strategic )?priorities)\b",
        r"\b(?:development |research and development |company |sponsor )strateg(?:y|ies) (?:adjust(?:ed|ments?)|chang(?:ed|es?))\b",
        r"\badjusted its (?:development|research and development) strategy\b",
        r"\b(?:product |development )?pipeline (?:adjustments?|changes?)\b",
        r"\bstrategic (?:company resourcing (?:decision|reasons?)s?|decisions?|reasons?)\b",
    ),
    "business": (
        r"\b(?:business|commercial) (?:reasons?|decisions?|considerations?|viability|priorities)\b",
        r"\b(?:bankrupt(?:cy)?|insolven(?:t|cy)|ceased (?:business |company )?operations|no longer in business|went out of business|closed its business)\b",
    ),
}
MATCHERS = {reason: re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.I)
            for reason, patterns in REASONS.items()}
CLAUSE_BOUNDARY = re.compile(r"[.;!?]|\b(?:but|however|rather than)\b", re.I)
NEGATED_BEFORE = re.compile(
    r"\b(?:(?:not|never) (?:due to|related to|associated with|attributable to|based on|because of|driven by|caused by)|"
    r"unrelated to|independent of|without|no(?: new| known| identified| reported| observed| evidence of)?)(?:[\s,:/]+[\w'-]+){0,8}[\s,:/]*$", re.I)
NEGATED_AFTER = re.compile(
    r"^[, ]*(?:(?:was|were|is|are) )?(?:not (?:a (?:reason|factor|concern|problem)|observed|reported|identified|detected|suspected|involved)|"
    r"did not (?:contribute|play a role|lead to|cause)|ruled out)\b", re.I)
MENTION_BEFORE = re.compile(r"\b(?:monitor(?:ing)? for|evaluat(?:e|ing) for|to assess|monitoring of|to monitor)\s+(?:[\w'-]+\s+){0,3}$", re.I)
EARLIER_HOLD = re.compile(r"\bprior to (?:its |the )?(?:termination|withdrawal)\b.*\bhold\b", re.I)
BUSINESS_STRATEGY = re.compile(r"\bstrategic business (?:decision|reasons?)s?\b", re.I)
GENERIC_STATUS = re.compile(
    r"(?:n\s*/\s*a|none|unknown|not applicable|not (?:specified|provided|available)|other|"
    r"(?:(?:the |this )?(?:study|trial) (?:has been |was |is )?)?"
    r"(?:temporarily )?(?:terminated(?: early| prematurely)?|prematurely terminated|suspended|"
    r"withdrawn(?: prior to participant enrol+ment)?|closed|stopped(?: early)?|cancelled|canceled|"
    r"on hold(?: per (?:the )?study team)?)(?:\s*\(paused\))?"
    r"(?:\s*(?:due to |by |per )?(?:a |the )?(?:sponsor|pi|investigator)(?:'s)?(?: decision| request)?)?|"
    r"(?:a |the )?(?:sponsor|pi|investigator)(?:'s)? (?:decision|request)|pi decided to not move forward with study)", re.I)
GENERIC_DENIAL = re.compile(
    r"[;,.]\s*(?:the (?:study |closure )?decision |(?:this |the )?(?:study )?termination )?"
    r"(?:was |is )?not (?:due to|related to|based on) (?:any )?(?:safety|efficacy)[\w', /-]*$", re.I)


def status_section(study):
    return study["protocolSection"]["statusModule"]


def stop_text(status):
    value = status.get("whyStopped")
    return value.strip() if isinstance(value, str) else ""


def attributed_match(match, normalized, label):
    prefix = CLAUSE_BOUNDARY.split(normalized[:match.start()])[-1]
    suffix = CLAUSE_BOUNDARY.split(normalized[match.end():])[0]
    return not (NEGATED_BEFORE.search(prefix) or NEGATED_AFTER.search(suffix)
                or (label in CLINICAL and (MENTION_BEFORE.search(prefix) or EARLIER_HOLD.search(prefix))))


def classify(reason):
    """Classify explicit attributed reasons, without interpreting clinical outcomes."""
    normalized = " ".join((reason or "").replace("’", "'").split())
    hits = []
    for label, matcher in MATCHERS.items():
        for match in matcher.finditer(normalized):
            if not attributed_match(match, normalized, label):
                continue
            if label == "sponsor_priority" and BUSINESS_STRATEGY.match(normalized, match.start()):
                continue
            hits.append(label)
            break
    if hits:
        return ("mixed" if len(hits) > 1 else hits[0]), hits
    generic = GENERIC_DENIAL.sub("", normalized.rstrip(".")).strip(" .:;-,")
    if not generic or GENERIC_STATUS.fullmatch(generic):
        return "no_reason", []
    return "unknown", []


def previous_status(nct, latest, archive):
    if not archive:
        return None
    if archive["study"]["protocolSection"]["identificationModule"]["nctId"] != nct:
        raise ValueError(f"Earlier version linked to the wrong protocol: {nct}")
    status = status_section(archive["study"])
    published = posted_date(status, "lastUpdatePost")
    if not published or published >= posted_date(latest, "lastUpdatePost"):
        return None
    status_changed = status.get("overallStatus") != latest.get("overallStatus")
    reason_changed = stop_text(status) != stop_text(latest)
    if not status_changed and not reason_changed:
        return None
    return {"id": nct, "status": status.get("overallStatus"), "version_date": published,
            "url": archive["source_url"], "version": archive["version"], "status_changed": status_changed,
            "reason_changed": reason_changed, "reason": stop_text(status)}


def stop_evidence(nct, protocol, *, archive=None, previous=None):
    from radar.editions.rank_candidates import STOPPED
    status = protocol["statusModule"]
    if protocol["identificationModule"]["nctId"] != nct or status.get("overallStatus") not in STOPPED:
        raise ValueError(f"Stopping evidence linked to the wrong protocol or status: {nct}")
    reason = stop_text(status)
    category, components = classify(reason)
    return {"id": nct, "status": status["overallStatus"], "reason": reason, "category": category,
            "components": components, "field": FIELD, "version_date": posted_date(status, "lastUpdatePost"),
            "url": archive["source_url"] if archive else f"https://clinicaltrials.gov/study/{nct}?tab=history",
            "version": archive["version"] if archive else None, "previous": previous_status(nct, status, previous)}


def file_sha(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def current_studies(snapshot):
    studies = {}
    for filename in ("clinicaltrials.json.gz", "clinicaltrials_additional.json.gz"):
        path = snapshot / filename
        if path.is_file():
            data = load_json(path)
            for study in data["studies"]:
                nct = study["protocolSection"]["identificationModule"]["nctId"]
                studies.setdefault(nct, study)
    return studies


def audit_population(snapshot):
    from radar.editions.rank_candidates import STOPPED, build
    manifest = load_json(snapshot / "manifest.json")
    window = manifest["window"]["from"], manifest["window"]["through"]
    versions = load_issue_versions(snapshot, window[1])
    original = current_studies(snapshot)
    versions = {nct: version for nct, version in versions.items() if nct in original}
    _, counts, rows, _ = build(snapshot, window=window, issue_versions=versions)
    stopping_programs = [row for row in rows if row["stops"]]
    stops = {}
    for row in stopping_programs:
        for stop in row["stops"]:
            nct = stop["id"]
            archived = versions.get(nct)
            study = archived["study"] if archived else original[nct]
            if not version_available(study, window[1]):
                raise ValueError(f"Unconfirmed version in stopping queue: {nct}")
            status = status_section(study)
            if status["overallStatus"] not in STOPPED or status["overallStatus"] != stop["status"]:
                raise ValueError(f"Inconsistent status in stopping queue: {nct}")
            stops[nct] = {
                "nct": nct,
                "status": status["overallStatus"],
                "why_stopped": stop_text(status),
                "version_posted": posted_date(status, "lastUpdatePost"),
            }
    source = {
        "snapshot": snapshot.relative_to(ROOT).as_posix(),
        "window": list(window),
        "files": {name: entry["sha256"] for name, entry in manifest["files"].items()
                  if isinstance(entry, dict) and "sha256" in entry},
        "queue_programs": len(stopping_programs),
        "queue_nct": len(stops),
        "unavailable_versions_all_requests": counts["version_unavailable"],
    }
    return source, stops


def order(nct):
    return hashlib.sha256(f"{SALT}{nct}".encode()).hexdigest()


def sample(month, september):
    september_ids = set(september)
    sorted_month = sorted(set(month) - september_ids, key=order)
    regular = sorted_month[:MONTHLY_RANDOM_N]
    enriched = [nct for nct in sorted_month[MONTHLY_RANDOM_N:]
                if HIGH_CONSEQUENCE_TERMS.search(month[nct]["why_stopped"])][:MONTHLY_ENRICHED_N]
    heldout_month = set(regular) | set(enriched)
    blind = [september[nct] if nct in september else month[nct]
             for nct in sorted(september_ids | heldout_month, key=order)]
    split = {
        "september_census": sorted(september_ids),
        "november_random": sorted(regular),
        "november_text_enriched": sorted(enriched),
        "november_shared_nct_excluded_from_development": sorted(set(month) & september_ids),
        "november_development": sorted(set(month) - september_ids - heldout_month),
    }
    return blind, split


def freeze(destination):
    from radar.editions.rank_candidates import DEFAULT_DATA, RULESET
    packet_file = destination / "blind_packet.json"
    manifest_file = destination / "selection_manifest.json"
    if packet_file.exists() or manifest_file.exists():
        raise FileExistsError("The stopping-reason assessment is already frozen.")
    month_source, month = audit_population(DEFAULT_DATA)
    september_source, september = audit_population(SEPTEMBER)
    blind, split = sample(month, september)
    save_json(packet_file, {"field": FIELD, "rows": blind})
    save_json(manifest_file, {
        "selection_version": 1,
        "ranking_ruleset": RULESET,
        "salt": SALT,
        "source": {"november": month_source, "september": september_source},
        "high_consequence_sampling_terms": HIGH_CONSEQUENCE_TERMS.pattern,
        "blind_packet_sha256": file_sha(packet_file),
        "split": split,
    })
    for subset, ids in split.items():
        print(f"{subset}: {len(ids)}")


def read_reviewer(path, expected_ids):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if reader.fieldnames != ["nct", "decision", "evidence"]:
            raise ValueError("Expected nct, decision, evidence columns.")
        rows = {}
        for row in reader:
            nct = row["nct"]
            if nct in rows or row["decision"] not in LABELS or not str(row["evidence"] or "").strip() or None in row:
                raise ValueError(f"Duplicate, empty or invalid annotation: {nct}")
            rows[nct] = row
    if rows.keys() != expected_ids:
        raise ValueError(f"Review IDs differ: missing={sorted(expected_ids - rows.keys())}; extra={sorted(rows.keys() - expected_ids)}")
    return rows


def agreement(items):
    confusion = {reference: Counter() for reference in LABELS}
    by_category = {}
    for item in items:
        confusion[item["reference"]][item["rule"]] += 1
    for label in LABELS:
        correct = confusion[label][label]
        predicted = sum(row[label] for row in confusion.values())
        reference = sum(confusion[label].values())
        by_category[label] = {"correct": correct, "predicted": predicted, "reference": reference}
    return {"n": len(items), "agree": sum(item["reference"] == item["rule"] for item in items),
            "metrics": by_category, "confusion": {key: dict(value) for key, value in confusion.items() if value}}


def audit(directory, reviewer_path):
    packet_path = directory / "blind_packet.json"
    manifest = load_json(directory / "selection_manifest.json")
    if file_sha(packet_path) != manifest["blind_packet_sha256"]:
        raise ValueError("The blinded packet does not match the freeze checksum.")
    packet = load_json(packet_path)["rows"]
    references = read_reviewer(reviewer_path, {row["nct"] for row in packet})
    split = {nct: subset for subset in SUBSETS for nct in manifest["split"][subset]}
    if split.keys() != references.keys() or sum(len(manifest["split"][subset]) for subset in SUBSETS) != len(split):
        raise ValueError("The blinded subset assignments overlap or omit rows.")
    items = []
    for row in packet:
        nct = row["nct"]
        rule, components = classify(row["why_stopped"])
        items.append({"nct": nct, "subset": split[nct], "reference": references[nct]["decision"], "rule": rule,
                      "components": components, "reference_evidence": references[nct]["evidence"], **row})
    report = {
        "rule_version": RULE_VERSION,
        "field": FIELD,
        "blind_packet_sha256": manifest["blind_packet_sha256"],
        "independent_review_sha256": file_sha(reviewer_path),
        "overall": agreement(items),
        "subsets": {subset: agreement([row for row in items if row["subset"] == subset]) for subset in SUBSETS},
        "disagreements": [row for row in items if row["reference"] != row["rule"]],
    }
    save_json(directory / "metrics.json", report)
    for subset, metrics in report["subsets"].items():
        print(f'{subset}: {metrics["agree"]}/{metrics["n"]}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("freeze", "audit"))
    parser.add_argument("--reports", type=Path, default=AUDIT)
    parser.add_argument("--reader", type=Path)
    args = parser.parse_args()
    if args.action == "freeze":
        freeze(args.reports)
    else:
        audit(args.reports, args.reader or args.reports / "reader.tsv")


if __name__ == "__main__":
    main()

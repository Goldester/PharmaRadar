"""Bounded therapeutic alternatives, never an approval or a financial input."""
import re
from urllib.parse import urlencode
from .competitors import load_grls
from .discovery import extract_trial, plain, phrase
from .sources import SourceError, Snapshot

SCHEMA = "pharmaradar.commercial.therapeutic_alternatives.v1"
ERRORS = (SourceError, OSError, ValueError, KeyError, TypeError)
DRUGS = {"DRUG", "BIOLOGICAL"}
# Manually indexed dated recommendations; not a current rubricator crawl.
# The descriptions are paraphrases of the specified sections.
GUIDELINES = {
    "atopic dermatitis": {
        "aliases": ["атопический дерматит", "atopic dermatitis (ad)"],
        "url": "https://base.garant.ru/410443713/",
        "edition": "2024-06-27", "section": "Systemic therapy",
        "mirror_url": "https://dpoaps.ru/klinicheskie-rekomendacii/atopicheskiy-dermatit-265-3.html",
        "rows": [
            ("Abrocitinib", "Аброцитиниб"),
            ("Baricitinib", "Барицитиниб"),
            ("Upadacitinib", "Упадацитиниб"),
            ("Dupilumab", "Дупилумаб"),
            ("Ciclosporin", "Циклоспорин"),
        ],
        "eligibility": "Systemic treatment of moderate/severe AD; verify age, previous therapy, contraindications and drug-specific restrictions.",
    },
    "pulmonary arterial hypertension": {
        "aliases": ["легочная артериальная гипертензия", "pah"],
        "url": "https://base.garant.ru/410482488/",
        "edition": "2024", "section": "PAH-specific therapy",
        "mirror_url": "https://www.consultant.ru/document/cons_doc_LAW_487578/",
        "rows": [("Selexipag", "Селексипаг"), ("Macitentan", "Мацитентан"),
                 ("Bosentan", "Бозентан")],
        "eligibility": "Adult PAH-specific therapy; verify etiology, risk class, previous combination therapy and contraindications. Not interchangeable regimens.",
    },
    "chronic hepatitis b": {
        "aliases": ["hepatitis b, chronic", "chronic hepatitis b virus infection", "hepatitis b chronic infection", "hepatitis b chronic", "хронический вирусный гепатит в"],
        "url": "https://base.garant.ru/411274117/",
        "edition": "2024", "section": "3.3 Antiviral therapy",
        "mirror_url": "https://base.garant.ru/411274117/",
        "rows": [("Entecavir", "Энтекавир"), ("Tenofovir", "Тенофовир")],
        "eligibility": "Standard nucleos(t)ide analog therapy for selected chronic HBV; review cirrhosis, HBV DNA, HBsAg, renal function and previous therapy. Background therapy is not a substitute for functional-cure treatment.",
    },
    "obesity": {
        "aliases": ["ожирение"],
        "url": "https://base.garant.ru/411204757/",
        "edition": "2024", "section": "3.1.2 Medication therapy",
        "mirror_url": "https://sudact.ru/law/klinicheskie-rekomendatsii-ozhirenie-odobreny-minzdravom-rossii/klinicheskie-rekomendatsii_1/3/3.1-konservativnoe-lechenie_1/3.1.2_1/",
        "rows": [
            ("Semaglutide", "Семаглутид"), ("Liraglutide", "Лираглутид"),
            ("Orlistat", "Орлистат"), ("Sibutramine", "Сибутрамин"),
            ("Sibutramine + metformin", "Метформин+Сибутрамин"),
        ],
        "eligibility": "Obesity pharmacotherapy; verify BMI, comorbidities, prior lifestyle intervention, contraindications and drug-specific restrictions.",
    },
}


# Drug-specific context indexed from the cited sections, not label assertions.
OPTION_NOTES = {
    "Abrocitinib": "JAK inhibitor: screen infection, cardiovascular, malignancy and thromboembolic risk; review age and prior treatment.",
    "Baricitinib": "JAK inhibitor: baseline and ongoing safety monitoring; confirm age and previous therapy.",
    "Upadacitinib": "JAK inhibitor: baseline and ongoing safety monitoring; confirm age and previous therapy.",
    "Ciclosporin": "Systemic therapy; renal/hepatic function and blood pressure require review.",
    "Semaglutide": "BMI ≥30 or ≥27 with risk factors/comorbidity; adjunct to lifestyle; exclude product-specific contraindications.",
    "Liraglutide": "Check BMI and cardiovascular/metabolic risk, prior lifestyle intervention and contraindications.",
    "Orlistat": "BMI ≥30 or ≥27 with risk factors/comorbidity; review contraindications.",
    "Sibutramine": "Review cardiovascular contraindications and blood pressure before assessing cohort fit.",
    "Sibutramine + metformin": "Different strata: alimentary obesity BMI >30; BMI ≥27 with type 2 diabetes and dyslipidemia; or BMI ≥30 with prediabetes and additional risk factors after lifestyle intervention. Do not merge strata or presume the diabetes stratum applies.",
}


def key(value):
    return " ".join(str(value or "").casefold().replace("ё", "е").split())


def _name(value):
    return key(re.sub(r"^(?:Drug|Biological|Other|Behavioral|Procedure|Dietary Supplement):\s*",
                      "", str(value or ""), flags=re.I))


def _placebo(name):
    return bool(re.fullmatch(r"(?:(?:matching|matched|oral|injectable)\s+)?placebo(?:\s+(?:control|matching))?", key(name)))


def _age(value):
    m = re.fullmatch(r"(\d+) (Years?|Months?|Weeks?|Days?)", str(value or ""), re.I)
    return (int(m[1]), m[2].lower().rstrip("s")) if m else None


def _history_fragments(cohort):
    text = cohort.get("eligibility")
    if not isinstance(text, str):
        return None
    section = None
    result = []
    for raw in text.splitlines():
        line = raw.strip()
        if re.search(r"(?i)\binclusion criteria\b", line):
            section = "inclusion"
        elif re.search(r"(?i)\bexclusion criteria\b", line):
            section = "exclusion"
        if (re.search(r"(?i)\b(?:prior|previous\w*|history of|na[iï]ve|experienced|"
                      r"inadequate response|non[- ]?respond\w*|failed|refractory|progress\w*)\b", line)
                and re.search(r"(?i)\b(?:therap\w*|treat\w*|medicat\w*|drug\w*|"
                              r"steroid\w*|inhibitor\w*|chemotherap\w*|biologic\w*|diet\w*)\b", line)):
            result.append({"section": section, "fragment": line})
    return result


def restrictions(cohort):
    return {**{k: cohort.get(k) for k in ("age_min", "age_max", "sex", "healthy_volunteers", "eligibility", "cohort_context")},
            "prior_treatment_fragments": _history_fragments(cohort)}


def target_arm_context(cohort, terms):
    names = {_name(t) for t in terms}
    labels = set()
    for intervention in cohort.get("interventions") or []:
        if {_name(intervention.get("name")), *[_name(n) for n in intervention.get("otherNames") or []]} & names:
            names.add(_name(intervention.get("name")))
            labels.update(intervention.get("armGroupLabels") or [])
    arms = []
    for arm in cohort.get("arms") or []:
        if arm.get("label") not in labels and not names.intersection(
                {_name(n) for n in arm.get("interventionNames") or []}):
            continue
        # This is literal label evidence, not a claim about all patients or the protocol.
        label = arm.get("label") or ""
        exposure = []
        for name in sorted(names):
            if not name:
                continue
            for match in re.finditer(r"(?i)(?:\b" + re.escape(name) +
                    r"[- ]+(?:na[iï]ve|experienced)\b|\b(?:na[iï]ve|experienced)[- ]+" +
                    re.escape(name) + r"\b)", label):
                if match.group() not in exposure:
                    exposure.append(match.group())
        arms.append({"label": arm.get("label"), "type": arm.get("type"),
                     "description": arm.get("description"),
                     "prior_exposure_label_fragments": exposure or None})
    return {"status": "arm_specific_review_required" if len(arms) > 1 or cohort.get("healthy_volunteers")
            else ("single_target_arm_pending" if arms else "target_arm_unconfirmed"),
            "target_arms": arms,
            "warning": "Protocol eligibility may combine distinct populations. Select a target patient subgroup before comparative conclusions."}


def select_related_ncts(cards, indication, anchor_nct, target_terms):
    """Prefer related completed studies with another medicinal intervention.
    Only exact registry-matched drugs and the exact selected condition are eligible.
    """
    terms = {_name(t) for t in target_terms}
    ranked = []
    for card in cards:
        nct = card.get("nct")
        if nct == anchor_nct or not isinstance(nct, str) or not re.fullmatch(r"NCT[0-9]{8}", nct):
            continue
        if key(indication) not in {key(x) for x in card.get("conditions") or []}:
            continue
        drugs = {_name(i.get("name")) for i in card.get("interventions") or []
                 if i.get("type") in DRUGS and i.get("name")}
        if not drugs.intersection(terms):
            continue
        other = {d for d in drugs - terms if not _placebo(d)}
        ranked.append((bool(other), card.get("overall_status") == "COMPLETED",
                       card.get("last_update") or "", nct))
    return list(dict.fromkeys(x[-1] for x in sorted(ranked, reverse=True)))[:2]


def cohort_fit(anchor, other):
    reasons = []
    for a, b in ((anchor, other), (other, anchor)):
        lo, hi = _age(a.get("age_min")), _age(b.get("age_max"))
        if lo and hi and lo[1] == hi[1] and lo[0] > hi[0]:
            reasons.append("Disjoint explicit age bounds")
    if {anchor.get("sex"), other.get("sex")} == {"MALE", "FEMALE"}:
        reasons.append("Disjoint explicit sex restrictions")
    if reasons:
        return "incompatible", sorted(set(reasons))
    for kind in ("line", "stage", "extent", "hormone_sensitivity", "biomarker", "setting", "course"):
        def values(c):
            result = {x["value"].replace(" ", "-") for x in c.get("cohort_context") or []
                      if x.get("kind") == kind and x.get("value")}
            aliases = {"1st-line":"first-line", "2nd-line":"second-line",
                       "3rd-line":"third-line", "4th-line":"fourth-line"}
            return {aliases.get(x, x) for x in result}
        a, b = values(anchor), values(other)
        if a and b and not a.intersection(b):
            reasons.append("Different literal " + kind + " signals; review inclusion and prior therapy")
    # Positive versus exclusion signals must be literal; ambiguity is not an exclusion.
    def diabetes_signal(c):
        text = c.get("eligibility") or ""
        if re.search(r"(?im)^\s*(?:[*\-]\s*)?(?:have|having|diagnosed with) diabetes mellitus[. \t]*$", text):
            # A bare "Have diabetes mellitus" inside Exclusion Criteria is not inclusion.
            match = re.search(r"(?im)^\s*(?:[*\-]\s*)?(?:have|having|diagnosed with) diabetes mellitus[. \t]*$", text)
            preceding = text[:match.start()].casefold()
            inc, exc = preceding.rfind("inclusion criteria"), preceding.rfind("exclusion criteria")
            if inc > exc:
                return "required"
            if exc > inc:
                return "excluded"
        return None
    if {diabetes_signal(anchor), diabetes_signal(other)} == {"required", "excluded"}:
        reasons.append("Opposite explicit diabetes inclusion/exclusion signals; review")
    if anchor.get("healthy_volunteers") is True or other.get("healthy_volunteers") is True:
        reasons.append("Study accepts healthy volunteers; separate patient and control populations")
    return ("possible_conflict" if reasons else "unconfirmed", reasons or [
        "Review severity, prior treatment/response, treatment line, biomarkers, exclusions and arm-specific eligibility"])


def evidence_row(name, role, indication, anchor, other, basis, source, url,
                 date=None, identifier=None, ru_inn=None, nct=None):
    fit, reasons = cohort_fit(anchor, other)
    return {"name": name, "identifier": identifier, "ru_inn": ru_inn, "role": role,
            "indication": indication, "review_status": "pending",
            "applicability": fit, "applicability_reasons": reasons,
            "usable_in_model": False, "evidence": [{
                "nct": nct, "url": url, "source_date": date,
                "event_date": None, "publication_date": None,
                "guideline_edition": date if nct is None else None,
                "registry_update_date": date if nct is not None else None,
                "retrieved_at": (source or {}).get("retrieved_at"),
                "source": source, "basis": basis, "cohort_restrictions": restrictions(other),
                "applicability": fit, "applicability_reasons": reasons,
            }]}


def _nonpatient_control(arm, indication):
    # A registry ACTIVE_COMPARATOR can be a healthy/non-disease control.
    # Use the group label, not an unqualified mention in an arm description.
    label = key(arm.get("label")).replace("-", " ")
    condition = key(indication).replace("-", " ")
    return bool(re.search(r"\b(?:healthy|non disease|non patient|non ad)\s+(?:control|participant|volunteer|subject)", label)
                or (condition and re.search(r"\b(?:non|without)\s+" + re.escape(condition) + r"\b", label)))


def protocol_candidates(anchor, cohort, indication, target_terms, *, peer=False):
    """Use explicit arm membership and type; never infer from shared indication."""
    target = {_name(t) for t in target_terms}
    interventions = [x for x in cohort.get("interventions") or [] if x.get("name")]
    arms = [x for x in cohort.get("arms") or [] if x.get("label")]
    members = {}
    for arm in arms:
        members[arm["label"]] = {_name(n) for n in arm.get("interventionNames") or []}
    # Both CT.gov representations of the relationship are retained.
    for iv in interventions:
        for label in iv.get("armGroupLabels") or []:
            if label in members:
                members[label].add(_name(iv["name"]))
    # An explicit otherNames alias is sufficient to exclude the target, not to
    # assert identity of any other molecule or combine regimens.
    for iv in interventions:
        if {_name(iv["name"]), *[_name(n) for n in iv.get("otherNames") or []]} & target:
            target.add(_name(iv["name"]))
    target_arms = {a["label"] for a in arms if members[a["label"]] & target}
    experimental_target = {a["label"] for a in arms
                           if a.get("type") == "EXPERIMENTAL" and a["label"] in target_arms}
    # Related trials containing the target in a treatment arm can supply a
    # direct comparator role; other protocols supply candidates only.
    peer = peer and not experimental_target
    output = []
    for iv in interventions:
        name = iv["name"]
        k = _name(name)
        if k in target:
            continue
        linked = [a for a in arms if k in members[a["label"]]]
        placebo = _placebo(name) or (bool(linked) and all(a.get("type") == "PLACEBO_COMPARATOR" for a in linked)
                    and all(members[a["label"]] == {k} for a in linked)
                    and ("placebo" in k or "vehicle" in k))
        if iv.get("type") not in DRUGS and not placebo:
            continue
        control_only = bool(linked) and all(_nonpatient_control(a, indication) for a in linked)
        if control_only:
            role = "cointervention_unverified"
        elif placebo:
            role = "placebo"
        elif peer:
            # Peer active arms are not head-to-head comparators to our target.
            role = "cointervention_unverified"
        elif experimental_target and linked and any(
                a["label"] in experimental_target for a in linked) and any(
                a["label"] not in target_arms and not _nonpatient_control(a, indication) and a.get("type") in
                {"ACTIVE_COMPARATOR", "PLACEBO_COMPARATOR", "NO_INTERVENTION"}
                for a in linked):
            role = "background_therapy"
        elif experimental_target and linked and all(
                a.get("type") == "ACTIVE_COMPARATOR" and a["label"] not in target_arms
                and not _nonpatient_control(a, indication)
                for a in linked):
            role = "active_trial_comparator"
        else:
            role = "cointervention_unverified"
        if peer and not placebo and not control_only:
            # Only a sole medicinal intervention in a peer experimental/active arm.
            # Multidrug regimens need separate review.
            role = "potential_market_alternative" if any(
                a.get("type") in {"EXPERIMENTAL", "ACTIVE_COMPARATOR"}
                and not _nonpatient_control(a, indication)
                and members[a["label"]] == {k} for a in linked
            ) else "cointervention_unverified"
        basis = {"intervention": iv, "linked_arms": linked,
                 "target_experimental_arms": sorted(experimental_target),
                 "classification": role, "nonpatient_control_only": control_only,
                 "warning": "Protocol role only; no efficacy, superiority or therapeutic substitution established."}
        row = evidence_row(name, role, indication, anchor, cohort, basis,
            cohort.get("source"), "https://clinicaltrials.gov/study/" + cohort["nct"],
            cohort.get("last_update"), nct=cohort["nct"])
        if control_only:
            row["applicability"] = "incompatible"
            row["applicability_reasons"] = ["Explicit nonpatient control arm; not a therapeutic alternative for the selected indication"]
            row["evidence"][0]["applicability"] = row["applicability"]
            row["evidence"][0]["applicability_reasons"] = row["applicability_reasons"]
        output.append(row)
    return output


def merge_rows(rows):
    merged = {}
    for row in rows:
        k = (key(row["name"]), row["role"])
        if k not in merged:
            merged[k] = row
            continue
        old = merged[k]
        for item in row["evidence"]:
            if item not in old["evidence"]:
                old["evidence"].append(item)
        statuses = {e["applicability"] for e in old["evidence"]}
        old["applicability"] = next(iter(statuses)) if len(statuses) == 1 else "mixed_evidence"
        old["applicability_reasons"] = sorted({x for e in old["evidence"] for x in e["applicability_reasons"]})
        if old["ru_inn"] is None:
            old["ru_inn"] = row["ru_inn"]
    return list(merged.values())


def _peer_search(client, cohort, indication, target_terms, page_size, seen, intervention=None):
    params = {"query.cond": indication, "filter.overallStatus": "COMPLETED",
              "pageSize": page_size, "format": "json"}
    if intervention:
        params["query.intr"] = intervention
    url = "https://clinicaltrials.gov/api/v2/studies?" + urlencode(params)
    query = {"source": "condition_protocol_search" if intervention is None else "focused_protocol_search",
             "query": intervention, "query_url": url}
    try:
        if not hasattr(client, "get"):
            raise SourceError("Condition search not supported by this client")
        snap = client.get(url)
        studies = snap.payload.get("studies")
        if not isinstance(studies, list):
            raise ValueError("Missing studies list")
        found, rejected, duplicates = [], 0, 0
        for study in studies[:page_size]:
            try:
                nct = (study.get("protocolSection") or {}).get("identificationModule", {}).get("nctId")
                if not isinstance(nct, str) or not re.fullmatch(r"NCT[0-9]{8}", nct):
                    raise ValueError("Invalid NCT")
                if nct in seen:
                    duplicates += 1
                    continue
                other = extract_trial(Snapshot(snap.url, snap.retrieved_at, snap.sha256, study), nct)
                if key(indication) not in {key(x) for x in other.get("conditions") or []}:
                    rejected += 1
                    continue
                if intervention and key(intervention) not in {
                        key(x.get("name")) for x in other.get("interventions") or []}:
                    rejected += 1
                    continue
                seen.add(nct)
                found.extend(protocol_candidates(cohort, other, indication, target_terms, peer=True))
            except (ValueError, KeyError, TypeError, AttributeError):
                rejected += 1
        return found, {**query, "status": "ok" if found else ("unconfirmed_match" if rejected else "no_results"),
                       "receipt": snap.reference(), "error": None, "scanned": min(len(studies), page_size),
                       "unconfirmed_records": rejected, "duplicate_ncts": duplicates,
                       "next_page": bool(snap.payload.get("nextPageToken"))}
    except ERRORS as exc:
        return [], {**query, "status": "error", "receipt": None, "error": str(exc)}


def _result_evidence(client, cohort):
    # The published results section and NCT-linked papers are review evidence,
    # never a numerical efficacy comparison or an automatic arm crosswalk.
    nct = cohort["nct"]
    sources, papers = [], []
    try:
        snap = client.trial(nct)
        if snap.reference() != cohort.get("source"):
            raise ValueError("Anchor result receipt differs from cohort receipt")
        result = snap.payload.get("resultsSection")
        posted = snap.payload.get("hasResults")
        if isinstance(result, dict) and result:
            endpoints = (result.get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []
            details = {"outcome_titles": [x.get("title") for x in endpoints[:10]],
                       "outcome_count": len(endpoints),
                       "result_groups": (result.get("participantFlowModule") or {}).get("groups")}
            status = "ok"
        else:
            details = None
            status = "no_results" if posted is False else "unconfirmed_match"
        sources.append({"source": "anchor_registry_results", "status": status, "receipt": snap.reference(),
                        "error": None, "details": details})
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        sources.append({"source": "anchor_registry_results", "status": "error", "receipt": None,
                        "error": str(exc), "details": None})
    query = phrase(nct) + " AND (trial OR randomized OR efficacy OR safety OR results)"
    try:
        snap = client.literature(query, 10)
        articles = (snap.payload.get("resultList") or {}).get("result")
        if not isinstance(articles, list):
            raise ValueError("Missing literature result list")
        seen = set()
        for article in articles:
            title, abstract = plain(article.get("title")), plain(article.get("abstractText"))
            match = re.search(r"\b" + re.escape(nct) + r"\b", title + " " + abstract, re.I)
            article_id, source = article.get("id"), article.get("source")
            if not match or not article_id or not source or (source, article_id) in seen:
                continue
            seen.add((source, article_id))
            papers.append({"title": title, "pmid": article.get("pmid"), "doi": article.get("doi"),
                "url": "https://europepmc.org/article/" + source + "/" + article_id,
                "publication_date": article.get("firstPublicationDate") or article.get("pubYear"),
                "event_date": None, "source": snap.reference(),
                "basis": "Exact NCT in title or abstract; results and population require review",
                "status": "candidate", "usable_in_model": False})
        sources.append({"source": "nct_results_literature", "status": "ok" if papers else
                        ("unconfirmed_match" if articles else "no_results"),
                        "query": query, "receipt": snap.reference(), "error": None})
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        sources.append({"source": "nct_results_literature", "status": "error",
                        "query": query, "receipt": None, "error": str(exc)})
    return sources, papers


def search_alternatives(client, cohort, indication, target_terms, *, grls_loader=load_grls,
                        page_size=10, related_ncts=()):
    if not 1 <= page_size <= 10:
        raise ValueError("Alternative search page size must be 1..10")
    related_ncts = list(dict.fromkeys(n for n in related_ncts if isinstance(n, str)
                                     and re.fullmatch(r"NCT[0-9]{8}", n) and n != cohort["nct"]))[:2]
    rows, sources = [], []
    scope = {"indication": indication, "anchor_nct": cohort["nct"],
             "target_cohort": restrictions(cohort), "target_arm_context": target_arm_context(cohort, target_terms),
             "peer_page_size": page_size,
             "related_ncts": related_ncts}
    if key(indication) not in {key(x) for x in cohort.get("conditions") or []}:
        return {"schema": SCHEMA, "scope": scope, "status": "unconfirmed_scope",
                "candidates": [], "sources": [], "review_status": "pending"}
    anchor_rows = protocol_candidates(cohort, cohort, indication, target_terms)
    rows.extend(anchor_rows)
    sources.append({"source": "anchor_protocol", "status": "ok" if anchor_rows else "no_results",
                    "receipt": cohort.get("source"), "error": None})
    seen = {cohort["nct"]}
    found, receipt = _peer_search(client, cohort, indication, target_terms, page_size, seen)
    rows.extend(found)
    sources.append(receipt)
    guideline = next((g for name,g in GUIDELINES.items()
                      if key(indication) in {name, *g["aliases"]}), None)
    if guideline is None:
        sources.append({"source": "russian_guideline_index", "status": "not_covered",
                        "receipt": None, "error": None})
    else:
        target = {key(t) for t in target_terms}
        for name, inn in guideline["rows"]:
            if key(name) in target or key(inn) in target:
                continue
            source = {"url": guideline["url"], "mirror_url": guideline["mirror_url"], "edition": guideline["edition"],
                      "index_verified_date": "2026-12-03" if guideline["url"] in {"https://base.garant.ru/410482488/", "https://base.garant.ru/411274117/"} else "2026-12-02", "retrieved_at": None, "sha256": None}
            notes = guideline["eligibility"] + " " + OPTION_NOTES.get(name, "")
            rows.append(evidence_row(name, "guideline_option", indication, cohort,
                {"eligibility": notes},
                {"section": guideline["section"], "paraphrase": notes,
                 "named_option": name, "index_type": "manual_dated_index"},
                source, guideline["url"], guideline["edition"], ru_inn=inn))
        sources.append({"source": "russian_guideline_index", "status": "ok",
                        "receipt": {"url": guideline["url"], "edition": guideline["edition"],
                                    "index_verified_date": "2026-12-02"}, "error": None})
    for nct in related_ncts:
        if nct in seen:
            continue
        try:
            snap = client.trial(nct)
            other = extract_trial(snap, nct)
            if key(indication) not in {key(x) for x in other.get("conditions") or []}:
                sources.append({"source": "related_target_protocol", "query": nct, "status": "unconfirmed_match",
                                "receipt": snap.reference(), "error": None})
                continue
            found = protocol_candidates(cohort, other, indication, target_terms, peer=True)
            rows.extend(found)
            seen.add(nct)
            sources.append({"source": "related_target_protocol", "query": nct,
                            "status": "ok" if found else "no_results", "receipt": snap.reference(), "error": None})
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            sources.append({"source": "related_target_protocol", "query": nct, "status": "error",
                            "receipt": None, "error": str(exc)})
    if guideline:
        target = {key(t) for t in target_terms}
        for name, inn in [(n, i) for n, i in guideline["rows"] if key(n) not in target and key(i) not in target][:2]:
            found, receipt = _peer_search(client, cohort, indication, target_terms, page_size, seen, name)
            rows.extend(found)
            sources.append(receipt)
    result_sources, papers = _result_evidence(client, cohort)
    sources.extend(result_sources)
    rows = merge_rows(rows)
    # Share exact-name curated INN hints across roles, not inferred aliases or salts.
    curated = {key(r["name"]): r["ru_inn"] for r in rows if r.get("ru_inn")}
    for row in rows:
        row["identity_group_key"] = key(row["name"])
        row["ru_inn"] = row["ru_inn"] or curated.get(key(row["name"]))
    # Only curated RU names are checked; no transliteration treated as identity.
    registrations = {}
    for row in rows:
        inn = row["ru_inn"]
        if not inn:
            row["russian_registration"] = {"status": "not_checked", "products": None, "source": None, "error": None, "authorized_indication": None}
            continue
        if inn not in registrations:
            try:
                report = grls_loader(inn)
                products = report["products"]
                available = report.get("status") in {"snapshot_parsed", "exact_inn_matches"} or (
                    report.get("status") is None and bool(report.get("as_of")))
                registrations[inn] = {"status": "exact_inn_matches" if products else
                    "no_results_in_snapshot" if available else report.get("status", "source_unavailable"),
                    "products": products, "source": {k: report.get(k) for k in ("as_of", "source_url", "sha256")},
                    "error": None, "authorized_indication": None}
            except ERRORS as exc:
                registrations[inn] = {"status": "error", "products": None,
                                      "source": None, "error": str(exc), "authorized_indication": None}
        row["russian_registration"] = registrations[inn]
    for row in rows:
        products = row["russian_registration"].get("products")
        row["registration_identifiers"] = sorted({x["registration"] for x in products
                                                 if x.get("registration")}) if products is not None else None
    sources.extend({"source": "GRLS", "query": inn, "status": data["status"],
                    "receipt": data["source"], "error": data["error"]} for inn,data in registrations.items())
    return {"schema": SCHEMA, "scope": scope, "status": "preliminary",
            "candidates": rows, "sources": sources, "result_publications": papers, "review_status": "pending",
            "limitations": ["First page of completed protocols, up to two related target NCTs and two focused name queries; no complete market census.",
                "Guidelines: manually indexed 2024 editions (AD, obesity, PAH and chronic HBV) only; current revisions not checked automatically.",
                "Protocol arms do not establish comparable outcomes; registry result headers and NCT-linked literature are not synthesized.",
                "Exact INN registration does not verify indication, cohort, current supply, or price.",
                "All applicability and model inputs require human review."]}

"""Extract trial context and propose evidence, never silently certify it."""
import hashlib
from html.parser import HTMLParser
import re

from radar.evidence.indication_context import extract_indication_context

from .sources import SourceError, source_failure_kind
from .evidence_triage import focused_plan, RUSSIAN_SIGNALS, triage


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {"p", "br", "div", "h2", "h3"}:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"p", "div", "h2", "h3"}:
            self.parts.append(" ")


def plain(value):
    parser = PlainText()
    parser.feed(value or "")
    return " ".join("".join(parser.parts).split())


def extract_trial(snapshot, nct):
    protocol = snapshot.payload.get("protocolSection")
    if not isinstance(protocol, dict):
        raise ValueError("ClinicalTrials.gov response has no protocolSection")
    identity = protocol.get("identificationModule") or {}
    if identity.get("nctId") != nct.upper():
        raise ValueError("NCT mismatch")
    eligibility = protocol.get("eligibilityModule") or {}
    conditions = protocol.get("conditionsModule") or {}
    design = protocol.get("designModule") or {}
    status = protocol.get("statusModule") or {}
    arms = protocol.get("armsInterventionsModule") or {}
    cohort_context = extract_indication_context(protocol)
    return {
        "nct": identity["nctId"], "title": identity.get("briefTitle"),
        "conditions": conditions.get("conditions", []),
        "keywords": conditions.get("keywords", []),
        "mesh_conditions": snapshot.payload.get("derivedSection", {})
            .get("conditionBrowseModule", {}).get("meshes", []),
        "eligibility": eligibility.get("eligibilityCriteria"),
        "age_min": eligibility.get("minimumAge"),
        "age_max": eligibility.get("maximumAge"),
        "sex": eligibility.get("sex"),
        "healthy_volunteers": eligibility.get("healthyVolunteers"),
        "cohort_context": cohort_context,
        "phases": design.get("phases", []),
        "arms": arms.get("armGroups", []),
        "interventions": arms.get("interventions", []),
        "last_update": status.get("lastUpdatePostDateStruct", {}).get("date"),
        "source": snapshot.reference(),
        "scope_warning": (
            "Protocol criteria describe trial eligibility, not the Russian "
            "addressable population. Trial enrollment is not a proxy for market size."
        ),
    }


PARAMETERS = {
    "annual_incidence": "incidence OR newly diagnosed OR new cases",
    "prevalence": "prevalence OR population based OR registry",
    "eligible_fraction": "treatment pattern OR disease severity OR biomarker OR eligibility",
    "treatment_access": "access to treatment OR treatment coverage OR treated patients",
    "treatment_duration": "treatment duration OR persistence OR discontinuation",
}
RUSSIA = '(Russia OR "Russian Federation" OR Russian OR Россия OR РФ)'


def phrase(s):
    # Keep remote search grammar separate from raw protocol text.
    return '"' + re.sub(r'["\\\r\n]+', " ", s).strip() + '"'


CLINICAL_EVIDENCE_TERMS = (
    "clinical trial OR randomized OR phase OR efficacy OR safety OR "
    "endpoint OR outcome OR response OR survival OR remission OR symptom OR adverse event"
)


def plan(cohort, max_conditions=3, molecule_terms=None):
    conditions = list(dict.fromkeys(x.strip() for x in cohort["conditions"]
                                    if isinstance(x, str) and x.strip()))
    tasks = []
    terms = list(dict.fromkeys(
        value.strip() for value in (molecule_terms or [])
        if isinstance(value, str) and value.strip()
    ))
    if terms:
        molecule_query = " OR ".join(phrase(value) for value in terms)
        tasks.append({
            "parameter": "clinical_evidence",
            "condition": "molecule-specific clinical evidence",
            "query": f"({molecule_query}) AND ({CLINICAL_EVIDENCE_TERMS})",
            "geography_scope": "GLOBAL",
            "molecule_terms": terms,
        })
    tasks.extend(
        {"parameter": parameter, "condition": condition,
         "query": f"{phrase(condition)} AND {RUSSIA} AND ({query_terms})"}
        for condition in conditions[:max_conditions]
        for parameter, query_terms in PARAMETERS.items()
    )
    return tasks


# A lexical candidate finder, not a clinical/epidemiological parser.
NUMBER = re.compile(r"(?<![\w.%])[-−+]?((?:\d{1,3}(?:[ ,\u00a0]\d{3})+|\d+)(?:[.,]\d+)?)"
                    r"(?:\s*%|\s+per\s+[\d ,\u00a0]+|\s+(?:patients|participants|cases|people|persons|months?|weeks?|пациент(?:ов|а)?|случа(?:ев|я|й)|месяц(?:а|ев)?|недел(?:я|и|ь)))",
                    re.I)
RUS_TEXT = re.compile(r"\b(?:russia|russian federation|russian|росси\w*|рф)\b", re.I)
SIGNALS = {
    "clinical_evidence": r"randomi[sz]ed|clinical trial|phase\s*[123]|endpoint|outcome|response|survival|remission|symptom|adverse event|safety|efficacy|reduction|improv|increase|decrease|hazard ratio|inciden|treatment|placebo",
    "annual_incidence": r"incidence|new cases|newly diagnosed",
    "prevalence": r"prevalen|population",
    "eligible_fraction": r"biomarker|eligib|severity|stage|line of therapy|treatment pattern",
    "treatment_access": r"access|coverage|treated|receiv",
    "treatment_duration": r"duration|persistence|discontinu",
}


def candidates(article, task, snapshot):
    # Retain exact match + surrounding sentence. Do not infer denominator,
    # national coverage, time period, units or patient eligibility.
    abstract = plain(article.get("abstractText"))
    title = plain(article.get("title"))
    article_id = str(article.get("id") or article.get("pmid") or "")
    source = str(article.get("source") or "")
    if not article_id or not source:
        return []
    url = "https://europepmc.org/article/" + source + "/" + article_id
    output = []
    for sentence in re.split(r"(?<=[.!?])\s+", abstract):
        signal = SIGNALS[task["parameter"]]
        if task.get("focus_terms"):
            signal += "|" + RUSSIAN_SIGNALS[task["parameter"]]
        if task["parameter"] == "clinical_evidence" and task.get("molecule_terms"):
            signal += "|" + "|".join(re.escape(term) for term in task["molecule_terms"])
        if not re.search(signal, sentence, re.I):
            continue
        for match in NUMBER.finditer(sentence):
            key = "\0".join([source, article_id, task["parameter"], task["condition"],
                             sentence, str(match.start())])
            output.append({
                "id": hashlib.sha256(key.encode()).hexdigest(),
                "parameter": task["parameter"], "condition_query": task["condition"],
                "raw_value": match.group(), "quote": sentence,
                "article_title": title, "url": url, "doi": article.get("doi"),
                "pmid": article.get("pmid"), "publication_year": article.get("pubYear"),
                "license": article.get("license"), "query": task["query"],
                "russia_mentioned": bool(RUS_TEXT.search(sentence)),
                "source": snapshot.reference(),
                "status": "candidate", "usable_in_model": False,
                "population": None, "denominator": None, "period": None,
                "geography": None, "unit": None, "normalized_value": None,
                "reason": "Context, geography, denominator, time and cohort fit require validation.",
            })
    return output


def discover(client, nct, page_size=20, max_queries=10, molecule_terms=None, *,
             focus_condition=None, focus_aliases=()):
    if not 1 <= page_size <= 50:
        raise ValueError("page_size must be 1..50")
    if not 1 <= max_queries <= 16:
        raise ValueError("max_queries must be 1..16")
    cohort = extract_trial(client.trial(nct), nct)
    molecule_terms = list(molecule_terms or []) + [nct.upper()]
    tasks = plan(cohort, molecule_terms=molecule_terms)
    if focus_aliases and focus_condition is None:
        raise ValueError("Condition aliases require an explicit focus condition")
    if focus_condition is not None:
        tasks = [task for task in tasks if task["parameter"] == "clinical_evidence"]
        tasks.extend(focused_plan(cohort, focus_condition, focus_aliases))
    # Search molecule-specific clinical evidence first, then spread Russian
    # epidemiology/access tasks across parameters and conditions.
    tasks.sort(key=lambda t: (
        0 if t["parameter"] == "clinical_evidence" else 1,
        list(PARAMETERS).index(t["parameter"]) if t["parameter"] in PARAMETERS else -1,
    ))
    evidence, searches = {}, []
    for task in tasks[:max_queries]:
        try:
            snapshot = client.literature(task["query"], page_size)
            articles = snapshot.payload.get("resultList", {}).get("result", [])
            found = 0
            for article in articles:
                for item in candidates(article, task, snapshot):
                    evidence[item["id"]] = item
                    found += 1
            searches.append({**task, "status": "ok", "hit_count": snapshot.payload.get("hitCount"),
                             "source_outcome": "not_found_in_checked_search" if snapshot.payload.get("hitCount") == 0 and not articles else "response_received",
                             "articles_scanned": len(articles), "candidate_matches": found,
                             "source": snapshot.reference()})
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            searches.append({**task, "status": "error", "error": str(exc),
                             "source_outcome": source_failure_kind(exc)})
    result = {"schema": "pharmaradar.commercial.discovery.v1", "cohort": cohort,
            "searches": searches, "unsearched": tasks[max_queries:],
            "evidence_candidates": list(evidence.values()),
            "model_inputs": {name: None for name in PARAMETERS},
            "limitations": ["Molecule-specific clinical literature search is global and separate from Russian epidemiology searches.",
                            "Search is bounded to the first returned page per query.",
                            "Clinical-evidence candidates are not Russian market inputs.",
                            "No candidate is automatically certified as a market input.",
                            "No article full text is downloaded. Check source terms before reuse.",
                            "Trial enrollment is not a proxy for Russian market population."]}
    if focus_condition is not None:
        result["review_triage"] = triage(result, focus_condition, focus_aliases)
        result["limitations"].append("Focused epidemiology search is bounded to the explicitly selected registry condition and title/abstract terms; other relevant articles may be missed.")
    return result


MARKET_RESEARCH_TERMS = {
    "clinical_eligibility": ("eligible patients", "treatment eligibility", "severity", "biomarker",
                             "prevalence", "incidence", "newly diagnosed", "распространенность", "заболеваемость",
                             "критерии назначения", "тяжесть заболевания"),
    "access_and_share": ("treatment access", "treatment patterns", "prescribing", "reimbursement",
                         "drug utilization", "охват лечением", "назначение"),
    "regimen_and_exposure": ("dose", "dosage", "treatment duration", "persistence",
                            "дозирование", "длительность лечения"),
    "prices_and_costs": ("drug price", "procurement", "cost effectiveness", "budget impact",
                        "treatment costs", "стоимость лечения", "закупки"),
}


def market_research(client, indication, molecule_terms, *, page_size=20):
    """Bounded metadata and unit-bearing candidates, not a market estimate."""
    if not isinstance(indication, str) or not indication.strip() or len(indication) > 400:
        raise ValueError("Expected explicit indication")
    if not 1 <= page_size <= 50 or isinstance(molecule_terms, (str, bytes)):
        raise ValueError("Invalid search bounds or molecule terms")
    names = list(dict.fromkeys(x.strip() for x in molecule_terms if isinstance(x, str)
                and 0 < len(x.strip()) <= 200 and any(c.isalnum() for c in x)))[:7]
    if not names:
        raise ValueError("Expected molecule names")
    def field(terms):
        return "(" + " OR ".join("TITLE_ABS:" + phrase(x) for x in terms) + ")"
    geography = field(("Russia", "Russian Federation", "Russian", "Россия", "России", "РФ"))
    from .numeric_evidence import extract_numbers
    records, searches = {}, []
    for metric, terms in MARKET_RESEARCH_TERMS.items():
        scope = "GLOBAL_REGIMEN_CONTEXT" if metric == "regimen_and_exposure" else "RU_SEARCH"
        query = " AND ".join([field(names), field([indication]), field(terms)] +
                             ([] if scope == "GLOBAL_REGIMEN_CONTEXT" else [geography]))
        task = dict(metric=metric, scope=scope, query=query)
        try:
            snapshot = client.literature(query, page_size)
            articles = snapshot.payload.get("resultList", {}).get("result")
            if not isinstance(articles, list):
                raise ValueError("Literature response missing result list")
            scanned, matched, rejected = 0, 0, 0
            for article in articles[:page_size]:
                scanned += 1
                if not isinstance(article, dict):
                    rejected += 1
                    continue
                provider, ident = article.get("source"), article.get("id")
                if (not isinstance(provider, str) or not re.fullmatch(r"[A-Z]{2,12}", provider)
                        or not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", ident)):
                    rejected += 1
                    continue
                title = plain(article.get("title") or "")
                if not title:
                    rejected += 1
                    continue
                locator = provider + "/" + ident
                row = records.setdefault(locator, dict(
                    url="https://europepmc.org/article/" + locator, title=title,
                    pmid=article.get("pmid"), doi=article.get("doi"),
                    publication_date=article.get("firstPublicationDate"),
                    publication_year=article.get("pubYear"), license=article.get("license"),
                    status="source_candidate", observation_period=None, value=None, unit=None,
                    clinical_scope_confirmed=False, geography_confirmed=False,
                    usable_in_financial_model=False, matches=[], numeric_candidates=[]))
                row["matches"].append(dict(metric=metric, scope=scope, query=query,
                                            source=snapshot.reference()))
                abstract = article.get("abstractText")
                if isinstance(abstract, str) and abstract:
                    numbers = extract_numbers(plain(abstract), row, task, snapshot.reference())
                    known = {n["id"] for n in row["numeric_candidates"]}
                    row["numeric_candidates"].extend(n for n in numbers if n["id"] not in known)
                matched += 1
            count = snapshot.payload.get("hitCount")
            truncated = bool(snapshot.payload.get("nextCursorMark")) or (
                isinstance(count, int) and not isinstance(count, bool) and count > scanned)
            searches.append(dict(task, status="checked_bounded", hit_count=count,
                source_outcome="not_found_in_checked_search" if count == 0 and not articles else "response_received",
                articles_scanned=scanned, candidate_publications=matched, rejected=rejected,
                truncated=truncated, source=snapshot.reference()))
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            searches.append(dict(task, status="source_unavailable", error=str(exc),
                                 source_outcome=source_failure_kind(exc)))
    unavailable = sum(s["status"] == "source_unavailable" for s in searches)
    return dict(schema="pharmaradar.commercial.market_research.v1", indication=indication,
                molecule_terms=names,
                status="source_unavailable" if unavailable == len(searches) else
                       "partial" if unavailable else "checked_bounded",
                searches=searches, publications=list(records.values()), usable_in_financial_model=False,
                numeric_candidate_count=sum(len(r["numeric_candidates"]) for r in records.values()),
                limitation="Lexical numerical candidates, not measured Russian market inputs; source and clinical review required.")

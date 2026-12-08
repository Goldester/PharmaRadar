"""Molecule-first, evidence-only commercial dossier; no ranking or approval required.

The report is a preliminary research product, not an input to the financial engine.
"""
from html import escape
import re
import unicodedata
from pathlib import Path

from .catboost import discover_program
from .competitors import build_competitor_report
from .discovery import discover, plan, candidates
from .sources import SourceError, source_failure_kind
from .workflow import commercial_actions
from .identity_resolution import resolve_molecule
from .therapeutic_alternatives import search_alternatives, select_related_ncts
from .preliminary_potential import build_potential, comparator_queries, coverage_summary, condition_priority
from .market_reference import select_distinct, concept
from .cohort_evidence import load_bundle, publication_priority


def _merge_official_statistics(bundle, discovery):
    """Merge only source-backed reference rows; never promote them to eligible inputs."""
    if not isinstance(bundle, dict) or not isinstance(discovery, dict):
        return 0
    rows = bundle.setdefault("official_statistics_records", [])
    if not isinstance(rows, list):
        rows = []
        bundle["official_statistics_records"] = rows
    positions = {r.get("id"): i for i, r in enumerate(rows)
                 if isinstance(r, dict) and r.get("id")}
    added = 0
    refreshed = 0
    candidates = discovery.get("records", [])
    for candidate in candidates if isinstance(candidates, list) else []:
        if (not isinstance(candidate, dict) or not candidate.get("id")
                or candidate.get("usable_in_financial_model") is not False
                or candidate.get("usable_as_eligible_population") is not False):
            continue
        index = positions.get(candidate["id"])
        if index is None:
            positions[candidate["id"]] = len(rows)
            rows.append(candidate)
            added += 1
            continue
        old = rows[index]
        old_source = old.get("source") if isinstance(old.get("source"), dict) else {}
        new_source = candidate.get("source") if isinstance(candidate.get("source"), dict) else {}
        if old_source.get("url") == new_source.get("url") and (
                new_source.get("retrieved_at") or new_source.get("network_status") not in (
                    None, "not_checked_at_runtime", "unknown")):
            rows[index] = candidate
            refreshed += 1
    index = bundle.setdefault("official_statistics_index", {})
    if not isinstance(index, dict):
        index = {}
        bundle["official_statistics_index"] = index
    searches = index.setdefault("live_searches", [])
    if not isinstance(searches, list):
        searches = []
        index["live_searches"] = searches
    search = discovery.get("search")
    if isinstance(search, dict):
        searches.append(dict(search, records_added=added, records_refreshed=refreshed))
    else:
        searches.append(dict(status=discovery.get("status", "unknown"), value=added + refreshed,
                             unit="records", records_added=added, records_refreshed=refreshed))
    return added + refreshed


def _search_official_statistics(client, indication, *, aliases=()):
    """Use the shared checked-response cache; a failed provider never blocks the dossier."""
    from urllib.parse import urlsplit
    from radar.commercial import official_statistics

    net = getattr(client, "net", None)

    def fetch_registry(url):
        if net is None or not callable(getattr(net, "read", None)):
            raise OSError("network client unavailable")
        if callable(getattr(net, "stage", None)):
            net.stage("Российская статистика · " + str(indication))

        def verify(raw, meta):
            final = urlsplit(meta.get("final", url))
            if (final.scheme != "https" or final.hostname != "sd.diaregistry.ru"
                    or final.path != "/content/o-proekte.html"):
                raise ValueError("Unexpected federal diabetes registry response")

        raw, receipt = net.read(url, verify, ttl=30 * 86400, limit=2_000_000)
        log = getattr(net, "log", {})
        network_status = next((entry.get("status") for entry in log.values()
                               if isinstance(entry, dict) and entry.get("url") == url), "unknown") if isinstance(log, dict) else "unknown"
        return raw, receipt, network_status

    return official_statistics.discover(
        indication, fetch=fetch_registry, aliases=aliases,
        network_enabled=bool(getattr(net, "live", False)))


def _key(value):
    return "".join(c for c in unicodedata.normalize("NFKC", str(value)).casefold() if c.isalnum())


def _terms(label, aliases):
    if isinstance(aliases, (str, bytes)) or len(aliases) > 6:
        raise ValueError("Supply up to six individual molecule aliases")
    result = []
    for value in [label, *aliases]:
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 200 or not _key(value):
            raise ValueError("Supply nonempty molecule names or development codes")
        value = value.strip()
        if _key(value) not in {_key(x) for x in result}:
            result.append(value)
    return result


def _priority(card):
    # Provisional ordering only; not a clinical or commercial score.
    phases = {"EARLY_PHASE1": 0, "PHASE1": 1, "PHASE2": 2, "PHASE3": 3, "PHASE4": 4}
    return (max((phases.get(p, -1) for p in card.get("phases", [])), default=-1),
            card.get("overall_status") == "COMPLETED",
            card.get("last_update") or "", card["nct"])


def _is_research_context(condition):
    # Narrow exact labels, not a substring rule that could exclude a real disease.
    return _key(condition) in {"healthy", "healthyvolunteer", "healthyvolunteers",
                              "healthysubject", "healthysubjects", "healthyadults",
                              "healthyparticipants", "здоровыедобровольцы"}




def _title_supported_condition(group):
    """A CT.gov condition is title-supported only when the condition phrase occurs there."""
    condition = " ".join(str(group.get("condition") or "").casefold().split())
    if not condition:
        return False
    pattern = re.compile(r"(?<!\w)" + re.escape(condition) + r"(?!\w)", re.I)
    return any(pattern.search(" ".join(str(t.get("title") or t.get("official_title") or "").casefold().split()))
               for t in group.get("trials", []))


def _partition_indication_groups(groups):
    """Use title evidence to separate contexts when it disambiguates the registry list.

    If no condition appears in any study title, preserve all non-healthy
    conditions as provisional candidates rather than silently dropping them.
    """
    nonhealthy = [g for g in groups if not _is_research_context(g.get("condition"))]
    title_supported = [g for g in nonhealthy if _title_supported_condition(g)]
    if not title_supported:
        return nonhealthy, [g for g in groups if _is_research_context(g.get("condition"))]
    candidates = title_supported
    contexts = [g for g in groups if g not in candidates]
    return candidates, contexts




def _indication_role(group, candidate_groups):
    if _title_supported_condition(group):
        return "therapeutic_indication_candidate", True
    if group in candidate_groups:
        return "provisional_registry_condition", False
    return "research_context", False


def _indication_selection_basis(group, candidate_groups, explicit_indication):
    if _title_supported_condition(group):
        return ("Exact drug/biological intervention; condition appears in the study title. "
                "Population and approval still require independent review.")
    if explicit_indication:
        return ("Explicit user-selected registry condition; the study title does not independently "
                "support it. Treat as research context until source validation.")
    if group in candidate_groups:
        return ("No condition is title-supported; retained as a provisional registry-condition "
                "candidate, not a confirmed indication.")
    return ("Condition appears in the registry record but not the study title; retained as research context.")




def _trial_count_evidence(group):
    unique = {}
    for trial in group.get("trials", []):
        nct = trial.get("nct")
        if nct:
            unique.setdefault(nct, trial)
    sources, dates = [], []
    for trial in unique.values():
        source = trial.get("source")
        if isinstance(source, dict):
            sources.append(source)
            raw_date = trial.get("last_update") or source.get("source_date") or source.get("retrieved_at")
        else:
            raw_date = trial.get("last_update")
        if isinstance(raw_date, str) and raw_date.strip():
            value = raw_date.strip()
            dates.append(value[:10] if re.match(r"^\d{4}-\d{2}-\d{2}T", value) else value)
    latest = max(dates) if dates else None
    precision = ("day" if latest and re.fullmatch(r"\d{4}-\d{2}-\d{2}", latest) else
                 "month" if latest and re.fullmatch(r"\d{4}-\d{2}", latest) else
                 "year" if latest and re.fullmatch(r"\d{4}", latest) else None)
    return {
        "value": len(unique), "status": "benchmark", "unit": "studies",
        "country": "global", "date": latest, "date_precision": precision,
        "source": sources,
        "method": "Count of distinct NCT records returned by the bounded ClinicalTrials.gov discovery result; not the total trial universe and never a patient/population denominator.",
    }


def collect_molecule(client, molecule, *, aliases=(), indication=None,
                     indication_aliases=(), nct=None, ru_inn=None, comparator_inns=(),
                     cache=None, offline=False, page_size=20, max_indications=3,
                     market_loader=build_competitor_report, progress=None, cohort_search=None,
                     official_statistics_search=None):
    """Discover separate indication dossiers from exact drug-name matches.

    A user-supplied name/alias is a search term, not verified substance identity.
    No trial counts, price rows or text candidates become forecast inputs.
    """
    emit = progress or (lambda event: None)
    terms = _terms(molecule, aliases)
    if not 1 <= page_size <= 50 or not 1 <= max_indications <= 10:
        raise ValueError("page_size must be 1..50 and max_indications 1..10")
    if indication_aliases and not indication:
        raise ValueError("Condition aliases require an explicit indication")
    if indication is not None and (not isinstance(indication, str) or not indication.strip()):
        raise ValueError("Indication must be nonempty")
    if nct is not None:
        nct = nct.strip().upper()
        if not re.fullmatch(r"NCT[0-9]{8}", nct):
            raise ValueError("Expected NCT identifier")
    if isinstance(comparator_inns, (str, bytes)) or len(comparator_inns) > 5:
        raise ValueError("Supply up to five individual comparator INNs")

    emit({"stage": "registry", "status": "started"})
    registry = discover_program(client, {"label": terms[0], "search_terms": terms,
        "identity_status": "not_independently_verified"}, page_size)
    exact = registry["exact_matches"]
    emit({"stage": "registry", "status": "finished", "exact_matches": len(exact),
          "partial_matches": len(registry["candidate_matches"])})
    # Keep all registry matches, but only DRUG/BIOLOGICAL exact matches can be
    # provisionally selected. Other intervention types remain visible.
    eligible = [card for card in exact if set(card.get("matched_intervention_types", []))
                & {"DRUG", "BIOLOGICAL"}]
    grouped = {}
    for card in eligible:
        for condition in card.get("conditions", []):
            if isinstance(condition, str) and condition.strip():
                group = grouped.setdefault(condition.strip().casefold(),
                    {"condition": condition.strip(), "trials": []})
                group["trials"].append(card)
    cohort_bundle = load_bundle(cache)
    publication_terms = list(dict.fromkeys([*terms, *([ru_inn] if ru_inn else [])]))
    all_groups = sorted(grouped.values(), key=lambda g: (
        publication_priority(cohort_bundle, publication_terms, g["condition"]),
        condition_priority(g), _priority(max(g["trials"], key=_priority)),
        g["condition"]), reverse=True)
    groups, research_contexts = _partition_indication_groups(all_groups)
    # With no explicit indication, only title-supported conditions are
    # auto-dossier candidates. A user may still explicitly inspect a context.
    candidate_pool = all_groups if indication else groups
    chosen = [g for g in candidate_pool if (not indication or
              g["condition"].casefold() == indication.strip().casefold())
              and (not nct or any(t["nct"] == nct for t in g["trials"]))]
    chosen, deferred = select_distinct(chosen, max_indications)
    dossiers = []
    statistics_search = official_statistics_search or _search_official_statistics
    for index, group in enumerate(chosen, 1):
        emit({"stage": "indication", "status": "started", "index": index,
              "total": min(len(chosen), max_indications), "condition": group["condition"]})
        options = [t for t in group["trials"] if not nct or t["nct"] == nct]
        anchor = max(options, key=_priority)
        trial_count_evidence = _trial_count_evidence(group)
        row = {"indication": group["condition"], "anchor_nct": anchor["nct"],
               "trial_count": trial_count_evidence["value"],
               "trial_count_evidence": trial_count_evidence,
               "indication_concept": concept(group["condition"]),
               "synonym_contexts": [{"condition": g["condition"], "ncts": sorted({t["nct"] for t in g["trials"]})}
                                    for g in deferred if g.get("representative") == group["condition"]],
               "selection_status": "provisional_not_approved",
               "selection_basis": _indication_selection_basis(group, groups, bool(indication)),
               "alternative_ncts": sorted({t["nct"] for t in group["trials"] if t["nct"] != anchor["nct"]}),
               "discovery": None, "cointervention_candidates": [], "therapeutic_alternatives": None, "error": None}
        try:
            evidence = discover(client, anchor["nct"], page_size, 6,
                molecule_terms=terms, focus_condition=group["condition"],
                focus_aliases=indication_aliases if indication else ())
            cohort = evidence["cohort"]
            if cohort["nct"] != anchor["nct"] or not any(
                    isinstance(i, dict) and i.get("type") in {"DRUG", "BIOLOGICAL"}
                    and _key(i.get("name", "")) in {_key(t) for t in terms}
                    for i in cohort.get("interventions", [])):
                raise ValueError("Individual trial snapshot does not confirm an exact drug name")
            row["discovery"] = evidence
            row["therapeutic_alternatives"] = search_alternatives(client, cohort, group["condition"], terms,
                related_ncts=select_related_ncts(exact, group["condition"], anchor["nct"], terms))
            for intervention in cohort.get("interventions", []):
                if not isinstance(intervention, dict):
                    continue
                name = intervention.get("name")
                if (intervention.get("type") in {"DRUG", "BIOLOGICAL"} and name
                        and _key(name) not in {_key(t) for t in terms}
                        and "placebo" not in name.casefold()):
                    row["cointervention_candidates"].append({"name": name,
                        "type": intervention["type"], "status": "role_unverified",
                        "source": cohort["source"]})
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            row["error"] = str(exc)
        if cohort_search is not None:
            emit({"stage": "cohort_literature", "status": "started", "condition": group["condition"]})
            try:
                row["cohort_discovery"] = cohort_search(client, group["condition"],
                    aliases=indication_aliases if indication else ())
            except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
                row["cohort_discovery"] = dict(
                    status="source_unavailable",
                    documents=[],
                    candidates=[],
                    reason=str(exc)[:180],
                    source_outcome=source_failure_kind(exc),
                    usable_in_financial_model=False,
                )
            emit({"stage": "cohort_literature", "status": row["cohort_discovery"]["status"], "condition": group["condition"]})
        emit({"stage": "official_statistics", "status": "started", "condition": group["condition"]})
        try:
            found = statistics_search(client, group["condition"],
                aliases=indication_aliases if indication else ())
            _merge_official_statistics(cohort_bundle, found)
            row["official_statistics_search"] = found.get("search") if isinstance(found, dict) else None
            search_status = found.get("status", "unknown") if isinstance(found, dict) else "needs_manual_review"
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            failure = dict(
                status="source_unavailable",
                reason=str(exc)[:180],
                source_outcome=source_failure_kind(exc),
                usable_in_financial_model=False,
            )
            row["official_statistics_search"] = failure
            _merge_official_statistics(cohort_bundle, {
                "status": "source_unavailable",
                "search": {"provider": "diaregistry", "status": "source_unavailable",
                           "value": 0, "unit": "observations", "network_status": "error",
                           "matched_indication": group["condition"],
                           "reason": str(exc)[:180], "source_outcome": source_failure_kind(exc),
                           "usable_in_financial_model": False},
            })
            search_status = "source_unavailable"
        emit({"stage": "official_statistics", "status": search_status, "condition": group["condition"]})
        dossiers.append(row)
        emit({"stage": "indication", "status": "finished" if row["error"] is None else "error",
              "index": index, "condition": group["condition"]})

    # The molecule can be researched even when no exact eligible NCT is found.
    # This search is global, and deliberately never mapped to an indication.
    emit({"stage": "global_literature", "status": "started"})
    # The single bounded budget starts here, after indication/cohort searches.
    # The separately labelled fallback in commerce.run reuses this same Network.
    network = getattr(client, "net", None)
    if network is not None and getattr(network, "live", False):
        network.limit_optional_literature(seconds=45, attempt_timeout=8)
    global_search = {"status": "not_run", "evidence_candidates": [], "publications": []}
    task = plan({"conditions": []}, molecule_terms=terms)[0]
    try:
        snapshot = client.literature(task["query"], page_size)
        articles = snapshot.payload.get("resultList", {}).get("result", [])
        global_search = {**task, "status": "ok", "source": snapshot.reference(),
                         "hit_count": snapshot.payload.get("hitCount"),
                         "articles_scanned": len(articles), "evidence_candidates": [],
                         "publications": []}
        for article in articles:
            global_search["evidence_candidates"].extend(candidates(article, task, snapshot))
            global_search["publications"].append({
                "title": article.get("title"), "pmid": article.get("pmid"),
                "doi": article.get("doi"), "publication_year": article.get("pubYear"),
                "license": article.get("license"), "status": "candidate"})
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        global_search.update(
            status="error",
            error=str(exc),
            source_outcome=source_failure_kind(exc),
        )

    emit({"stage": "global_literature", "status": global_search["status"]})
    russian = []
    automatic = comparator_queries(dossiers)
    scopes = {item["query"]: item["scopes"] for item in automatic}
    queries = list(dict.fromkeys([*comparator_inns, *scopes]))
    for role, name in [("target", ru_inn or terms[0]),
                       *[("comparator_candidate", x) for x in queries if x != (ru_inn or terms[0])]]:
        if not isinstance(name, str) or not name.strip() or len(name) > 200:
            raise ValueError("Invalid Russian INN search term")
        emit({"stage": "russian_market", "status": "started", "query": name, "role": role})
        item = {"role": role, "query": name, "identity_status": "unverified_search_term",
                "result": None, "error": None, "scopes": scopes.get(name, []) if role != "target" else []}
        if cache is None:
            item["error"] = "Russian source cache not supplied"
        else:
            try:
                item["result"] = market_loader(name, Path(cache) / "prices", offline=offline)
            except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
                item["error"] = str(exc)
        russian.append(item)
        emit({"stage": "russian_market", "status": "finished" if item["error"] is None else "error",
              "query": name, "role": role})

    searches = registry.get("searches", [])
    failed = [s for s in searches if s.get("status") != "ok"]
    bounded = any(s.get("page_truncated") or (isinstance(s.get("reported_count"), int) and
                  s["reported_count"] > (s.get("results_scanned") or 0)) for s in searches)
    direct_success = any(s.get("status") == "exact_drug_match" for s in registry.get("direct_nct_checks", []))
    registry_status = ("source_unavailable" if not direct_success and (not searches or all(s.get("status") == "error" for s in searches)) else
                       "partial" if failed or bounded else "searched_bounded")
    for row in dossiers:
        row["preliminary_potential"] = build_potential(row, russian, target_names=terms, cohort_bundle=cohort_bundle)
    missing = {key: None for key in (
        "russian_eligible_population", "annual_new_eligible", "treatment_access",
        "market_share", "net_price", "treatment_duration", "annual_units",
        "annual_revenue", "development_cost", "manufacturing_cost", "npv_izvarino",
        "npv_manufacturing_partner", "territorial_rights", "freedom_to_operate")}
    return {"schema": "pharmaradar.commercial.molecule_dossier.v1",
            "status": "preliminary_not_approved", "molecule": terms[0],
            "selection_source": "user_query", "ranking_provenance": None,
            "search_terms": terms, "requested_indication": indication, "requested_nct": nct,
            "search_config": {"page_size": page_size, "max_indications": max_indications},
            "registry": registry, "registry_coverage": {"status": registry_status,
                "failed_queries": [s.get("term") for s in failed], "page_truncated": bounded,
                "exact_ncts": len(exact)},
            "indication_inventory": [
                {"condition": g["condition"], "concept": concept(g["condition"]),
                 "role": _indication_role(g, groups)[0],
                 "trial_count": _trial_count_evidence(g)["value"],
                 "trial_count_evidence": _trial_count_evidence(g),
                 "commercial_eligible": False,
                 "commercial_candidate": _indication_role(g, groups)[1],
                 "commercial_eligibility_status": "missing",
                 "commercial_eligibility_reason": "No source-defined Russian eligible cohort is attached at registry discovery stage.",
                 "title_supported": _title_supported_condition(g),
                 "ncts": sorted({t["nct"] for t in g["trials"]})}
                for g in [*groups, *research_contexts]],
            "research_contexts": [{"condition": g["condition"], "role": "research_context",
                "trial_count": _trial_count_evidence(g)["value"],
                "trial_count_evidence": _trial_count_evidence(g),
                "commercial_eligible": False, "commercial_candidate": False,
                "commercial_eligibility_status": "missing",
                "ncts": sorted({t["nct"] for t in g["trials"]})} for g in research_contexts],
            "deferred_indications": [g["condition"] for g in deferred],
            "deferred_indication_contexts": [{"condition": g["condition"], "concept": concept(g["condition"]),
                "role": "deferred_indication_candidate",
                "trial_count": _trial_count_evidence(g)["value"],
                "trial_count_evidence": _trial_count_evidence(g),
                "reason": g.get("defer_reason"), "representative": g.get("representative"),
                "ncts": sorted({t["nct"] for t in g["trials"]})} for g in deferred],
            "preliminary_potential_summary": coverage_summary(dossiers, deferred),
            "indication_dossiers": dossiers, "global_literature": global_search,
            "russian_market_evidence": russian, "financial_inputs": missing,
            "commercial": commercial_actions({}, None),
            "review_gates": {"identity": "pending", "commercial": "pending"},
            "limitations": [
                "Bounded paginated searches; absence of a record is not evidence of absence.",
                "Only title-supported conditions are auto-dossier candidates; other registry conditions remain visible as research contexts unless explicitly selected by the user. Neither title nor condition-list presence proves approval.",
                "No automatic approval of molecule, intervention role, comparator equivalence or cohort.",
                "Russian registration and price searches use unverified name terms and bounded source coverage.",
                "Patent/FTO, FDA/EMA and other regulatory sources, treatment guidelines and complete comparator mapping require additional adapters or review.",
                "No aggregation of cohorts or promotion of numerical candidates; no approved financial model executed.",
                "Indication ordering prefers matching dated cohort publications, guideline index and protocol-title specificity; not proof of an indication or commercial priority. Deferred conditions remain visible.",
                "Raw research snippets require rights and source review before commercial reuse."]}


def auto_collect_molecule(client, query, *, resolver=resolve_molecule, progress=None, **kwargs):
    """One-input collection; stop on ambiguity rather than silently choosing a substance."""
    emit = progress or (lambda event: None)
    emit({"stage": "identity", "status": "started"})
    identity = resolver(client, query)
    emit({"stage": "identity", "status": identity["status"]})
    terms = identity["clinical_search_terms"]
    if not terms:
        return {"schema": "pharmaradar.commercial.identity_choice.v1",
                "status": "identity_resolution_required", "molecule": query,
                "identity_resolution": identity,
                "review_gates": {"identity": "pending", "commercial": "pending"},
                "financial_inputs": None,
                "russian_registration_evidence": identity.get("russian_registration_evidence") or identity.get("grls"),
                "russian_market_evidence": {"status": "not_searched_identity_unresolved"}}
    # The proposed Russian INN is a search term only; no automatic approval.
    if not kwargs.get("ru_inn"):
        if identity.get("russian_inn_candidate"):
            kwargs["ru_inn"] = identity["russian_inn_candidate"]
        elif isinstance(query, str) and re.search(r"[А-Яа-яЁё]", query):
            kwargs["ru_inn"] = query.strip()
    result = collect_molecule(client, terms[0], aliases=terms[1:], progress=progress, **kwargs)
    result["identity_resolution"] = identity
    result["russian_registration_evidence"] = identity.get("russian_registration_evidence") or identity.get("grls")
    search_only = str(identity.get("clinical_search_terms_basis") or "").startswith("unverified_")
    result["identity_search_only"] = search_only
    result["identity_resolution_status"] = identity.get("status")
    if search_only:
        if identity.get("clinical_search_terms_basis") == "unverified_transliteration_search_hints":
            result["identity_warning"] = (
                "Клинический поиск выполнен по ограниченным вариантам транслитерации исходного МНН. "
                "Это поисковые подсказки, а не подтверждение международной идентичности; "
                "найденные протоколы и показания остаются предварительными до экспертной проверки."
            )
        else:
            result["identity_warning"] = (
                "Клинический поиск выполнен по исходному названию или неполному результату внешней идентификации. "
                "Совпадение не подтверждает международную идентичность; найденные протоколы и показания "
                "остаются предварительными до экспертной проверки."
            )
    return result


def render_molecule(result):
    """Offline HTML overview; raw source detail and candidates remain in JSON."""
    def e(value):
        return escape("Нет данных" if value is None else str(value), quote=True)
    def table(headers, rows):
        return "<table><thead><tr>" + "".join("<th>"+e(x)+"</th>" for x in headers) + "</tr></thead><tbody>" + "".join(
            "<tr>"+"".join("<td>"+e(x)+"</td>" for x in row)+"</tr>" for row in rows) + "</tbody></table>"
    if result.get("status") == "identity_resolution_required":
        return ("<!doctype html><html lang='ru'><meta charset='utf-8'><h1>Требуется уточнение молекулы</h1><p>"+
                e(result["molecule"])+"</p><pre>"+e(result["identity_resolution"])+"</pre></html>")
    out = ["<!doctype html><html lang='ru'><meta charset='utf-8'><title>PharmaRadar: досье молекулы</title>",
           "<style>body{font:15px/1.5 system-ui;max-width:1100px;margin:24px auto;padding:0 16px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:8px;text-align:left;overflow-wrap:anywhere}h2{margin-top:32px}</style><body>",
           "<h1>Предварительное коммерческое досье: "+e(result["molecule"])+"</h1>",
           "<p>Автоматический сбор · не одобрено · без рейтинга и утверждённого финансового расчёта</p>",
           "<h2>Клинический реестр</h2>"]
    if result.get("identity_resolution"):
        identity = result["identity_resolution"]
        out.append("<p>Исходный запрос: "+e(identity["query"])+"; статус идентификации: "+
                   e(identity["status"])+"; МНН РФ (кандидат): "+e(identity["russian_inn_candidate"])+"</p>")
    registry = result["registry"]
    out.append(table(["Тип", "NCT", "Условия", "Фазы", "Статус", "Источник"], [
        (kind, card["nct"], ", ".join(card.get("conditions", [])), ", ".join(card.get("phases", [])),
         card.get("overall_status"), card.get("url"))
        for kind, cards in [("Точное", registry["exact_matches"]), ("Частичное — не подтверждено", registry["candidate_matches"])]
        for card in cards]))
    out.append("<h2>Показания и контексты исследования</h2>")
    out.append(table(["Условие", "NCT"], [(g["condition"], ", ".join(g["ncts"])) for g in result["indication_inventory"]]))
    if result.get("deferred_indication_contexts"):
        out.append(table(["Отложенный контекст", "Единое показание", "Причина", "NCT"], [(g["condition"], g["representative"], g["reason"], ", ".join(g["ncts"])) for g in result["deferred_indication_contexts"]]))
    if result.get("preliminary_potential_summary"):
        out.append("<p>Покрытие источников по показаниям: "+e(result["preliminary_potential_summary"])+"</p>")
    for row in result["indication_dossiers"]:
        out.append("<h3>"+e(row["indication"])+" · "+e(row["anchor_nct"])+"</h3>")
        out.append("<p>Предварительный выбор: "+e(row["selection_basis"])+"</p>")
        potential = row.get("preliminary_potential") or {}
        if potential:
            out.append("<h4>Предварительный коммерческий потенциал · не одобрено</h4>")
            out.append(table(["Вход", "Значение", "Причина"], [
                (k, v["value"], v["missing_reason"]) for k, v in potential["inputs"].items()]))
            funnel = potential.get("indication_funnel") or {}
            cohort = funnel.get("cohort_estimate") or {}
            if cohort:
                out.append("<h5>Предварительная численность российской когорты</h5>")
                out.append("<p>"+e(cohort["scope"])+"; "+e(cohort["criteria"])+"</p>")
                out.append("<p>Критерии протокола (не рыночная когорта): "+e(cohort.get("protocol_context"))+"</p>")
                out.append("<p>Оценка и диапазон: "+e(cohort.get("demand_estimate"))+"; "+e(cohort.get("eligible_estimate"))+"</p>")
                out.append(table(["Кандидат когорты", "Решение", "Причина"], [(x.get("candidate"), x["decision"], x["reason"]) for x in cohort.get("candidate_assessment", [])]))
                out.append(table(["Показатель", "Значение", "Единица", "Статус", "Основание / пробел"], [
                    (k, cohort[k]["value"], cohort[k]["unit"], cohort[k]["status"], cohort[k].get("reason"))
                    for k in ("eligible_patients", "observed_treated_patients", "annual_new_starts", "access_fraction", "prescribing_share")]))
                research = row.get("cohort_discovery") or {}
                if research:
                    out.append("<p>Поиск когортных публикаций: "+e(research.get("status"))+"</p>")
                    out.append(table(["Запрос", "Статус", "Всего", "Проверено", "Квитанция"], [
                        (x["kind"], x["status"], x.get("hit_count"), x.get("scanned"), x.get("source"))
                        for x in research.get("searches", [])]))
                    out.append(table(["Публикация", "PMID", "Год", "Проверка текста"], [
                        (x.get("title"), x.get("pmid"), x.get("publication_year"), x.get("full_text_status"))
                        for x in research.get("documents", [])]))
                    out.append(table(["Численный кандидат (не финансовый параметр)", "Значение", "Единица", "Числитель", "Знаменатель", "Локатор", "Источник"], [
                        (x["metric_hint"], x["raw_value"], x["unit_hint"], x["numerator_candidate"], x["denominator_candidate"], x["locator"], x["source"])
                        for x in research.get("candidates", [])]))
                if cohort.get("official_statistics"):
                    out.append("<p>Зарегистрированная популяция · справочный benchmark, не численность пригодной когорты</p>")
                    out.append(table(["Нозология / коды", "Год", "Территория", "Показатель", "Значение", "Единица",
                                      "Статус", "Популяция", "Определение знаменателя", "Охват", "Локатор", "Источник"], [
                        (x["disease"]+"; "+", ".join(x["codes"]), x["year"], x["geography"], x["metric"],
                         x["value"], x["unit"], x.get("status"), x.get("population"),
                         x.get("denominator_definition"), x["match_scope"], x.get("locator"),
                         (x.get("source") or {}).get("url") if isinstance(x.get("source"), dict) else x.get("source"))
                        for x in cohort["official_statistics"]]))
                stats_index = (cohort.get("source_coverage") or {}).get("official_statistics_index") or {}
                if stats_index.get("live_searches"):
                    out.append("<p>Состояние сетевой проверки российского источника</p>")
                    out.append(table(["Поставщик", "Результат", "Сетевой статус", "Проверено", "Наблюдений", "Источник", "Причина"], [
                        (x.get("provider"), x.get("status"), x.get("network_status"), x.get("checked_at"),
                         x.get("value"), (x.get("source") or {}).get("url") if isinstance(x.get("source"), dict) else None,
                         x.get("reason"))
                        for x in stats_index["live_searches"]]))
                if cohort.get("reference_observations"):
                    out.append("<p>Справочные наблюдения (не национальная или подходящая когорта)</p>")
                    out.append(table(["Исход", "Значение", "Единица", "95% ДИ", "Территория / когорта", "Период", "Знаменатель", "Источник", "Ограничения"], [
                        (x["outcome"], x["value"], x["unit"], x.get("confidence_interval_95"),
                         x["geography"]+"; "+x["population"], x["observation_years"], x["denominator"], x["source"], x["limitations"])
                        for x in cohort["reference_observations"]]))
                for hist in cohort["historical_scenarios"]:
                    out.append("<p>Историческая модель · "+e(hist["scope"])+"</p>")
                    out.append(table(["Шаг", "Значение", "Единица", "Формула / допущение", "Статус", "Источник"], [
                        (s["id"], s["value"], s["unit"], s.get("formula") or s.get("assumption"), s["status"], s["source"])
                        for s in hist["steps"]]))
                out.append(table(["Знаменатель заболевания (не подходящая когорта)", "Дата", "Значение", "Источник", "Недостающие фильтры"], [
                    (x["population_id"], x["observation_date"], x["value"], x["source"], x["missing_filters"])
                    for x in cohort.get("denominator_observations", [])]))
                for measurement in cohort.get("measurement_coverage_estimates", []):
                    out.append("<p>Неполный охват измерениями: "+e(measurement["scope"])+"; "+e(measurement["status"])+"</p>")
                    out.append(table(["Охват", "Доля среди измеренных (условно)", "Диапазон доли", "Численность", "Основание"], [
                        (measurement["coverage"]["value"], measurement["outcome"]["value"],
                         measurement["fraction_bounds"], measurement["count_bounds"], measurement["source"])]))
                    out.append("<p>"+e(measurement["relationship_reason"])+"; "+e(measurement["frequency"])+"; "+e(measurement["limitations"])+"</p>")
                for r in cohort.get("clinical_criteria_references", []):
                    out.append("<p>Датированная ОХЛП (актуальность не подтверждена): "+e(r["product"])+"; "+e(r["edition"])+"; "+e(r["scope_warning"])+"</p>")
                    out.append(table(["Клиническое основание", "Возраст", "Критерии", "Линия", "Недостающие данные"], [
                        (b["id"], b["age"], b["clinical"], b["treatment_line"], b["missing"]) for b in r["criteria_branches"]]))
                    out.append("<p>"+e(r["restrictions"])+"; "+e(r["source"])+"</p>")
                for g in cohort.get("clinical_subgroup_estimates", []):
                    out.append("<p>Клиническая подгруппа (не пригодность к МНН): "+e(g["scope"])+"</p>")
                    out.append(table(["Подгруппа", "Доля", "Оценка", "Нижняя граница", "Верхняя граница", "Источник"], [
                        (x["label"], x["fraction"], x["value"], x["low"], x["high"], x["source"])
                        for x in g["components"]]))
                    out.append("<p>Диапазон объединения с неизвестным пересечением: "+e(g["estimate"])+"; "+e(g["limitations"])+"</p>")
                out.append(table(["Справочная доля (не фильтр пригодности)", "Значение", "Период", "Причина", "Источник"], [
                    (x["metric"], x["value"], x["period"], x["reason"], x["source"])
                    for x in cohort.get("reference_fraction_observations", [])]))
                for model in funnel.get("published_cohort_funnels", []):
                    out.append("<p>Опубликованная модель (не текущий рынок): "+e(model["scope"])+"</p>")
                    out.append(table(["Звено модели", "Значение", "Единица", "Статус", "Источник"], [
                        (x["id"], x["value"], x["unit"], x["status"], x["source"])
                        for x in model["funnel"]["stages"]]))
                    out.append("<p>Проверка расчёта: "+e(model["reconstruction"])+"; "+e(model["limitations"])+"</p>")
                out.append("<p>Первый недостающий источник: "+e(cohort["first_missing"])+"</p>")
            actual = funnel.get("actual") or {}
            if actual:
                out.append("<h5>Автоматически сопоставленные входы · референсный режим, не фактическая когорта</h5>")
                out.append(table(["Вход", "Значение", "Единица", "Статус", "Применимость / причина", "Основание"], [
                    (k, v["value"], v["unit"], v["status"], v.get("applicability") or v.get("missing_reason"),
                     v.get("method") or v.get("assumption")) for k, v in actual["inputs"].items()]))
                if actual.get("reference_scope"):
                    out.append("<p>Область применимости режима: "+e(actual["reference_scope"])+"</p>")
                out.append(table(["Независимый коэффициент", "Значение", "Единица", "Источник"], [
                    (k, v["value"], v["unit"], v.get("source")) for k, v in actual["independent_coefficients"].items()]))
                out.append(table(["Звено", "Значение", "Единица", "Блокирующие входы"], [
                    (v["id"], v["value"], v["unit"], v["blocked_by"]) for v in actual["stages"]]))
                out.append("<p>Первое блокирующее звено: "+e(actual["first_blocked_stage"])+"</p>")
                out.append(table(["Кандидат", "Решение", "Причина", "Проверки применимости", "Источник"], [
                    (x["candidate"], x["decision"], x["reason"], x["checks"], x.get("source"))
                    for x in funnel.get("input_assessment", [])]))
            out.append(table(["МНН", "Вид цены", "Упаковка", "Цена, руб.", "Дата", "Источник"], [
                (a["inn"], a["kind"], a["presentation"], a["value_rub"], a["source_date"], a["source"]["url"])
                for a in potential["price_anchors"]]))
            out.append(table(["Контекст", "Число", "Единица", "Период", "Ограничение", "Источник"], [
                (c["metric"], c["value"], c["unit"], c["period"], c["limitation"], c["url"])
                for c in potential["population_context"]]))
            out.append(table(["База", "Число", "Единица", "Период", "Ограничение", "Источники"], [
                (b["metric"], b["value"], b["unit"], b["period"], b["limitations"], b["sources"])
                for b in potential.get("population_bases", [])]))
            sm = potential.get("source_market_evidence") or {}
            out.append(table(["МНН", "Контракт", "Цена за ед. ₽", "Единица", "Объём", "Исполнение", "Источник"], [
                (x["inn"], x["contract_number"], x["unit_price_rub"], x["unit"], x["quantity"],
                 x["execution"], x["url"]) for x in sm.get("procurement_observations", [])]))
            out.append("<p>Цены заказчика; не чистая выручка производителя. Выборка контрактов не является рынком.</p>")
            out.append(table(["Опубликованный сценарий", "Период", "Популяция", "Пациентогоды", "Упаковки", "Тип цены", "Расходы от ₽", "до ₽"], [
                (x["scenario_id"], x["population_period"], x["scope"]["population"], x["calculation"]["reference_patient_years"],
                 x["calculation"]["pack_equivalents"], y["kind"], y["low_rub"], y["high_rub"])
                for x in sm.get("published_scenarios", []) for y in x["payer_cost_scenarios"]]))
            out.append("<p>Историческая модель, пересчитанная в более поздних ценах; не текущая когорта или выручка. Детальные источники и допущения в JSON.</p>")
            s = potential["sensitivity"]
            out.append(table(["МНН", "Роль", "Референсный режим", "52 недели, от ₽", "до ₽", "Записи реестра"], [
                (x["inn"], x["role"], x["regimen_id"], x["low_rub"], x["high_rub"],
                 (x["low_anchor"], x["high_anchor"])) for x in s.get("reference_cost_ranges", [])]))
            out.append("<p>Не чистая цена; диапазоны внутри одного МНН и режима, не между препаратами.</p>")
            out.append(table(["МНН-ориентир", "Режим", "Допущение", "Условная выручка на 100 пациентогодов, от ₽", "до ₽", "Пациентогодов для 100 млн ₽, от", "до"], [
                (x["reference"]["inn"], x["reference"]["regimen_id"], x["hypothetical_fraction"],
                 x["illustrative_revenue_low_rub"], x["illustrative_revenue_high_rub"],
                 x["treated_patient_years_required_low"], x["treated_patient_years_required_high"])
                for x in s.get("commercial_stress_tests", [])]))
            out.append("<p>Стресс-тесты: произвольные 50/70/90% ценового ориентира; 1000 условных подходящих × 50% доступа × 20% назначений = 100 пациентогодов. Не рыночный прогноз и не сопоставимость доз.</p>")
            if s.get("fixed_course"):
                out.append("<p>Конечный исследовательский курс: "+e(s["fixed_course"])+"</p>")
            out.append("<p>Формула: "+e(s["formula"])+"</p>")
            out.append("<p>Следующее действие: "+e(potential["next_action"])+"</p>")
        if row["error"]:
            out.append("<p>Ошибка: "+e(row["error"])+"</p>")
            continue
        discovery = row["discovery"]
        out.append("<p>Критерии: "+e(discovery["cohort"].get("eligibility"))+"</p>")
        out.append(table(["Запрос", "Статус", "Найдено", "Источник", "Дата получения"], [
            (s["parameter"], s["status"], s.get("hit_count"),
             (s.get("source") or {}).get("url"), (s.get("source") or {}).get("retrieved_at"))
            for s in discovery["searches"]]))
        out.append("<p>Фрагментов-кандидатов: "+e(len(discovery["evidence_candidates"]))+
                   "; не допущены в модель. Полные цитаты и SHA-256 — в JSON.</p>")
        alternatives = row.get("therapeutic_alternatives") or {}
        out.append("<h4>Терапевтические альтернативы · требуют проверки</h4>")
        out.append("<p>Подгруппы целевой когорты: "+e((alternatives.get("scope") or {}).get("target_arm_context"))+"</p>")
        out.append(table(["Название", "Роль", "Когорта", "Основание", "Источник", "Дата"], [
            (a["name"], a["role"], a["applicability"], ev["basis"], ev["url"], ev["source_date"])
            for a in alternatives.get("candidates", []) for ev in a["evidence"]]))
        out.append(table(["Источник", "Статус", "Ошибка"], [
            (s["source"], s["status"], s.get("error")) for s in alternatives.get("sources", [])]))
    out.append("<h2>Глобальная литература</h2>")
    global_search = result["global_literature"]
    out.append("<p>Статус: "+e(global_search["status"])+"; источник: "+e((global_search.get("source") or {}).get("url"))+"</p>")
    out.append(table(["Название", "PMID", "DOI", "Год", "Лицензия"], [
        (x["title"], x["pmid"], x["doi"], x["publication_year"], x["license"])
        for x in global_search["publications"]]))
    out.append("<h2>Россия: регистрация и ценовые наблюдения</h2>")
    out.append(table(["Запрос (не подтверждённый МНН)", "Роль", "Сводка", "Ошибка"], [
        (x["query"], x["role"], (x["result"] or {}).get("summary"), x["error"])
        for x in result["russian_market_evidence"]]))
    out.append("<h2>Коммерческие пробелы</h2>")
    out.append(table(["Показатель", "Значение"], result["financial_inputs"].items()))
    out.append("<p>Решение: сбор данных; разработка, лицензирование и производство требуют проверки.</p>")
    out.append("<h2>Ограничения</h2><ul>"+"".join("<li>"+e(x)+"</li>" for x in result["limitations"])+"</ul></body></html>")
    return "".join(out)

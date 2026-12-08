"""Build, persist and query the personal therapy map with independent country coverage."""

import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import cache, partial
import json
import re
from urllib.parse import urlencode
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile
from radar import (
    therapy_map as engine,
    therapy_discovery as us,
    guideline_discovery as guide,
    icd_reference as icd,
)
from radar.registries.regulatory_refresh import atomic
from . import credentials, connections as links, guidelines, library_files as library, labels as spl
from .network import Client, Network, SourceError, now
from .asia_sources import official_asia
from radar.authorized_asia import load as load_authorized_asia
from radar.oa_guideline_rights import checked_article
from radar import va_guidelines, jp_guideline_facts, cn_guideline_facts, ru_guideline_facts, us_guideline_facts

INPUTS = [
    *library.COUNTRY,
    "grls",
    "guideline_metadata",
    "icd10",
    "esnsi",
    "europe_pmc",
    "pmda",
    "cde",
    "fda",
    "openfda",
    "dailymed",
]
FIELDS = (
    "recommendations",
    "therapy_evidence",
    "guideline_evidence",
    "modality_evidence",
    "guideline_candidates",
    "related_document_evidence",
)
NATIONS = {"US": ("American", "United States"), "JP": ("Japanese", "Japan"), "CN": ("Chinese", "China")}


def reference(store, net):
    data, info = {}, {}
    for lang, source, url, parse, legacy in (
        ("en", "icd10", icd.WHO, icd.parse_who, "who2019.zip"),
        ("ru", "esnsi", icd.RU, icd.parse_ru, "nsi227.csv"),
    ):
        data[lang] = {}
        personal = list(links.records(store, source, "icd_reference"))
        old = store.home / "cache" / "icd-reference" / legacy
        try:
            if personal:
                raw = library.file(store, personal[-1]).read_bytes()
                ref = dict(origin="user_import", receipt=personal[-1]["receipt"])
            elif old.is_file():
                raw = old.read_bytes()
                ref = dict(origin="personal_cache")
            else:
                raw, ref = net.read(url, lambda b, m: parse(b), ttl=365 * 86400)
            data[lang] = parse(raw)
            import hashlib
            info[lang] = dict(ref, url=url, sha256=hashlib.sha256(raw).hexdigest(), status="found")
        except (SourceError, OSError, ValueError, BadZipFile, ParseError) as exc:
            from radar.commercial.sources import source_failure_kind
            info[lang] = dict(
                status="source_unavailable",
                source_outcome=source_failure_kind(exc),
                error=str(exc)[:180],
            )
    return data["en"], data["ru"], info


def resolve(store, net, request, index, *, load_reference=None):
    resolved = engine.resolve(request.query, index, selection=request.selection)
    if resolved["status"] != "needs_manual_review":
        return resolved
    ref = load_reference() if load_reference is not None else reference(store, net)
    resolved = icd.resolve(
        request.query,
        reference=ref,
        selection=request.selection,
        catalog_loader=lambda: library.catalog_loader(store, net),
    )
    if resolved["status"] != "needs_manual_review":
        return resolved
    # Russian/locally supplied identifiers remain usable if WHO is unavailable.
    from radar.ru_guideline_discovery import ICD

    codes = {}
    for r in links.records(store, "guideline_metadata"):
        for c in ICD.findall(r["details"].get("mkb", "")):
            codes.setdefault(c, r["title"])
            codes.setdefault(c.split(".")[0], r["title"])
    for row in links.records(store, kind="therapy"):
        codes[row["details"]["icd10"]] = row["title"]
    for c, names in ref[1].items():
        codes[c] = names[0]
    chosen = [
        dict(
            id="local:" + c,
            code=c,
            codes=[c],
            family_code=c.split(".")[0],
            name_ru=n,
            name_en="",
            family_name_ru=codes.get(c.split(".")[0], n),
            family_name_en="",
            code_reference="Локальный справочник. Соответствие WHO не проверено.",
        )
        for c, n in codes.items()
        if (c == request.query.upper() or icd.key(n) == icd.key(request.query))
        and request.selection in (None, c, "local:" + c)
    ]
    if chosen:
        return dict(
            input=request.query,
            candidates=chosen,
            selected=chosen[0] if len(chosen) == 1 else None,
            status="resolved" if len(chosen) == 1 else "ambiguous",
            classification={"sources": ref[2]},
        )
    return resolved


def loader(net, url):
    if url.startswith(us.FDA + "?") and net.live and credentials.current()[0]:

        def get():
            payload, _ = credentials.discovery_loader(url)
            return json.dumps(payload).encode(), url

        snap = net.json(url, load=get)
    else:
        snap = net.json(url)
    return snap.payload, snap.sha256


def labels(selected, net):
    phrases = us.terms(selected["family_name_en"])
    q = (
        "("
        + " OR ".join('indications_and_usage:"' + p.replace('"', "") + '"' for p in phrases)
        + ") AND (openfda.application_number:NDA* OR openfda.application_number:BLA* OR openfda.application_number:ANDA*)"
    )
    data, rec = us.source_call(
        us.FDA + "?" + urlencode(dict(search=q, limit=50)), partial(loader, net), "openFDA"
    )
    rows = (data or {}).get("results", [])
    documents, items = us.label_records(rows, phrases)
    rec.update(checked=len(rows), total=(data or {}).get("meta", {}).get("results", {}).get("total"))
    return dict(documents=documents, therapy_evidence=items, discovery=dict(sources=[rec]))


def primary(selected, net, full):
    def xml(pmc, pmid):
        if not full:
            raise ValueError("Полные тексты отключены.")
        if not re.fullmatch(r"PMC\d+", pmc):
            raise ValueError("Invalid PMCID")
        from urllib.parse import urlsplit

        url = guide.EPMC + pmc + "/fullTextXML"

        def validate(raw, meta):
            final = urlsplit(meta.get("final", url))
            if final.scheme != "https" or final.netloc != "www.ebi.ac.uk":
                raise ValueError("Unexpected full-text response host")
            try:
                checked_article(raw, pmid)
            except ParseError as exc:
                raise ValueError("Invalid article XML") from exc

        raw, ref = net.read(url, validate, ttl=30 * 86400, limit=8_000_000)
        return raw, ref["sha256"], url

    docs, rows, sources = guide.discover_guidelines(selected, partial(loader, net), checked_xml_loader=xml)
    if not full:
        for doc in docs:
            if doc.get("pmcid"):
                doc["full_text_status"] = "not_requested"
                doc.pop("full_text_error", None)
    return dict(documents=docs, guideline_evidence=rows, discovery=dict(sources=sources))


def fetch_curated_oa_full_text(doc, net):
    """Fetch a manually identified OA article only after verifying its identity and article-level licence."""
    pmid = str(doc.get("pmid") or "")
    pmcid = str(doc.get("pmcid") or "")
    expected_license = doc.get("license_url") or doc.get("license")
    if (
        not pmid.isdigit()
        or not re.fullmatch(r"PMC\d+", pmcid)
        or expected_license != "https://creativecommons.org/licenses/by/4.0/"
    ):
        doc.update(
            full_text_status="needs_manual_review",
            full_text_rights_status="not_confirmed",
            full_text_error="Curated full-text identity or CC BY 4.0 licence is incomplete.",
        )
        return doc

    from urllib.parse import urlsplit
    from radar.commercial.sources import source_failure_kind

    url = guide.EPMC + pmcid + "/fullTextXML"
    key = hashlib.sha256(url.encode()).hexdigest()

    def verify(raw, meta):
        final = urlsplit(meta.get("final", url))
        if (
            final.scheme != "https"
            or final.netloc.lower() != "www.ebi.ac.uk"
            or not final.path.endswith("/" + pmcid + "/fullTextXML")
        ):
            raise ValueError("Unexpected full-text response host or PMCID locator")
        try:
            article, license_url = checked_article(raw, pmid)
        except ParseError as exc:
            raise ValueError("Invalid article XML") from exc
        observed_pmcids = {
            (node.text or "").strip()
            for node in article.findall(".//article-id")
            if str(node.get("pub-id-type") or "").lower() in {"pmcid", "pmc"}
        }
        if observed_pmcids and pmcid not in observed_pmcids:
            raise ValueError("Full-text PMCID does not match the curated record")
        if license_url != expected_license:
            raise ValueError("Article-level licence differs from the checked catalogue licence")
        if article.find("./body") is None:
            raise ValueError("Full-text article body missing")

    try:
        raw, meta = net.read(url, verify, ttl=30 * 86400, limit=8_000_000)
        article, license_url = checked_article(raw, pmid)
        if article.find("./body") is None:
            raise ValueError("Full-text article body missing")
        receipt = dict(net.log.get(key) or {})
        source = dict(meta)
        source.update({k: receipt[k] for k in ("status", "source_outcome", "error") if k in receipt})
        doc.update(
            full_text_source=source,
            full_text_url=url,
            full_text_sha256=meta.get("sha256"),
            full_text_license=license_url,
            full_text_status="found",
            full_text_rights_status="article_license_verified",
            access="public_full_text_xml",
        )
        if receipt.get("status") == "stale":
            doc["full_text_error"] = receipt.get("error")
        else:
            doc.pop("full_text_error", None)
        return doc
    except (SourceError, OSError, ValueError, ParseError) as exc:
        receipt = dict(net.log.get(key) or {})
        outcome = source_failure_kind(exc)
        doc.update(
            full_text_source=receipt or {"url": url, "status": "error"},
            full_text_status=(
                "source_unavailable"
                if outcome in {"timeout", "source_unavailable", "source_budget_exhausted"}
                else "needs_manual_review"
            ),
            full_text_rights_status="not_confirmed",
            full_text_source_outcome=outcome,
            full_text_error=str(exc)[:160],
        )
        return doc


def va_catalogue(selected, net):
    docs = []
    receipt = dict(source="VA/DoD official guideline catalogue", query_url=va_guidelines.CATALOG,
                   scope="Official catalogue titles only; separately checked edition facts are not live extractions")

    def validate(raw, meta):
        if not va_guidelines.permitted(meta.get("final", va_guidelines.CATALOG)):
            raise ValueError("Unexpected catalogue host")
        va_guidelines.catalogue(raw, selected["family_name_en"])

    try:
        raw, ref = net.read(va_guidelines.CATALOG, validate, ttl=7 * 86400, limit=2_000_000)
        matched = va_guidelines.catalogue(raw, selected["family_name_en"])
        docs.extend(matched)
        receipt.update(status="found" if matched else "not_found_in_checked_search", matched=len(matched), source_receipt=ref)
    except (OSError, ValueError, KeyError) as exc:
        receipt.update(status="source_unavailable", reason=type(exc).__name__)
    return dict(documents=docs, discovery=dict(sources=[receipt]))


def regional(country, selected, net, store, full=False):
    phrases = guide.search_terms(selected["family_name_en"])
    regions = NATIONS[country]
    query = (
        "("
        + " OR ".join('TITLE:"' + s.replace('"', "") + '"' for s in phrases)
        + ') AND (TITLE:guideline* OR TITLE:recommendation* OR TITLE:consensus OR TITLE:"standards of care") AND ('
        + " OR ".join('TITLE:"' + s + '" OR AUTH:"' + s + '"' for s in regions)
        + ")"
    )
    url = us.EPMC + "?" + urlencode(dict(query=query, format="json", resultType="core", pageSize=60))
    data, receipt = us.source_call(url, partial(loader, net), "Europe PMC · " + country)
    docs = []
    candidates = []
    items = {str(x.get("pmid")): x for x in (data or {}).get("resultList", {}).get("result", [])}
    if full and country in {"JP", "CN"}:
        facts = jp_guideline_facts if country == "JP" else cn_guideline_facts
        curated, _ = facts.checked_facts(selected)
        seeded = {}
        for fact in curated:
            pmid = str(fact.get("pmid") or "")
            pmcid = fact.get("pmcid") or ""
            license_url = fact.get("license_url") or fact.get("license")
            approved = bool(re.fullmatch(
                r"https://creativecommons\.org/licenses/(?:by/(?:2\.0|2\.5|3\.0|4\.0)|publicdomain/zero/1\.0)/",
                license_url or "",
            ))
            if pmid.isdigit() and re.fullmatch(r"PMC\d+", pmcid) and approved:
                seeded[pmid] = dict(
                    pmid=pmid,
                    pmcid=pmcid,
                    title=fact.get("title"),
                    authorString=fact.get("authors") or fact.get("organization"),
                    pubYear=str(fact.get("publication_date") or "")[:4],
                    firstPublicationDate=fact.get("source_date"),
                    journalInfo={"issueDate": fact.get("publication_date")},
                    isOpenAccess="Y",
                    curated_edition=fact.get("edition"),
                    curated_publication_date=fact.get("publication_date"),
                    curated_source_date=fact.get("source_date"),
                    curated_source_id=fact.get("id"),
                )
        items = {**seeded, **items}
    for row in links.records(store, "europe_pmc", "article"):
        info = row["details"]
        if info.get("pmid") and guide.has(row["title"], phrases) and guide.GUIDE.search(row["title"]):
            items.setdefault(
                str(info["pmid"]),
                dict(
                    info,
                    title=row["title"],
                    abstractText=row["body"],
                    pubYear=row["since"][:4],
                    library_receipt=row["receipt"],
                ),
            )
    dictionary = {
        k: [dict(name=k, id=v)]
        for k, v in links._search_terms(store.active()).items()
        if v.startswith("CHEMBL") and re.fullmatch("[a-z]{6,40}", k)
    }
    for article in items.values():
        title = guide.norm(article.get("title"))
        authors = guide.norm(article.get("authorString"))
        pmid = str(article.get("pmid", ""))
        if not (pmid.isdigit() and guide.has(title, phrases) and guide.has(title + " " + authors, regions)):
            continue
        if guide.SECONDARY.search(title) or re.search(
            r"chatbot|adherence to|compliance with|impact of", title, re.I
        ):
            continue
        pmc = article.get("pmcid") or ""
        doc = dict(
            id=country + ":PMID:" + pmid,
            country=country,
            pmid=pmid,
            pmcid=pmc or None,
            title=title,
            url="https://pubmed.ncbi.nlm.nih.gov/" + pmid + "/",
            edition=article.get("curated_edition"),
            publication_date=article.get("curated_publication_date") or (article.get("journalInfo") or {}).get("issueDate") or article.get("pubYear"),
            source_date=article.get("curated_source_date") or article.get("firstPublicationDate"),
            checked_on=receipt.get("retrieved_at"),
            section="Abstract",
            authors=authors,
            access="publisher_abstract_index",
            status="needs_manual_review",
            scope="кандидат по названию или авторству",
            coverage="partial",
            receipt=article.get("library_receipt") or receipt.get("sha256"),
            curated_source_id=article.get("curated_source_id"),
            full_text_status="not_requested" if not full else "not_available_or_not_open_access",
            full_text_rights_status="not_checked" if not full else "not_confirmed",
        )
        docs.append(doc)
        sections = [("Abstract", guide.norm(article.get("abstractText")), None)]
        license_url = None
        if (
            full
            and country in {"JP", "CN"}
            and len(docs) <= 5
            and re.fullmatch(r"PMC\d+", pmc)
            and article.get("isOpenAccess") == "Y"
        ):
            from urllib.parse import urlsplit
            from xml.etree import ElementTree as ET

            full_text_url = guide.EPMC + pmc + "/fullTextXML"

            def validate(raw, meta):
                final = urlsplit(meta.get("final", full_text_url))
                if final.scheme != "https" or final.netloc.lower() != "www.ebi.ac.uk":
                    raise ValueError("Unexpected full-text response host")
                try:
                    checked_article(raw, pmid)
                except ParseError as exc:
                    raise ValueError("Invalid article XML") from exc

            try:
                raw, meta = net.read(
                    full_text_url,
                    validate,
                    ttl=30 * 86400,
                    limit=8_000_000,
                )
                xml, license_url = checked_article(raw, pmid)
                if xml.find("./body") is None:
                    raise ValueError("Full-text article body missing")
                doc.update(
                    full_text_source=meta,
                    full_text_url=full_text_url,
                    checked_on=meta.get("retrieved_at") or doc.get("checked_on"),
                    full_text_sha256=meta.get("sha256"),
                    full_text_license=license_url,
                    full_text_status="found",
                    full_text_rights_status="article_license_verified",
                    access="public_full_text_xml",
                )
                sections = []
                for sec in xml.findall(".//body//sec"):
                    head = " ".join(sec.findtext("title", "").split()) or sec.get("id")
                    if head:
                        sections.extend(
                            (head, " ".join(p.itertext()), sec.get("id") or p.get("id"))
                            for p in sec.findall("p")
                        )
                if not sections:
                    sections = [("Full text body", " ".join(xml.find("./body").itertext()), None)]
            except (OSError, ValueError, ET.ParseError) as exc:
                doc["full_text_status"] = "source_unavailable" if isinstance(exc, OSError) else "needs_manual_review"
                if isinstance(exc, OSError):
                    from radar.commercial.sources import source_failure_kind
                    doc["full_text_source_outcome"] = source_failure_kind(exc)
                doc["full_text_error"] = str(exc)[:160]
                doc["full_text_rights_status"] = "not_confirmed"
        mentioned = set()
        for paragraph_number, (area, body, section_id) in enumerate(sections, 1):
            for sentence_number, sentence in enumerate(us.sentences(body), 1):
                found = guide.extract(
                    sentence, title + " " + area, us.terms(selected["family_name_en"]), dictionary
                )
                if not found:
                    continue
                names = [x["name"] for x in found["drug_mentions"]]
                mentioned.update(names)
                display = guide.display_fields(sentence, found["target"], found["drug_mentions"], license_url)
                has_full_text = doc.get("full_text_status") == "found"
                candidates.append(
                    dict(
                        doc_id=doc["id"],
                        section=area,
                        source_url=doc.get("full_text_url") or doc["url"],
                        original=" / ".join(names),
                        inns=names,
                        polarity=None,
                        review_status="machine_extracted_needs_clinical_review" if has_full_text else "needs_manual_review",
                        timing=dict(edition=doc["edition"]),
                        consumer_drug_projection_allowed=False,
                        locator=dict(
                            pmid=pmid,
                            pmcid=pmc or None,
                            paragraph=paragraph_number,
                            sentence=sentence_number,
                            section_id=section_id,
                            sentence_sha256=hashlib.sha256(sentence.encode()).hexdigest(),
                            full_text_sha256=doc.get("full_text_sha256"),
                        ),
                        statement="Explicit treatment-directive candidate; verify the exact cohort, treatment position and complete regimen in the source.",
                        cohort=display["cohort"],
                        line=None,
                        line_status="not_extracted",
                        regimen_mentions=display["regimen_mentions"],
                        fragment=display["fragment"],
                        fragment_status=display["fragment_status"],
                        source_status="found" if has_full_text else "found_metadata_only",
                    )
                )
        doc["candidate_medicines"] = sorted(mentioned)
    receipt.update(
        candidates=len(docs),
        total=(data or {}).get("hitCount"),
        full_text_found=sum(d.get("full_text_status") == "found" for d in docs),
        full_text_review_required=sum(d.get("full_text_status") == "needs_manual_review" for d in docs),
        full_text_unavailable=sum(d.get("full_text_status") == "source_unavailable" for d in docs),
    )
    return dict(documents=docs, guideline_candidates=candidates, discovery=dict(sources=[receipt]))

def personal(store, code, pages):
    for r in links.records(store, kind="therapy"):
        d = r["details"]
        if d["icd10"] != code:
            continue
        page = pages[d["country"]]
        ident = r["source"] + ":" + r["id"]
        page["documents"].append(
            dict(
                id=ident,
                title=r["title"],
                country=d["country"],
                edition=d["edition"],
                url=r["url"],
                status="needs_manual_review",
                access="user_import",
            )
        )
        page["recommendations"].append(
            dict(
                doc_id=ident,
                original=d.get("inn") or r["title"],
                section=d["section"],
                statement=d["statement"],
                receipt=r["receipt"],
                country=d["country"],
                review_status="needs_manual_review",
                polarity=d.get("polarity") or None,
                inns=[d["inn"]] if d.get("inn") else [],
                source_url=r["url"],
                timing=dict(edition=d["edition"]),
                consumer_drug_projection_allowed=False,
            )
        )





def _missing_evidence(unit, country, reason):
    return {"value": None, "unit": unit, "status": "missing", "country": country,
            "date": None, "source": None, "method": None, "reason": reason}


def _guideline_mention_fact(field, row, page, documents=None):
    """Keep guideline recommendation distinct from label and machine-extracted mention."""
    documents = documents or {d.get("id"): d for d in page.get("documents", [])}
    polarity = row.get("polarity")
    guideline_fields = {"recommendations", "guideline_evidence", "guideline_candidates", "modality_evidence"}
    if field not in guideline_fields or polarity not in {"positive", "negative"}:
        reason = ("Product-label indication is not a clinical-guideline recommendation."
                  if field == "therapy_evidence" else
                  "No explicit positive/negative recommendation was extracted for this row.")
        return _missing_evidence("guideline_mention", page.get("country"), reason)
    doc = documents.get(row.get("doc_id"), {})
    reviewed = row.get("review_status") in {"reviewed", "source_reviewed", "verified", "indexed_verified"}
    return {
        "value": "positive_recommendation" if polarity == "positive" else "negative_recommendation",
        "unit": "guideline_mention", "status": "verified" if reviewed else "benchmark",
        "country": page.get("country"), "date": doc.get("edition") or (row.get("timing") or {}).get("edition"),
        "source": {"url": row.get("source_url") or doc.get("url"), "document_id": row.get("doc_id"),
                   "section": row.get("section"), "receipt": row.get("receipt")},
        "method": "Explicit polarity from a guideline evidence row; source and review state are preserved.",
        "reason": None if reviewed else "Source-backed candidate/extraction; clinical review is still required.",
        "review_status": row.get("review_status"),
    }


def _registration_fact(store, country, name, page, *, grls_lookup=None):
    """Country-specific registration evidence; absence is never promoted to not-registered."""
    if country == "RU":
        try:
            lookup = grls_lookup or links.grls_adapter(store)
            result = lookup(name)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            return _missing_evidence("registration_status", country,
                                     "GRLS snapshot could not be checked: " + str(exc)[:140])
        source = {"url": result.get("source_url"), "receipt": result.get("receipt"),
                  "sha256": result.get("sha256"), "as_of": result.get("as_of")}
        if result.get("status") != "snapshot_parsed":
            return {**_missing_evidence("registration_status", country,
                    "No valid current GRLS snapshot is available; registration remains unknown."),
                    "source": source, "method": "Exact INN lookup in the imported GRLS snapshot."}
        def exact_inn_rows(rows):
            return [row for row in rows if isinstance(row, dict)
                    and links.key(str(row.get("inn") or row.get("international_name") or
                                        row.get("generic_name") or "")) == links.key(name)]
        active = exact_inn_rows(result.get("products") or [])
        matched = exact_inn_rows(result.get("status_products") or [])
        if active:
            return {"value": "registered_active", "unit": "registration_status",
                    "status": "verified", "country": country, "date": result.get("as_of"),
                    "source": source,
                    "method": "Exact INN field match to active registration rows in the checked GRLS snapshot.",
                    "records": [{"registration": x.get("registration"), "product": x.get("product"),
                                 "registered": x.get("registered"), "status": x.get("status"),
                                 "holder": x.get("holder")} for x in active]}
        if matched:
            return {"value": "not_currently_active_in_checked_snapshot", "unit": "registration_status",
                    "status": "verified", "country": country, "date": result.get("as_of"),
                    "source": source,
                    "method": "Exact INN field match to non-active/historical rows in the checked GRLS snapshot.",
                    "records": [{"registration": x.get("registration"), "product": x.get("product"),
                                 "registered": x.get("registered"), "status": x.get("status"),
                                 "cancellation": x.get("cancellation")} for x in matched]}
        return {**_missing_evidence("registration_status", country,
                "No exact INN match in the checked GRLS snapshot; this is not proof of no registration."),
                "date": result.get("as_of"), "source": source,
                "method": "Exact INN lookup in a validated GRLS snapshot."}

    if country == "US":
        documents = {d.get("id"): d for d in page.get("documents", [])}
        for item in page.get("therapy_evidence", []):
            names = (item.get("generic_names") or []) + (item.get("active_substances") or [])
            if not any(links.key(x) == links.key(name) for x in names if isinstance(x, str)):
                continue
            doc = documents.get(item.get("doc_id"), {})
            applications = doc.get("applications") or []
            if applications:
                return {"value": "FDA_application_number_listed", "unit": "regulatory_application",
                        "status": "benchmark", "country": country,
                        "date": doc.get("edition") or (item.get("timing") or {}).get("edition"),
                        "source": {"url": doc.get("url") or item.get("source_url"),
                                   "document_id": item.get("doc_id"), "applications": applications},
                        "method": "FDA SPL label lists an NDA/BLA/ANDA application number.",
                        "reason": "An SPL application number is not an independent current Drugs@FDA approval-status check."}
        return _missing_evidence("registration_status", country,
                                 "No exact FDA application/approval evidence was attached to this therapy row.")

    if country in {"JP", "CN"}:
        source_id = "pmda" if country == "JP" else "cde"
        try:
            records = list(links.records(store, source_id, "registration"))
        except (OSError, ValueError, KeyError, TypeError):
            records = []
        matched = []
        for record in records:
            details = record.get("details") or {}
            names = []
            for field in ("inn", "generic_name", "active_ingredient", "ingredient", "international_name"):
                value = details.get(field)
                names.extend(value if isinstance(value, list) else [value] if isinstance(value, str) else [])
            if any(links.key(x) == links.key(name) for x in names):
                matched.append(record)
        if matched:
            active = [r for r in matched if str((r.get("details") or {}).get("registration_status") or
                                                 (r.get("details") or {}).get("status") or "").casefold()
                      in {"active", "approved", "registered", "valid"}]
            selected = active or matched
            first = selected[0]
            details = first.get("details") or {}
            return {"value": "registered_active" if active else "registration_record_present",
                    "unit": "registration_status", "status": "verified" if active else "benchmark",
                    "country": country, "date": details.get("source_date") or first.get("since"),
                    "source": {"url": first.get("url"), "receipt": first.get("receipt"),
                               "source": source_id},
                    "method": "Exact ingredient match in the locally connected official product-register records.",
                    "records": [dict(id=x.get("id"), title=x.get("title"),
                                     status=(x.get("details") or {}).get("registration_status") or
                                            (x.get("details") or {}).get("status")) for x in selected]}
        return _missing_evidence("registration_status", country,
                                 "No exact ingredient match in connected PMDA/CDE registration records; absence is not proof of no registration.")

    return _missing_evidence("registration_status", country,
                             "No country-specific product-registration adapter is connected for this country.")


def _market_availability_fact(country, name, price_records=()):
    """Price ceilings/procurement are market signals, not proof of current supply."""
    signals = []
    if country == "RU":
        for record in price_records:
            details = record.get("details") or {}
            if links.key(str(details.get("inn") or "")) != links.key(name):
                continue
            signals.append({
                "value": details.get("ceiling_rub_ex_vat"), "unit": "RUB_per_pack_ex_vat",
                "status": "benchmark", "country": country,
                "date": details.get("effective_raw") or details.get("source_date") or record.get("since"),
                "source": {"url": record.get("url"), "receipt": record.get("receipt")},
                "method": "Exact INN match in an imported registered-price record; ceiling is not net price, sales or stock.",
            })
    availability = _missing_evidence(
        "commercial_availability", country,
        "No direct dated sales, stock or distribution evidence. Guideline mention, registration and a price ceiling do not establish current market availability.",
    )
    return availability, signals


def attach(page, store):
    folder = store.active()
    country = page.get("country")
    documents = {d.get("id"): d for d in page.get("documents", [])}
    grls_lookup = links.grls_adapter(store) if country == "RU" else None
    try:
        price_records = list(links.records(store, "prices", "price")) if country == "RU" else []
    except (OSError, ValueError, KeyError, TypeError):
        price_records = []
    for field in FIELDS:
        for r in page.get(field, []):
            names = r.get("inns") or r.get("regimen_mentions") or r.get("active_substances") or []
            names = list(dict.fromkeys(x for x in names if isinstance(x, str) and x.strip()))
            r["catalog_links"] = [links.links_for(folder, name) for name in names]
            r["guideline_mention"] = _guideline_mention_fact(field, r, page, documents)
            registration = []
            availability = []
            signals = []
            for name in names:
                registration_fact = _registration_fact(store, country, name, page, grls_lookup=grls_lookup)
                registration_fact["inn"] = name
                registration.append(registration_fact)
                availability_fact, price_signals = _market_availability_fact(country, name, price_records)
                availability_fact["inn"] = name
                availability.append(availability_fact)
                for signal in price_signals:
                    signal["inn"] = name
                    signals.append(signal)
            r["registration_evidence"] = registration
            r["market_availability"] = availability
            r["market_signals"] = signals
    page["documents"] = list({d["id"]: d for d in page["documents"]}.values())
    checks = page.get("discovery", {}).get("sources", [])
    good = sum(len(page.get(k, [])) for k in FIELDS[:4])
    # Normalize legacy adapter receipts before exposing them through the API.
    # A missing status is never silently treated as a successful search.
    for receipt in checks:
        if not isinstance(receipt, dict) or receipt.get("source") == "Wikidata translation candidates":
            continue
        source = str(receipt.get("source") or "")
        state = receipt.get("status")
        checked_count = receipt.get("checked") or 0
        matched_count = receipt.get("matched") or 0
        total = receipt.get("total")
        if state == "no_matches" or (state == "found" and total == 0 and "Europe PMC" in source):
            receipt["status"] = "not_found_in_checked_search"
        elif state == "checked_bounded":
            receipt["status"] = "found" if matched_count else "not_found_in_checked_search"
        elif not state:
            if matched_count:
                receipt["status"] = "found"
            elif checked_count or total == 0:
                receipt["status"] = "not_found_in_checked_search"
            else:
                receipt["status"] = "needs_manual_review"
                receipt.setdefault("reason", "Source receipt had no explicit status or completed-search count.")

    source_checks = [
        x for x in checks
        if x.get("source") != "Wikidata translation candidates"
        and x.get("status") != "not_requested"
    ]
    source_statuses = {x.get("status") for x in source_checks}
    checked = bool(source_statuses & {"found", "not_found_in_checked_search", "local_checked", "checked"})
    unavailable = "source_unavailable" in source_statuses
    manual = bool(source_statuses & {"needs_manual_review", "found_metadata_only"})
    status = (
        "found" if good else
        "needs_manual_review" if page["documents"] or manual else
        "partial" if "partial" in source_statuses or (checked and unavailable) else
        "source_unavailable" if unavailable else
        "not_found_in_checked_search" if checked else
        "needs_manual_review"
    )
    page.update(
        status=status,
        coverage="partial" if page["documents"] or good else "none",
        status_counts={
            k: sum(d.get("status") == k for d in page["documents"])
            for k in ("found", "needs_manual_review", "source_unavailable")
        },
        source_status_counts={
            k: sum(x.get("status") == k for x in source_checks)
            for k in ("found", "found_metadata_only", "not_found_in_checked_search", "needs_manual_review", "source_unavailable", "partial")
        },
        gap_reason=None if good else "Подтверждённых назначений в проверенной части источников нет.",
    )
    counters = va_guidelines.coverage(page)
    page["guideline_coverage"] = counters
    page["guideline_gap_reason"] = (
        None if counters["indexed_reviewed"]
        else "Найдены положения источника; клиническая проверка и актуальность не подтверждены."
        if counters["source_checked"] or counters["machine_extracted"] or counters["modality_evidence"]
        else "Подтверждённых клинических рекомендаций нет; инструкции и кандидаты не заменяют их."
    )
    if page["country"] in ("CN", "JP"):
        if not good and any(r.get("reason") == "rights_permission_required" for r in checks):
            page["gap_reason"] = "Ограничение прав на автоматическое использование каталога; доступны разрешённые локальные документы и независимые источники."
        page["scope"] = (
            "Поиск публикаций и разрешённых метаданных национальных каталогов, локальные документы. Полнота каталога и применимость терапии не подтверждены."
        )


def read_index(store):
    path = store.home / "therapy_map_index.json"
    return json.loads(path.read_bytes()) if path.exists() else {}


def cache_version(store):
    has_authorized = (store.home / "authorized_guidelines" / "manifest.json").exists()
    return "official-asia-v9:" + links.fingerprint(store, INPUTS) + (":authorized-local" if has_authorized else "")


def population_context(store, net, selected):
    from radar.commercial import cohort_discovery, cohort_reference, official_statistics
    from .commerce import bundle

    evidence = bundle(store, store.home / "cache" / "commercial")
    code = selected["code"]
    names = [selected[field] for field in ("name_en", "name_ru") if selected.get(field)]
    search = {"status": "not_requested", "documents": [], "searches": []}
    if names:
        net.stage("Когортные публикации · " + code)
        try:
            search = cohort_discovery.discover(Client(store, net), names[0], aliases=names[1:])
        except ValueError:
            search["status"] = "needs_manual_review"
        except (SourceError, OSError) as exc:
            from radar.commercial.sources import source_failure_kind
            search = dict(
                status="source_unavailable",
                documents=[],
                searches=[],
                source_outcome=source_failure_kind(exc),
                reason=str(exc)[:180],
                usable_in_financial_model=False,
            )
    return dict(
        literature=search,
        reference_observations=cohort_reference.matching(evidence["reference_records"], code, icd.key),
        official_statistics=official_statistics.matching(evidence["official_statistics_records"], code, icd.key),
    )


def configure_therapy_literature_budget(net):
    """Bound Europe PMC search and fullTextXML work while preserving cache-first reads."""
    if net.live:
        net.limit_optional_literature(
            seconds=45, attempt_timeout=8, full_text_seconds=45, full_text_attempt_timeout=12
        )


def build(store, request, job):
    net = Network(store, request.live and request.icd_consent, job)
    configure_therapy_literature_budget(net)
    authorized_root = store.home / "authorized_guidelines"
    has_authorized = (authorized_root / "manifest.json").exists()
    version = cache_version(store)
    personal_index = read_index(store)
    index = library.team_index(store)

    @cache
    def load_reference():
        return reference(store, net)

    job.progress("Идентификация нозологии по МКБ-10")
    resolution = resolve(store, net, request, index, load_reference=load_reference)
    job.progress("Идентификация нозологии завершена")
    s = resolution.get("selected")
    result = engine.build(request.query, index=index, selection=request.selection, discover_missing=False)
    if not s:
        result.update(resolution=resolution, sources=list(net.log.values()))
        return result
    if "family_code" not in s:
        s = result["resolution"]["selected"]
    else:
        result["resolution"] = resolution
    code = s["code"]
    job.progress("Подготовка локальной карты и клинических фактов · " + code)
    old = personal_index.get("maps", {}).get(code)
    if old and not net.live and not has_authorized and old.get("version") == version:
        return dict(old, mode="personal_cache", resolution=result["resolution"],
                    population_context=population_context(store, net, s))
    pages = {p["country"]: p for p in result["countries"]}
    personal(store, code, pages)
    # Edition facts are independent of language resolution and network success.
    # Keep them separate from the old reviewed map and never promote to approval.
    for country, source in (
        ("RU", ru_guideline_facts),
        ("US", va_guidelines),
        ("US", us_guideline_facts),
        ("JP", jp_guideline_facts),
        ("CN", cn_guideline_facts),
    ):
        docs, rows = source.checked_facts(s)
        if country == "JP":
            if code == "N18":
                job.preview("N18 · локальные CQ", {
                    "document_ids": [doc.get("id") for doc in docs],
                    "rows": [
                        {
                            "doc_id": row.get("doc_id"),
                            "locator": row.get("locator"),
                            "review_status": row.get("review_status"),
                            "line_status": row.get("line_status"),
                        }
                        for row in rows
                    ],
                })
            for doc in docs:
                if doc.get("full_text_status") == "public_full_text_available_pending_runtime_fetch":
                    if request.full_text:
                        job.progress("Europe PMC fullTextXML · " + str(doc.get("pmcid") or "curated record"))
                        fetch_curated_oa_full_text(doc, net)
                        job.preview("N18 · curated full text", {
                            "pmid": doc.get("pmid"),
                            "pmcid": doc.get("pmcid"),
                            "status": doc.get("full_text_status"),
                            "source_outcome": doc.get("full_text_source_outcome"),
                            "sha256": doc.get("full_text_sha256"),
                            "license": doc.get("full_text_license"),
                            "error": doc.get("full_text_error"),
                            "source": {
                                key: doc.get("full_text_source", {}).get(key)
                                for key in ("url", "status", "source_outcome", "error", "sha256", "retrieved_at")
                                if doc.get("full_text_source", {}).get(key) is not None
                            },
                        })
                        job.progress("Europe PMC fullTextXML завершён · " + str(doc.get("pmcid") or "curated record"))
                    else:
                        doc["full_text_status"] = "not_requested"
            for doc in docs:
                if doc.get("pmcid") and doc.get("full_text_source"):
                    receipt = doc["full_text_source"]
                    pages[country].setdefault("discovery", {}).setdefault("sources", []).append(
                        dict(
                            source="Europe PMC full text · " + str(doc.get("pmcid")),
                            status=receipt.get("status") or doc.get("full_text_status"),
                            checked=1,
                            matched=int(doc.get("full_text_status") == "found"),
                            total=1,
                            query_url=doc.get("full_text_url") or receipt.get("url"),
                            sha256=doc.get("full_text_sha256") or receipt.get("sha256"),
                            reason=doc.get("full_text_error") or receipt.get("error"),
                            source_outcome=doc.get("full_text_source_outcome") or receipt.get("source_outcome"),
                        )
                    )
        pages[country]["documents"].extend(docs)
        pages[country].setdefault("guideline_evidence", []).extend(rows)
        if docs:
            pages[country].setdefault("discovery", {}).setdefault("sources", []).append(
                dict(
                    source=getattr(source, "SOURCE_NAME", source.__name__),
                    status="found" if rows else "found_metadata_only",
                    checked=len(docs), matched=len(docs), total=len(docs),
                    query_url=docs[0].get("url"),
                    reason="Manual source check of document metadata; clinical review/currentness not established",
                    source_receipt=dict(
                        checked_on=docs[0].get("checked_on"),
                        access=docs[0].get("access"),
                        metadata_only=not bool(rows),
                    ),
                )
            )
    def russian_guidelines():
        from radar.ru_directive_names import NameIndex
        en, ru, sources = load_reference()
        names = NameIndex(en, ru, sources)
        return guidelines.russian(store, s, net, name_index=names)

    jobs = [("RU", "Рекомендации Минздрава", russian_guidelines)]
    jobs.extend(
        (country, "Разрешённые локальные документы", partial(load_authorized_asia, authorized_root, s, country))
        for country in ("JP", "CN")
    )
    if s.get("family_name_en"):
        jobs.extend(
            [
                ("US", "openFDA", lambda: labels(s, net)),
                ("US", "DailyMed", lambda: spl.discover(store, s, net)),
                ("US", "Рекомендации США", lambda: primary(s, net, request.full_text)),
                ("US", "Каталог VA/DoD", lambda: va_catalogue(s, net)),
            ]
        )
        jobs.extend(
            (country, "Europe PMC", partial(regional, country, s, net, store, request.full_text))
            for country in NATIONS
        )
        jobs.extend(
            (country, "Национальные каталоги", partial(official_asia, country, s, net))
            for country in ("JP", "CN")
        )
    else:
        result["language_warning"] = (
            "Без английского названия из МКБ-10 внешний поиск США, Японии и Китая не выполнен."
        )
    # Optional access verification of the original indexed pages stays separate.
    if net.live and request.operation == "check-documents":
        for p in pages.values():
            for doc in p["documents"]:
                if doc.get("access") == "user_import":
                    continue
                job.progress("Проверяю документ " + doc["id"])
                markers = [
                    r.get("live_marker", r["original"])
                    for r in p["recommendations"]
                    if r["doc_id"] == doc["id"]
                ]
                doc["live_check"] = engine.probe(doc["url"], markers)
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks = {pool.submit(fn): (country, label) for country, label, fn in jobs}
        for f in as_completed(tasks):
            country, label = tasks[f]
            page = pages[country]
            try:
                found = f.result()
            except SourceError as exc:
                from radar.commercial.sources import source_failure_kind
                found = dict(
                    discovery=dict(
                        sources=[dict(
                            source=label,
                            status="source_unavailable",
                            source_outcome=source_failure_kind(exc),
                            error=str(exc)[:180],
                        )]
                    )
                )
            except (ValueError, OSError, KeyError, TypeError) as exc:
                found = dict(
                    discovery=dict(
                        sources=[dict(source=label, status="source_unavailable", error=str(exc)[:180])]
                    )
                )
            for name in (*FIELDS, "documents"):
                page.setdefault(name, []).extend(found.get(name, []))
            page.setdefault("discovery", {}).setdefault("sources", []).extend(
                found.get("discovery", {}).get("sources", [])
            )
            receipts = found.get("source_receipts") or (found.get("discovery", {}).get("sources", []) if label == "Разрешённые локальные документы" else [])
            if receipts:
                page.setdefault("source_receipts", []).extend(receipts)
            job.progress(country + " · " + label + " · этап завершён")
            job.preview(country + " · " + label, found)
    for p in pages.values():
        attach(p, store)
    context = population_context(store, net, s)
    job.preview("Когортные публикации · " + code, context.get("literature", {}))
    result.update(
        mode="local_and_discovery",
        catalog=links.series(store),
        version=version,
        updated=now(),
        sources=list(net.log.values()),
        population_context=context,
        literature_budget=(
            net.literature_budget_report()
            if getattr(net, "europe_pmc_budget", None) and hasattr(net, "literature_budget_report")
            else None
        ),
    )
    personal_index.update(index)
    personal_index.setdefault("maps", {})[code] = result
    job.commit(lambda: atomic(store.home / "therapy_map_index.json", personal_index))
    return result

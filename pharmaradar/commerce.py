"""Workspace adapters for the unchanged molecule, alternatives, review and finance engines."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import re

from radar import ru_access
from radar.commercial import (
    catboost,
    cohort_evidence,
    direct_review,
    identity_resolution as ids,
    molecule_dossier as dossier,
)
from . import catalog, connections as links, library_files, market, therapy, labels, ru_sources
from .network import Client, Network, bind, SourceError, now
from .packages import Problem


def safe(name):
    return bool(
        name
        and not links.internal(name)
        and not ids.ID.fullmatch(name)
        and not ids.NCT_ID.fullmatch(name)
        and len(name) <= 120
        and re.fullmatch(r"[\w '-]+", name)
        and links.reusable(name.lower())
    )


def identity(store, client, query, grls):
    # A study identifier is always resolved against its exact registry record;
    # a stale local synonym or product crosswalk must not bypass NCT validation.
    if isinstance(query, str) and ids.NCT_ID.fullmatch(query.strip()):
        return ids.resolve_trial_identifier(client, query)
    folder = store.active()
    hits = links.find(folder, query)
    external = None
    initial = dict(
        schema="pharmaradar.commercial.identity_resolution.v1",
        query=query,
        review_status="pending",
        status="unresolved",
        clinical_search_terms=[],
        catalog=links.series(store),
        catalog_candidates=hits,
    )
    from . import normalizer

    if (
        not hits
        and not links.internal(query)
        and not ids.CYRILLIC.search(query)
        and not ids.ID.fullmatch(query)
        and normalizer.state(store).get("ready")
    ):
        from .full_identity import inspect

        resolved = inspect(store, query, client.net.job)
        resolved.pop("date", None)
        initial["normalization"] = resolved
        if resolved.get("id"):
            hits = links.find(folder, resolved["id"])
        method = str(resolved.get("method") or "")
        if "conflict" in method or "ambiguous" in method:
            return dict(initial, status="ambiguous")
    if not hits:
        if links.internal(query):
            return dict(
                initial, reason="ID отсутствует в выбранном каталоге. Запрос во внешние сервисы не отправлен."
            )
        external = ids.resolve_molecule(
            client, query, grls_loader=grls,
            crosswalk_path=store.home / "russian_inn_crosswalk.json",
        )
        if not external.get("clinical_search_terms") or external.get("status") != "unique_source_candidate":
            return external
        exact = (external.get("chembl") or {}).get("exact") or []
        for term in [*(x["chembl_id"] for x in exact), *external["clinical_search_terms"]]:
            hits.extend(links.find(folder, term))
        hits = sorted(set(hits))
        if not hits:
            return external
    if len(hits) > 1:
        return dict(initial, status="ambiguous", catalog_candidates=hits, external_resolution=external)
    ident = hits[0]
    if external:
        exact = (external.get("chembl") or {}).get("exact") or []
        if ident.startswith("CHEMBL") and exact and ident != exact[0]["chembl_id"]:
            return dict(external, status="ambiguous", clinical_search_terms=[], catalog_candidates=hits)
    with catalog.read(folder) as db:
        name, data = db.execute("SELECT display,identity_data FROM molecule WHERE id=?", (ident,)).fetchone()
        card = json.loads(data)
        local = [
            dict(nct=n, **json.loads(e))
            for n, e in db.execute("SELECT study,evidence FROM link WHERE molecule=? ORDER BY study", (ident,))
        ]
    aliases = card.get("aliases", {})
    frequencies = Counter(
        raw for row in local for raw in row.get("raw_names", []) if raw in aliases and safe(raw)
    )
    # Prefer actual registry spelling of a code. Do not send internal IDs,
    # descriptions or strings from another substance as search terms.
    variants = sorted(frequencies, key=lambda s: (-frequencies[s], s))
    title_codes = sorted({x for row in local for x in row.get("title_codes") or []})
    preferred = next((v for v in [*variants, *title_codes] if dossier._key(v) == dossier._key(name)), name)
    terms = []
    for label in [preferred, name]:
        if safe(label) and dossier._key(label) not in {dossier._key(t) for t in terms}:
            if links.find(folder, label) == [ident]:
                terms.append(label)
        if len(terms) == 7:
            break
    # Additional synonym votes must come from the original normalizer, not from
    # a trial's arbitrary "other names" text (often arms, classes or mixtures).
    from . import normalizer, ingest

    ot = normalizer.dictionary(store.home) / "drug_molecule/00000000.parquet"
    verified = []
    if (
        ident.startswith("CHEMBL")
        and ot.exists()
        and ingest.files.hash_file(ot, client.net.job) == ingest.TARGETS["drug_molecule"]
    ):
        import polars as pl

        frame = pl.scan_parquet(ot).filter(pl.col("id") == ident).select("synonyms", "tradeNames").collect()
        for syns, brands in frame.iter_rows():
            verified.extend(
                x["label"]
                for x in (syns or []) + (brands or [])
                if x.get("source") == "ChEMBL" and x.get("label") and "component" not in x["label"].lower()
            )
        for label in verified:
            if (
                len(terms) < 7
                and safe(label)
                and dossier._key(label) not in {dossier._key(t) for t in terms}
                and set(links.find(folder, label)) <= {ident}
            ):
                terms.append(label)
    if external:
        # A local catalog join must not discard the source-confirmed international spelling.
        terms = external["clinical_search_terms"]
    if not terms or all(ids.CYRILLIC.search(t) for t in terms):
        if ids.CYRILLIC.search(query) and not external:
            return ids.resolve_molecule(client, query, grls_loader=grls,
                crosswalk_path=store.home / "russian_inn_crosswalk.json")
        return dict(initial, molecule_id=ident, reason="У ID нет безопасного однозначного имени для поиска.")
    russian_hint = (external or {}).get("russian_inn_candidate")
    if not russian_hint and ids.CYRILLIC.search(query):
        russian_hint = query
    registered = grls(russian_hint or terms[0], identity_lookup=True)
    russian = {
        links.key(p["inn"]): p["inn"]
        for p in (registered or {}).get("products", [])
        if isinstance(p, dict) and isinstance(p.get("inn"), str) and p["inn"].strip()
    }
    if not russian:
        for row in links.records(store, "prices", "price"):
            details = row.get("details") or {}
            inn = details.get("inn") if isinstance(details, dict) else None
            if isinstance(inn, str) and inn.strip() and links.key(terms[0]) in links.ru_keys(inn):
                russian[links.key(inn)] = inn
    candidate = list(russian.values())[0] if len(russian) == 1 else None
    ru_basis = "library" if candidate else None
    if not russian and russian_hint:
        candidate, ru_basis = russian_hint, "original_or_resolved_search_only"
    # A reversible search hint for an unregistered or unindexed Russian name.
    # It is never a substance bridge, a registration, or a confirmed net price.
    latin = terms[0].lower()
    if not russian and not candidate and ident.startswith("CHEMBL") and re.fullmatch("[a-z]{6,40}", latin):
        alphabet = {v: k for k, v in ids.RU.items() if len(v) == 1 and k != "э"}
        spelling = latin.removesuffix("e")
        if all(c in alphabet for c in spelling):
            candidate = "".join(alphabet[c] for c in spelling).capitalize()
            ru_basis = "transliteration_search_only"
    return dict(
        initial,
        status="local_catalog",
        molecule_id=ident,
        catalog_candidates=[ident],
        name=name,
        clinical_search_terms=terms,
        search_query=terms[0],
        raw_names=variants,
        confirmed_reference_names=verified,
        source=card.get("source"),
        grls=registered,
        external_resolution=external,
        russian_inn_candidate=candidate,
        russian_inn_basis=ru_basis,
        russian_name_candidates=[dict(inn=n) for n in sorted(russian.values())],
        local_studies=[
            dict(nct=r["nct"], role=r["role"], raw_names=r.get("raw_names"), method=r.get("method"))
            for r in local
        ],
        aliases=aliases,
        warning="Транслитерация и названия из протоколов используются для поиска. Требуется проверка МНН и формы.",
    )


def registry(client, program, page_size, identity, nct=None):
    report = catboost.discover_program(client, program, page_size)
    known = {r["nct"] for r in report["exact_matches"]}
    studies = identity.get("local_studies", [])
    # A user-specified NCT can be beyond every retrieved page or absent from
    # the local catalog. Fetch independently; verify the exact intervention.
    requested = nct.strip().upper() if isinstance(nct, str) else None
    if requested and not re.fullmatch(r"NCT[0-9]{8}", requested):
        raise ValueError("Expected NCT identifier")
    selected = [requested] if requested else []
    direct_checks = []
    if not known:
        selected.extend(r["nct"] for r in reversed(studies) if r["role"] == "investigational")
    for code in list(dict.fromkeys(selected))[:4]:
        if code in known:
            continue
        check = dict(nct=code, source=None, status="unconfirmed_intervention")
        try:
            snap = client.trial(code)
            check["source"] = snap.reference()
            names = [
                i["name"]
                for i in snap.payload["protocolSection"]["armsInterventionsModule"]["interventions"]
                if isinstance(i, dict) and i.get("name") and i.get("type") in {"DRUG", "BIOLOGICAL"}
            ]
            for term in program["search_terms"]:
                matches = [x for x in names if dossier._key(x) == dossier._key(term)]
                if matches:
                    card = catboost._trial_card(snap.payload, snap, term, matches)
                    if card and card["nct"] == code:
                        card["matched_search_terms"] = [term]
                        report["exact_matches"].append(card)
                        known.add(code)
                        check["status"] = "exact_drug_match"
                        report["candidate_matches"] = [
                            x for x in report["candidate_matches"] if x["nct"] != code
                        ]
                        break
        except (OSError, SourceError, KeyError, ValueError, TypeError) as exc:
            check.update(status="source_unavailable", error=str(exc))
        direct_checks.append(check)
    if direct_checks:
        report["direct_nct_checks"] = direct_checks
    return report


def bundle(store, cache):
    # Keep legacy personal cache inputs and reviewed files with their original
    # status. Missing optional data are reported without private research paths.
    out = cohort_evidence.load_bundle(
        cache, statistics_root=store.home / "official_statistics",
        allow_demo_records=(store.home / ".pharmaradar-demo-profile").is_file(),
    )
    if out.get("published_index", {}).get("status") == "unavailable":
        out["published_index"] = {"status": "not_installed"}
    for kind in ("published_cohorts", "cohort_input"):
        for entry in links.records(store, "europe_pmc", kind):
            raw = library_files.file(store, entry).read_bytes()
            data = json.loads(raw)
            ref = dict(status="loaded", sha256=entry["details"]["sha"], receipt=entry["receipt"])
            if kind == "published_cohorts" and library_files.pinned(raw, "cohorts"):
                out.update(published_records=data["records"], published_index=ref)
            elif kind == "cohort_input":
                # Retain independently imported evidence; conflicting observations are
                # evaluated at the exact cohort boundary, not overwritten silently.
                combined = [*out.get("records", []), *data["records"]]
                unique = {json.dumps(r, sort_keys=True, ensure_ascii=False): r for r in combined}
                receipts = out.get("import_receipts", [])
                if not receipts and out.get("source"):
                    receipts = [out["source"]]
                out.update(records=list(unique.values()), source=ref, status="loaded",
                           import_receipts=[*receipts, ref])
    from radar.commercial import cohort_reference
    receipts = []
    refs = {r["id"]: r for r in out.get("reference_records", [])}
    for entry in links.records(store, "europe_pmc", "cohort_reference"):
        try:
            raw = library_files.file(store, entry).read_bytes()
            rows, digest = cohort_reference.parse(raw)
            if digest != entry["details"]["sha"]:
                raise ValueError("reference receipt mismatch")
            collisions = set(refs) & {r["id"] for r in rows}
            if collisions:
                raise ValueError("reference ID conflicts with existing observations")
            refs.update({r["id"]: dict(r, provenance="operator_supplied_reference_not_independently_verified",
                                       import_receipt=entry["receipt"]) for r in rows})
            receipts.append(dict(status="loaded_reference_only", sha256=digest, receipt=entry["receipt"], records=len(rows)))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            receipts.append(dict(status="needs_manual_review", reason=type(exc).__name__))
    out["reference_records"] = list(refs.values())
    out.setdefault("reference_index", {})["local_receipts"] = receipts
    return out


def maps(store, condition):
    result = []
    version = therapy.cache_version(store)
    if version.endswith(":authorized-local"):
        return result
    for report in therapy.read_index(store).get("maps", {}).values():
        s = report["resolution"].get("selected") or {}
        names = [s.get("name_en"), s.get("name_ru"), s.get("code"), *s.get("aliases", [])]
        if s.get("name_en"):
            names.extend(therapy.us.terms(s["name_en"]))
        if links.key(condition) in {links.key(n) for n in names if n} and report["version"] == version:
            result.append(
                dict(
                    code=s["code"],
                    checked=report["updated"],
                    version=version,
                    countries=[
                        dict(country=c["country"], **{k: [r for r in c.get(k, []) if r.get("redistribution_allowed") is not False] for k in therapy.FIELDS})
                        for c in report["countries"]
                    ],
                )
            )
    return result



def russian_regimen_context(store, condition, target, net, *, selection=None):
    """Read official Russian guideline sources via the shared adapter, without writing therapy maps."""
    from types import SimpleNamespace
    from . import guidelines
    from radar.commercial.ru_regimen_candidates import from_report
    try:
        request = SimpleNamespace(query=condition, selection=selection)
        resolution = therapy.resolve(store, net, request, library_files.team_index(store))
        selected = resolution.get("selected")
        if resolution.get("status") != "resolved" or not selected:
            return dict(status="indication_unresolved", resolution=resolution, schedule_candidates=[], documents=[])
        selected = dict(selected)
        # The pinned reviewed index predates the independent resolver's shape.
        # Reuse therapy_map.build's explicit code/family normalization.
        if "code" not in selected:
            codes = selected.get("codes") or []
            if not codes:
                return dict(status="indication_unresolved", resolution=resolution, schedule_candidates=[], documents=[])
            family = codes[0].split(".")[0]
            requested = (resolution.get("classification") or {}).get("input_code") or family
            selected.update(code=requested, family_code=family, family_name_en=selected.get("name_en"),
                            family_name_ru=selected.get("name_ru"))
        selected.setdefault("family_code", selected["code"].split(".")[0])
        selected.setdefault("family_name_ru", selected.get("name_ru"))
        resolution = dict(resolution, selected=selected)
        report = guidelines.russian(store, selected, net)
        rows = from_report(report, target)
        documents = [dict(id=d.get("id"), url=d.get("url"), title=d.get("title"),
                          edition=d.get("edition"), match_basis=d.get("match_basis"),
                          check=d.get("official_pdf_check"))
                     for d in report.get("documents", [])]
        checked = [d for d in documents if (d.get("check") or {}).get("status") == "found_pdf"]
        return dict(status="review_required" if rows else "no_fixed_schedule_in_checked_documents" if checked else
                    "no_readable_document_in_checked_catalog" if documents else "no_catalog_match",
                    resolution=resolution, schedule_candidates=rows, documents=documents,
                    sources=(report.get("discovery") or {}).get("sources", []),
                    coverage="bounded", usable_in_financial_model=False)
    except (SourceError, OSError, KeyError, TypeError, ValueError, ImportError) as exc:
        return dict(status="source_unavailable", error=str(exc)[:180], schedule_candidates=[], documents=[])


def augment_alternatives(result, therapy_maps, grls, target_terms, *, max_registration_queries=12):
    """Read the source stream's country maps for any resolved indication.

    Non-projectable regimen/label/class rows remain separate context. Exact
    Russian INN observations can seed price research, never clinical equivalence.
    The same function is used during draft and offline review replay.
    """
    target = {links.key(t) for t in target_terms}
    candidates = result.get("candidates", [])
    seen = {(links.key(r.get("name")), r.get("role")) for r in candidates}
    receipts, context, registration_cache = [], [], {}
    def registration(inn, *, identity_lookup=False):
        cache_key = (inn, identity_lookup)
        if cache_key in registration_cache:
            return registration_cache[cache_key]
        if len(registration_cache) >= max_registration_queries:
            return dict(status="not_checked_bounded", products=None, source=None)
        try:
            raw = grls(inn, identity_lookup=identity_lookup)
            available = raw.get("status") in ("snapshot_parsed", "exact_inn_matches") or (
                raw.get("status") is None and bool(raw.get("as_of")))
            products = raw.get("products") or []
            exact = [p for p in products if links.key(p.get("inn")) == links.key(inn)]
            evidence = dict(status=("exact_inn_matches" if exact else
                "candidate_matches" if products and identity_lookup else
                "no_results_in_snapshot" if available else raw.get("status", "source_unavailable")),
                products=exact if not identity_lookup else products,
                source={k: raw.get(k) for k in ("source_url", "as_of", "sha256", "receipt")},
                authorized_indication=None)
        except (OSError, SourceError, ValueError, TypeError, KeyError) as exc:
            evidence = dict(status="source_unavailable", products=None, source=None, error=type(exc).__name__)
        registration_cache[cache_key] = evidence
        return evidence

    for report in therapy_maps:
        for country in report.get("countries", []):
            for r in country.get("recommendations", []):
                if not isinstance(r, dict):
                    continue
                # Explicitly preserve the source's non-projection and polarity.
                names = r.get("inns") or []
                if not isinstance(names, list):
                    names = []
                context.append(dict(country=country.get("country"), code=report.get("code"),
                    source_url=r.get("source_url"), edition=(r.get("timing") or {}).get("edition"),
                    section=r.get("section"), locator=r.get("locator"),
                    polarity=r.get("polarity"), inns=names,
                    regimen_mentions=r.get("regimen_mentions"), cohort=r.get("cohort"),
                    review_status=r.get("review_status"),
                    consumer_drug_projection_allowed=r.get("consumer_drug_projection_allowed"),
                    usable_in_model=False))
                if (country.get("country") != "RU" or r.get("polarity") != "positive"
                        or r.get("consumer_drug_projection_allowed") is not True
                        or len(names) != 1 or not isinstance(names[0], str)):
                    continue
                inn = names[0]
                if not ids.CYRILLIC.search(inn) or links.key(inn) in target:
                    continue
                if not (r.get("source_url") and (r.get("timing") or {}).get("edition") and
                        (r.get("section") or r.get("locator"))):
                    continue
                marker = (links.key(inn), "guideline_option")
                if marker in seen:
                    continue
                seen.add(marker)
                reg = registration(inn)
                candidates.append(dict(name=inn, identity_group_key=links.key(inn), ru_inn=inn,
                    role="guideline_option", indication=result["scope"]["indication"],
                    review_status="pending", applicability="unconfirmed",
                    applicability_reasons=["Review source cohort, line, severity and regimen; no clinical equivalence inferred"],
                    usable_in_model=False, russian_registration=reg,
                    registration_identifiers=sorted({p["registration"] for p in reg.get("products") or []
                                                     if p.get("registration")}),
                    evidence=[dict(nct=None, url=r["source_url"], source_date=(r.get("timing") or {}).get("edition"),
                        guideline_edition=(r.get("timing") or {}).get("edition"),
                        cohort_restrictions=r.get("cohort"), applicability="unconfirmed",
                        source=dict(url=r["source_url"], edition=(r.get("timing") or {}).get("edition"),
                                    receipt=r.get("receipt"), locator=r.get("locator") or r.get("section")),
                        basis=dict(section=r.get("section"), index_type="local_therapy_map",
                                   map_version=report.get("version")))]))
    # A registered name found from a protocol is useful even outside the manual
    # guideline index. A reversible transliteration is a candidate ONLY.
    for row in candidates:
        if row.get("ru_inn") or row.get("role") not in {
                "active_trial_comparator", "potential_market_alternative", "guideline_option"}:
            continue
        name = row.get("name")
        if not isinstance(name, str) or links.key(name) in target:
            continue
        if ids.CYRILLIC.search(name):
            report = registration(name)
            if report["status"] == "exact_inn_matches":
                row["ru_inn"] = name
                row["russian_registration"] = report
                row["russian_inn_basis"] = "literal_russian_protocol_name"
        else:
            report = registration(name, identity_lookup=True)
            row["russian_registration_candidates"] = report
            row["russian_inn_basis"] = "registration_candidate_not_identity"
    for (query, identity_lookup), evidence in registration_cache.items():
        receipts.append(dict(source="GRLS", query=query, identity_lookup=identity_lookup,
                             status=evidence["status"], receipt=evidence.get("source")))
    result["candidates"] = candidates
    result["therapy_map_context"] = context
    result["sources"] = [*result.get("sources", []), *receipts]
    return result


def run(store, op, job):
    is_review = op.kind == "review"
    net = Network(store, op.live and not is_review, job)
    net.retry_missing = op.operation == "retry-missing"
    client = Client(store, net)
    grls = links.grls_adapter(store)
    root = store.home / "cache"

    def resolve(c, q):
        from radar.commercial.registry_identity_hint import probe
        return probe(c, identity(store, c, q, grls))

    def alternatives(*a, **kw):
        result = dossier.search_alternatives(*a, grls_loader=grls, **kw)
        return augment_alternatives(result, maps(store, a[2]), grls, a[3])

    if is_review and op.operation == "regimen-evidence-review":
        from radar.commercial.regimen_candidates import pack_candidates, prepare_import
        from radar.commercial.preliminary_potential import price_anchors
        try:
            packet = json.loads(op.payload) if isinstance(op.payload, str) else op.payload
            if not op.query.strip() or not op.indication:
                raise ValueError("Explicit molecule and indication required")
            hit = resolve(client, op.query.strip())
            terms = hit["clinical_search_terms"]
            target = hit.get("russian_inn_candidate") or (
                op.query.strip() if ids.CYRILLIC.search(op.query) else (terms[0] if terms else None)
            )
            if not terms or not target:
                raise ValueError("Molecule search terms and a source-search target are required")
            job.progress("Повторная сверка инструкции и упаковки из локальной библиотеки")
            label_evidence = labels.molecule_label_context(store, terms, net, search_remote=True)
            schedules = [s for r in label_evidence["records"] for s in r.get("regimen_candidates", [])]
            ru = russian_regimen_context(store, op.indication, target, net, selection=getattr(op, "selection", None))
            schedules.extend(ru["schedule_candidates"])
            result = market.market(store, net, grls, target, root / "prices", True)
            packs = pack_candidates(price_anchors(dict(query=target, result=result), "target"))
            return prepare_import(schedules, packs, packet, op.indication)
        except (ValueError, KeyError, TypeError, OSError, SourceError) as exc:
            raise Problem("Схема терапии не подготовлена: " + str(exc)) from None

    if is_review and op.operation == "cohort-definition-review":
        from radar.commercial.cohort_evidence import prepare_definition_import
        try:
            packet = json.loads(op.payload) if isinstance(op.payload, str) else op.payload
            if not op.indication or not op.query.strip():
                raise ValueError("Explicit molecule and indication required")
            hit = resolve(client, op.query.strip())
            terms = hit.get("clinical_search_terms") or []
            target = hit.get("russian_inn_candidate") or (terms[0] if terms else None)
            if not target:
                raise ValueError("Molecule identity unresolved; resolve the molecule before defining its cohort")
            names = list(dict.fromkeys([*terms, target]))
            job.progress("Проверка экспертного определения целевой популяции")
            return prepare_definition_import(packet, resolved_names=names, indication=op.indication)
        except (ValueError, KeyError, TypeError, OSError, SourceError) as exc:
            raise Problem("Определение целевой когорты не подготовлено: " + str(exc)) from None

    if is_review and op.operation == "market-evidence-review":
        from radar.commercial.discovery import market_research
        from radar.commercial.numeric_evidence import prepare_import
        try:
            packet = json.loads(op.payload) if isinstance(op.payload, str) else op.payload
            if not op.indication or not op.query.strip():
                raise ValueError("Explicit molecule and indication required")
            hit = resolve(client, op.query.strip())
            terms = hit["clinical_search_terms"]
            if not terms:
                raise ValueError("Molecule identity unresolved")
            target = hit.get("russian_inn_candidate") or (
                op.query.strip() if ids.CYRILLIC.search(op.query) else terms[0]
            )
            names = list(dict.fromkeys([*terms, *([target] if ids.CYRILLIC.search(target) else [])]))
            job.progress("Повторная сверка численного доказательства из локального кеша")
            research = market_research(client, op.indication, names)
            return prepare_import(research, packet)
        except (ValueError, KeyError, TypeError, SourceError) as exc:
            raise Problem("Численное доказательство не подготовлено: " + str(exc)) from None

    if is_review:
        packet = json.loads(op.payload) if isinstance(op.payload, str) else op.payload

        def replay(c, p, s):
            return registry(c, p, s, packet.get("identity_resolution") or {}, packet.get("requested_nct"))

        try:
            return bind(
                direct_review.prepare_direct_review,
                resolve_molecule=resolve,
                discover_program=replay,
                search_alternatives=alternatives,
            )(packet, client, op.indication, op.nct)
        except ValueError:
            raise Problem("Досье не прошло повторную сверку. Проверь NCT, показание и версии данных.") from None
    if not op.query.strip():
        raise Problem("Укажи молекулу.")
    job.progress("Сверяю молекулу с активным каталогом")
    hit = resolve(client, op.query.strip())
    requested_nct = op.nct or hit.get("identifier_nct")
    terms = hit["clinical_search_terms"]
    if not terms:
        result = dossier.auto_collect_molecule(client, op.query, resolver=lambda *_: hit)
        # Preserve independently observed exact Russian registration even if the
        # international identity is unresolved. Do not select among substances.
        if hit.get("status") == "russian_name_candidate" and hit.get("russian_inn_candidate"):
            exact = [c for c in hit.get("russian_name_candidates", []) if c.get("match") == "literal"]
            if len(exact) == 1:
                target = hit["russian_inn_candidate"]
                item = dict(role="target", query=target, identity_status="russian_registration_only",
                            result=None, error=None)
                try:
                    item["result"] = market.market(store, net, grls, target, root / "prices", client.offline)
                except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
                    item["error"] = str(exc)
                result["russian_market_evidence"] = [item]
                result["access"] = access_context(store, target)
        access = list(links.records(store, "krug_dobra", "access_index"))
        def lookup_access_without_identity(name):
            if len(access) != 1:
                raise ValueError("Expected one current workspace access snapshot")
            entry = access[0]
            found = ru_access.search(name, index=library_files.file(store, entry), raw_only=True)
            if found["status"] in ("found", "not_found_in_checked_edition"):
                source = found["source"]
                if (source["sha256"] != entry["details"]["sha"]
                        or entry.get("since") not in ("", None, source["observed_on"])):
                    raise ValueError("Access snapshot receipt or observation date mismatch")
                source["library_receipt"] = entry["receipt"]
            return found
        literal_query = op.query.strip()
        source_query = hit.get("russian_inn_candidate") or literal_query
        source_identity_basis = hit.get("russian_inn_basis")
        if not source_identity_basis:
            source_identity_basis = "literal_russian_query" if re.search(r"[а-яё]", literal_query, re.I) else "unresolved_literal_query"
        result["ru_source_bundle"] = ru_sources.collect(
            source_query, grls_lookup=grls, access_lookup=lookup_access_without_identity if access else None,
            normalize=links.key, identity_basis=source_identity_basis,
        )
        result["access"] = result["ru_source_bundle"]["access_programs"][0]
        result["sources"] = list(net.log.values())
        return result
    job.preview(
        "Молекула и исследования",
        dict(
            name=terms[0],
            terms=terms,
            id=hit.get("molecule_id"),
            catalog=hit.get("catalog"),
            local_studies=hit.get("local_studies", []),
        ),
    )
    stages = {
        "identity": "Идентификация",
        "registry": "ClinicalTrials.gov",
        "global_literature": "Europe PMC · публикации о молекуле",
        "cohort_literature": "Europe PMC · популяционные исследования",
        "indication_classification": "МКБ-10 · классификация показания",
        "indication": "Показание",
        "russian_market": "ГРЛС и реестр цен",
    }

    def progress(e):
        seq = f" {e['index']}/{e['total']}" if e.get("total") else ""
        net.stage(
            stages.get(e["stage"], e["stage"])
            + seq
            + " · "
            + str(e.get("condition") or e.get("query") or e["status"])
        )

    # ICD classification is local/cache-only unless the user granted the
    # existing ICD/RU-guideline network consent. It is a disease-code join,
    # never a patient-count or eligibility assertion.
    ru_consent = getattr(op, "icd_consent", False)
    ru_net = Network(store, net.live and ru_consent, job)

    def resolve_indication_codes(condition):
        from types import SimpleNamespace
        try:
            resolved = therapy.resolve(store, ru_net,
                SimpleNamespace(query=condition, selection=None), library_files.team_index(store))
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            return {"status": "source_unavailable", "codes": [],
                    "reason": type(exc).__name__, "source": None}
        selected = resolved.get("selected") or {}
        codes = selected.get("codes") or ([selected.get("code")] if selected.get("code") else [])
        if isinstance(codes, str):
            codes = [codes]
        return {"status": resolved.get("status", "unknown"),
                "codes": [c for c in codes if isinstance(c, str)],
                "selected": {k: selected.get(k) for k in ("code", "codes", "name_ru", "name_en") if selected.get(k)},
                "source": (resolved.get("classification") or {}).get("sources"),
                "method": "ICD-10 code resolution through the existing Russian/WHO classification resolver; no population inference."}

    def search(c, p, size):
        result = registry(c, p, size, hit, requested_nct)
        job.preview(
            "Проверенные протоколы",
            [{k: r[k] for k in ("title", "url", "phases", "nct")} for r in result["exact_matches"]],
        )
        return result

    def discover(*a, **kw):
        net.stage("Публикации · " + kw["focus_condition"] + " · " + str(a[1]))
        result = dossier.discover(*a, **kw)
        job.preview(kw["focus_condition"], dict(nct=result["cohort"]["nct"], searches=result["searches"]))
        return result

    from radar.commercial.cohort_discovery import discover as discover_cohorts
    from radar.oa_guideline_rights import checked_article
    def load_cohort_article(pmid, pmcid):
        if not re.fullmatch(r"PMC\d+", pmcid):
            raise ValueError("Invalid PMCID")
        from urllib.parse import urlsplit
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/" + pmcid + "/fullTextXML"
        def verify(raw, meta):
            final = urlsplit(meta.get("final", url))
            if final.scheme != "https" or final.netloc != "www.ebi.ac.uk":
                raise ValueError("Unexpected full-text response host")
            checked_article(raw, pmid)
        raw, receipt = net.read(url, verify, ttl=30 * 86400, limit=8_000_000)
        xml, license_url = checked_article(raw, pmid)
        return xml, license_url, receipt
    def cohort_search(c, condition, *, aliases=()):
        net.stage("Когортные публикации · " + condition)
        found = discover_cohorts(c, condition, aliases=aliases,
                                 article_loader=load_cohort_article if op.full_text else None)
        found["full_text_requested"] = bool(op.full_text)
        job.preview("Когортные публикации · " + condition, dict(status=found["status"],
                    documents=len(found["documents"]), candidates=len(found["candidates"]), searches=found["searches"]))
        return found

    target = hit.get("russian_inn_candidate") or terms[0]
    # Independent tasks. The existing engine receives the exact same checksummed
    # page on replay. A failed source never substitutes a comparator's price.
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = {}

        def select(groups, limit):
            chosen, deferred = dossier.select_distinct(groups, limit)
            for group in chosen:
                options = [t for t in group["trials"] if not requested_nct or t["nct"] == requested_nct.upper()]
                if not options:
                    continue
                code = max(options, key=dossier._priority)["nct"]
                condition = group["condition"]
                futures[code, condition] = pool.submit(
                    discover,
                    client,
                    code,
                    20,
                    6,
                    molecule_terms=terms,
                    focus_condition=condition,
                    focus_aliases=(),
                )
            return chosen, deferred

        def prepared(c, code, *args, **kwargs):
            future = futures.get((code, kwargs["focus_condition"]))
            return future.result() if future else discover(c, code, *args, **kwargs)

        collect = bind(
            dossier.collect_molecule,
            discover_program=search,
            select_distinct=select,
            discover=prepared,
            search_alternatives=alternatives,
            load_bundle=lambda cache: bundle(store, cache),
        )
        price = pool.submit(market.market, store, net, grls, target, root / "prices", client.offline)
        related = pool.submit(links.related, store, hit.get("molecule_id"), job.progress)

        def global_search():
            net.stage("Публикации о " + terms[0])
            try:
                snap = client.literature(dossier.plan({"conditions": []}, molecule_terms=terms)[0]["query"], 20)
                job.preview(
                    "Публикации Europe PMC", dict(total=snap.payload.get("hitCount"), ref=snap.reference())
                )
            except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError):
                pass

        global_task = pool.submit(global_search)

        def get_market(name, cache, offline):
            if name == target:
                return price.result()
            return market.market(store, net, grls, name, cache, offline)

        result = bind(dossier.auto_collect_molecule, collect_molecule=collect)(
            client,
            op.query,
            resolver=lambda *_: hit,
            market_loader=get_market,
            progress=progress,
            cache=root,
            offline=client.offline,
            indication=op.indication,
            nct=requested_nct,
            max_indications=getattr(op, "max_indications", 3),
            cohort_search=cohort_search,
            indication_code_resolver=resolve_indication_codes,
        )
        global_task.result()
        try:
            result["library"] = related.result()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            result["library"] = dict(status="source_unavailable", error=str(exc)[:180])
    if result["global_literature"]["status"] == "error":
        # A narrower, separately labelled search. Do not assign its results to any indication.
        try:
            short = Network(store, net.live, job)
            snap = Client(store, short).literature(terms[0], 20)
            articles = snap.payload.get("resultList", {}).get("result", [])
            result["global_literature"].update(
                status="partial",
                recovery_query=terms[0],
                recovery_scope="Только основное название, без клинического фильтра",
                source=snap.reference(),
                hit_count=snap.payload.get("hitCount"),
                articles_scanned=len(articles),
                publications=[{k: r.get(k) for k in ("title", "pmid", "doi", "pubYear")} for r in articles],
            )
            net.log.update(short.log)
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            result["global_literature"]["recovery_error"] = str(exc)[:180]
    from radar.commercial.discovery import market_research
    # Supplemental metadata is separate from the checksummed clinical packet.
    # Reuse the therapy path's explicit consent for remote ICD/RU guideline reads.
    def supplement(row):
        job.progress("Рыночные публикации · " + row["indication"])
        try:
            row["local_therapy_maps"] = maps(store, row["indication"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            row["local_therapy_maps"] = []
            row["local_therapy_maps_error"] = str(exc)[:180]
        row["russian_regimen_context"] = russian_regimen_context(store, row["indication"], target, ru_net,
            selection=getattr(op, "selection", None) if op.indication == row["indication"] else None)
        if net.live and not ru_consent:
            row["russian_regimen_context"]["remote_access"] = "consent_required_local_cache_only"
        search_names = list(dict.fromkeys([*terms, *([target] if ids.CYRILLIC.search(target) else [])]))
        try:
            row["market_research"] = market_research(client, row["indication"], search_names)
        except (ValueError, TypeError) as exc:
            row["market_research"] = dict(status="invalid_search_scope", error=str(exc), publications=[])
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(supplement, result["indication_dossiers"]))
    net.log.update(ru_net.log)
    result["access"] = access_context(store, target)
    access = list(links.records(store, "krug_dobra", "access_index"))
    def lookup_access(name):
        if len(access) != 1:
            raise ValueError("Expected one current workspace access snapshot")
        entry = access[0]
        found = ru_access.search(name, index=library_files.file(store, entry), raw_only=True)
        if found["status"] in ("found", "not_found_in_checked_edition"):
            source = found["source"]
            if (source["sha256"] != entry["details"]["sha"]
                    or entry.get("since") not in ("", None, source["observed_on"])):
                raise ValueError("Access snapshot receipt or observation date mismatch")
            source["library_receipt"] = entry["receipt"]
        return found
    source_query = target
    source_identity_basis = hit.get("russian_inn_basis")
    literal_name = op.query.strip()
    if not hit.get("russian_inn_candidate") and safe(literal_name) and re.search(r"[а-яё]", literal_name, re.I):
        source_query = literal_name
        source_identity_basis = "literal_russian_query"
    result["ru_source_bundle"] = ru_sources.collect(
        source_query, grls_lookup=grls, access_lookup=lookup_access if access else None,
        normalize=links.key, identity_basis=source_identity_basis,
    )
    result["access"] = result["ru_source_bundle"]["access_programs"][0]
    result["label_evidence"] = labels.molecule_label_context(
        store, terms, net, search_remote=True)
    from radar.commercial.label_dossiers import build_label_dossiers
    from radar.commercial.preliminary_potential import price_anchors
    label_dossiers = build_label_dossiers(result, requested_indication=op.indication,
        requested_nct=requested_nct, max_topics=getattr(op, "max_indications", 3))
    result["label_indication_dossiers"] = label_dossiers
    # Separate bounded research path, not an NCT or a finance packet.
    target_market = next((x for x in result.get("russian_market_evidence", []) if x.get("role") == "target"), None)
    def label_supplement(row):
        supplement(row)
        row["registration_access_context"] = dict(registration=(target_market or {}).get("result", {}) or {},
            access=result["access"], scope="molecule_only_not_indication_or_patient_eligibility")
        row["price_anchors"] = price_anchors(target_market, "target") if target_market else []
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(label_supplement, label_dossiers["dossiers"]))
    net.log.update(ru_net.log)
    result["evidence_path"] = ("registry_indication_dossier" if result["indication_dossiers"] else
        "label_indication_dossier" if label_dossiers["dossiers"] else
        "label_context_only" if result["label_evidence"]["records"] else "no_confirmed_indication_in_checked_sources")
    from radar.commercial.regimen_candidates import CANDIDATE_SCHEMA, pack_candidates
    schedules = [s for r in result["label_evidence"]["records"] for s in r.get("regimen_candidates", [])]
    for row in label_dossiers["dossiers"]:
        ru = row["russian_regimen_context"]
        packs = pack_candidates(row["price_anchors"])
        row["regimen_source_candidates"] = dict(schema=CANDIDATE_SCHEMA, indication=row["indication"],
            schedule_candidates=[*ru["schedule_candidates"], *schedules], pack_candidates=packs,
            status="review_required", review_operation="regimen-evidence-review", usable_in_financial_model=False)
    for row in result["indication_dossiers"]:
        packs = pack_candidates((row.get("preliminary_potential") or {}).get("price_anchors", []))
        ru = row["russian_regimen_context"]
        combined = [*ru["schedule_candidates"], *schedules]
        row["regimen_source_candidates"] = dict(schema=CANDIDATE_SCHEMA, indication=row["indication"],
            status="review_required" if combined and any(p["parsed"] and p["role"] == "target" for p in packs) else "partial",
            schedule_candidates=combined, pack_candidates=packs, review_operation="regimen-evidence-review",
            russian_guideline_discovery=ru, usable_in_financial_model=False,
            limitation="RU official directives need currentness and cohort review; US schedules require independent RU evidence; exact presentation review required.")
        row["commercial_contract"] = interface_contract(row, result)
    for row in label_dossiers["dossiers"]:
        row["commercial_contract"] = interface_contract(row, result)
    cohort_sources = bundle(store, root)
    result["cohort_index"] = cohort_sources["published_index"]
    result["cohort_reference_index"] = cohort_sources.get("reference_index", {})
    result["official_statistics_index"] = cohort_sources.get("official_statistics_index", {})
    result["sources"] = list(net.log.values())
    return result


def access_context(store, target):
    """Return a dated independent access-program context, even with no NCT."""
    access = list(links.records(store, "krug_dobra", "access_index"))
    if access:
        try:
            context = ru_access.search(target, index=library_files.file(store, access[-1]))
        except (OSError, ValueError, KeyError, TypeError, Problem) as exc:
            context = dict(status="source_unavailable", records=[], error=type(exc).__name__)
    else:
        context = dict(status="not_installed", records=[],
                                reason="Перечни «Круга добра» доступны в источниках.")
    context.setdefault("source", dict(url=ru_access.URL, observed_on=None))
    context.setdefault("checked_at", now())
    return context


def interface_contract(row, result):
    """Additive evidence-only UI view. Never creates approved financial inputs."""
    potential = row.get("preliminary_potential") or {}
    funnel = potential.get("indication_funnel") or {}
    actual = funnel.get("actual") or {}
    target = next((r for r in result.get("russian_market_evidence", [])
                   if r.get("role") == "target"), {})
    grls = (target.get("result") or {}).get("grls") or {}
    access = result.get("access") or {}
    scoped = funnel.get("scoped_market_funnel") or {}
    blocker = (scoped.get("first_blocked_stage") if scoped.get("basis") else actual.get("first_blocked_stage")) or row.get("first_blocked_stage")
    from radar import ru_registration
    from radar.commercial.dossier import ROUTE_COMPARISON_SCHEMA, ROUTE_REQUIREMENTS

    registration = dict(status=grls.get("status", "source_unavailable"),
                        source=dict(url=grls.get("source_url") or ru_registration.PORTAL,
                                    snapshot_date=grls.get("as_of"), observed_on=None,
                                    sha256=grls.get("sha256")),
                        checked_at=access.get("checked_at"),
                        as_of=grls.get("as_of"), receipt=grls.get("receipt"),
                        products=grls.get("products", []),
                        error=target.get("error"))
    # Compatible outer shape with the source stream; the workspace GRLS adapter
    # remains the authority for the inner snapshot/product representation.
    return dict(
        schema="pharmaradar.commercial.interface.v1",
        scope=dict(indication=row.get("indication"), anchor_nct=row.get("anchor_nct"), evidence_basis=row.get("evidence_basis")),
        funnel=dict(actual=actual, scoped_market=scoped, prices=funnel.get("prices", {}),
                    foreign_price_references=funnel.get("foreign_price_references", {}),
                    fixed_course=funnel.get("fixed_course"),
                    regimen_exposure=funnel.get("regimen_exposure"),
                    published_cohort_funnels=funnel.get("published_cohort_funnels", [])),
        scenarios={name: dict(status="not_reviewed", patient_forecast=None, cashflow=None)
                   for name in ("pessimistic", "base", "optimistic")},
        reference_scenario_groups=funnel.get("scenario_groups", []),
        market_research=row.get("market_research"),
        regimen_source_candidates=row.get("regimen_source_candidates"),
        generic_procurement_references=(potential.get("source_market_evidence") or {}).get("generic_procurement_references"),
        historical_cohort_estimates=(funnel.get("cohort_estimate") or {}).get("historical_normalized_estimates", []),
        registration_access_context=dict(
            schema="pharmaradar.ru_source_bundle.v1", territory="RU",
            query=dict(inn=target.get("query"), aliases=[]),
            checked_at=access.get("checked_at"),
            scope="molecule_only_not_indication_or_patient_eligibility",
            registration=registration, access_programs=[access],
            funded_patients=None, funded_share=None, finance_ready=False),
        first_blocked_stage="clinical_evidence" if row.get("error") else blocker,
        route_options=dict(schema=ROUTE_COMPARISON_SCHEMA, finance_operation="route-comparison",
            territory="RU", required_commercial_scope=["territory", "population_id", "population_definition"],
            alternatives=[dict(route=route, status="needs_evidence", required_evidence=list(requirements),
                               scenarios={name: None for name in ("pessimistic", "base", "optimistic")})
                          for route, requirements in ROUTE_REQUIREMENTS.items()],
            refusal=dict(status="not_modelled", expected_npv=None,
                         reason="Explicit incremental no-project baseline required"),
            automatic_selection=False),
        commercial_conclusion=dict(action="defer_investment_decision",
                                   status="preliminary_not_approved"),
        next_action=("repair_clinical_evidence" if row.get("error") else
                     "resolve_" + blocker if blocker else "prepare_review"),
        source_date_note="Use each source observation date or stated period; missing dates stay unknown.",
        reconsider_if=((potential.get("next_action") or {}).get("changes_if") or
                       (["Подтверждено точное показание и критерии когорты по проверенному источнику",
                         "Проверены актуальная схема лечения и точная российская упаковка"]
                        if row.get("evidence_basis") in {"label_topic_only", "user_requested_unverified_scope"} else [])),
        review_gates=dict(identity="pending", commercial="pending"),
        usable_in_financial_model=False,
    )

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
from . import catalog, connections as links, library_files, market, therapy, ru_sources
from .network import Client, Network, bind, SourceError
from .packages import Problem


def safe(name):
    return bool(
        name
        and not links.internal(name)
        and not ids.ID.fullmatch(name)
        and len(name) <= 120
        and re.fullmatch(r"[\w '-]+", name)
        and links.reusable(name.lower())
    )


def identity(store, client, query, grls):
    folder = store.active()
    hits = links.find(folder, query)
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
        and not ids.ID.fullmatch(query)
        and normalizer.state(store)["ready"]
    ):
        from .full_identity import inspect

        resolved = inspect(store, query, client.net.job)
        resolved.pop("date", None)
        initial["normalization"] = resolved
        if resolved.get("id"):
            hits = links.find(folder, resolved["id"])
        if "conflict" in resolved["method"] or "ambiguous" in resolved["method"]:
            return dict(initial, status="ambiguous")
    if not hits:
        if links.internal(query):
            return dict(
                initial, reason="ID отсутствует в выбранном каталоге. Запрос во внешние сервисы не отправлен."
            )
        external = ids.resolve_molecule(client, query, grls_loader=grls)
        if not external["clinical_search_terms"]:
            return external
        for term in external["clinical_search_terms"]:
            hits.extend(links.find(folder, term))
        hits = sorted(set(hits))
        if not hits:
            return external
    if len(hits) > 1:
        return dict(initial, status="ambiguous", catalog_candidates=hits)
    ident = hits[0]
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
    if not terms:
        return dict(initial, molecule_id=ident, reason="У ID нет безопасного однозначного имени для поиска.")
    registered = grls(terms[0], identity_lookup=True)
    russian = {links.key(p["inn"]): p["inn"] for p in registered["products"] if p["inn"]}
    if not russian:
        for row in links.records(store, "prices", "price"):
            inn = row["details"]["inn"]
            if links.key(terms[0]) in links.ru_keys(inn):
                russian[links.key(inn)] = inn
    candidate = list(russian.values())[0] if len(russian) == 1 else None
    ru_basis = "library" if candidate else None
    # A reversible search hint for an unregistered or unindexed Russian name.
    # It is never a substance bridge, a registration, or a confirmed net price.
    latin = terms[0].lower()
    if not russian and ident.startswith("CHEMBL") and re.fullmatch("[a-z]{6,40}", latin):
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
    # Add individually verified registry cards beyond the bounded first page.
    # Never turn a limited local projection into a full protocol.
    selected = [nct] if nct and nct in {r["nct"] for r in studies} else []
    if not known:
        selected.extend(r["nct"] for r in reversed(studies) if r["role"] == "investigational")
    for code in list(dict.fromkeys(selected))[:4]:
        if code in known:
            continue
        try:
            snap = client.trial(code)
            names = [
                i["name"]
                for i in snap.payload["protocolSection"]["armsInterventionsModule"]["interventions"]
                if i.get("name")
            ]
            for term in program["search_terms"]:
                matches = [x for x in names if dossier._key(x) == dossier._key(term)]
                if matches:
                    card = catboost._trial_card(snap.payload, snap, term, matches)
                    if card and card["nct"] == code:
                        card["matched_search_terms"] = [term]
                        report["exact_matches"].append(card)
                        report["candidate_matches"] = [
                            x for x in report["candidate_matches"] if x["nct"] != code
                        ]
                        break
        except (OSError, SourceError, KeyError, ValueError):
            continue
    return report


def bundle(store, cache):
    # Keep legacy personal cache inputs and reviewed files with their original
    # status. Missing optional data are reported without private research paths.
    out = cohort_evidence.load_bundle(cache, statistics_root=store.home / "official_statistics")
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
                out.update(records=data["records"], source=ref, status="loaded")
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
    # The authorized local documents are mutable and not redistributable.
    # Re-open the therapy map to inspect them; do not copy cached excerpts to dossiers.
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


def run(store, op, job):
    is_review = op.kind == "review"
    net = Network(store, op.live and not is_review, job)
    net.retry_missing = op.operation == "retry-missing"
    client = Client(store, net)
    grls = links.grls_adapter(store)
    root = store.home / "cache"

    def resolve(c, q):
        return identity(store, c, q, grls)

    def alternatives(*a, **kw):
        return dossier.search_alternatives(*a, grls_loader=grls, **kw)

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
    terms = hit["clinical_search_terms"]
    if not terms:
        return dossier.auto_collect_molecule(client, op.query, resolver=lambda *_: hit)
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

    def search(c, p, size):
        result = registry(c, p, size, hit, op.nct)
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
        url = "https://www.ebi.ac.uk/europepmc/webservices/rest/" + pmcid + "/fullTextXML"
        from urllib.parse import urlsplit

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
                options = [t for t in group["trials"] if not op.nct or t["nct"] == op.nct.upper()]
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
            except (SourceError, ValueError):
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
            nct=op.nct,
            cohort_search=cohort_search,
        )
        global_task.result()
        result["library"] = related.result()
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
        except SourceError:
            pass
    for row in result["indication_dossiers"]:
        row["local_therapy_maps"] = maps(store, row["indication"])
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
        # Exact local lists can still be searched when ChEMBL or GRLS has not
        # confirmed the name. Keep this separate from the clinical search hint.
        source_query = literal_name
        source_identity_basis = "literal_russian_query"
    result["ru_source_bundle"] = ru_sources.collect(
        source_query, grls_lookup=grls, access_lookup=lookup_access if access else None,
        normalize=links.key, identity_basis=source_identity_basis,
    )
    result["access"] = result["ru_source_bundle"]["access_programs"][0]
    cohort_sources = bundle(store, root)
    result["cohort_index"] = cohort_sources["published_index"]
    result["cohort_reference_index"] = cohort_sources.get("reference_index", {})
    result["official_statistics_index"] = cohort_sources.get("official_statistics_index", {})
    result["sources"] = list(net.log.values())
    return result

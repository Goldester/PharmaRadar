"""Connect B's commercial calculations to personal GRLS, EIS and live price observations."""

from decimal import Decimal
from urllib.parse import urlencode, urlsplit
import re
from lxml import html
from lxml.etree import ParserError

from radar.commercial import competitors as comp, prices, market_reference
from radar.commercial.sources import SourceError
from . import connections as links, ingest, library_files
from .network import bind, now
from .packages import digest


def pack(text):
    standard = market_reference.normalize_pack(text)
    if standard:
        return standard
    p = text.casefold().replace("ё", "е")
    p = re.sub(r"(?<=\d),(?=\d)", ".", p)
    m = re.fullmatch(
        r"раствор для подкожного введения,\s*(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)*)\s*мг(?:/(доза|мл))?,\s*(\d+(?:\.\d+)?)\s*мл\s*[—–-]\s*(шприц-ручк[аи]|шприцы в автоинжекторах|картридж[и]?(?: в шприц-ручках)?)\s*\((\d+)\)\s*[—–-]\s*пачк[аи] картонн(?:ые|ая)(.*)",
        p,
    )
    if not m or any(Decimal(x) <= 0 for x in (*m[1].split("/"), m[3], m[5])):
        return None
    return dict(
        form=m[4],
        strength=m[1],
        strengths=m[1].split("/"),
        strength_unit=("мг/" + m[2] if m[2] else "мг"),
        volume_ml=m[3],
        units_per_pack=int(m[5]),
        unit=m[4],
        accessories=m[6].strip(),
        doses_per_pack=None,
    )


def parse(raw, inn, ref):
    try:
        page = prices.parse_prices(raw, inn, ref)
    except (UnicodeError, ParserError):
        raise SourceError("Реестр цен · повреждённый HTML") from None
    except SourceError:
        # The portal often returns an empty table without any reported count.
        # Require its real table, echoed filter and an intact page. A login or
        # blocked page is never treated as a negative search.
        doc = html.fromstring(raw.decode("utf8"))
        table = doc.xpath("//table[contains(concat(' ',@class,' '),' table-mz ')]")
        echoed = doc.xpath("//input[@name='q[mnn_or_inn_ru_name_cont]']/@value")
        if (
            len(table) != 1
            or table[0].xpath(".//td")
            or not echoed
            or links.key(echoed[0]) != links.key(inn)
            or b"</html>" not in raw.lower()
            or "предельных отпускных цен" not in doc.text_content().lower()
        ):
            raise SourceError("Не распознана таблица цен. Отсутствие цен не установлено.") from None
        page = dict(inn=inn, reported_count=None, rows=[], rejected=[], source=ref, empty_search=True)
    for row in page["rows"]:
        row["parsed_pack"] = pack(row["presentation"])
        row["pack_equivalence_verified"] = False
    return page


def import_prices(store, path, stamp, job):
    raw = path.read_bytes()
    doc = html.fromstring(raw.decode("utf8"))
    names = {
        prices.clean(e.getnext().text_content())
        for e in doc.xpath("//*[contains(@class,'table_input_header')]")
        if prices.clean(e.text_content()) == "МНН:" and e.getnext() is not None
    }
    ref = dict(
        url=prices.BASE + "/public_price_limits",
        sha256=digest(path),
        retrieved_at=now(),
        origin="user_import",
        source_date=stamp,
    )

    def rows():
        for inn in sorted(names):
            for i, row in enumerate(parse(raw, inn, ref)["rows"]):
                yield dict(
                    id=f"{row['registry_id']}:{ref['sha256']}:{i}",
                    title=row["brand"] or inn,
                    kind="price",
                    details=row,
                    url=row["registry_url"],
                )

    return ingest.publish(
        store, "prices", rows(), job, {**ref, "bytes": len(raw), "date": stamp, "documents": []}
    )


def price_pages(store, net, inn, cache, offline=False):
    observations = []

    def fetch(inn, cache, offline=False, timeout=12, page=1, per_page=45):
        url = (
            prices.BASE
            + "/public_price_limits?"
            + urlencode(dict(page=page, per_page=per_page, **{"q[mnn_or_inn_ru_name_cont]": inn}))
        )
        net.stage(f"{inn} · страница цен {page}")

        def check(b, m):
            if urlsplit(m.get("final", url)).hostname != "pots.minzdrav.gov.ru":
                raise ValueError
            parse(b, inn, m)

        try:
            b, m = net.read(url, check, limit=8_000_000)
            result = parse(b, inn, dict(m, page=page, per_page=per_page))
            observations.extend(result["rows"])
            return result
        except OSError as err:
            # Existing users may have valid RC1/2 caches. Never use a bundled sample.
            import hashlib

            if (cache / hashlib.sha256(url.encode()).hexdigest() / "meta.json").exists():
                return prices.search_prices(inn, cache, offline=True, page=page, per_page=per_page)
            raise SourceError(str(err)) from None

    imported = [
        row["details"]
        for row in links.records(store, "prices", "price")
        if links.key(row["details"]["inn"]) == links.key(inn)
    ]
    if links.internal(inn):
        raise SourceError("Внутренний ID запрещён в запросе цены.")
    if not re.search("[а-яё]", inn, re.I):
        return dict(
            rows=imported,
            reported_count=None,
            complete=False,
            status="ru_inn_required",
            reason="Не определено российское МНН. Поиска по коду препарата не было.",
        )
    try:
        report = bind(prices.search_prices_all, search_prices=fetch)(inn, cache, offline=offline)
        if not report["rows"] and not report["rejected"] and report["reported_count"] is None:
            report.update(
                status="empty_checked_page",
                reason="Пустая таблица с верным фильтром МНН. Общее число записей не указано.",
            )
    except SourceError as exc:
        if not imported:
            raise
        report = dict(rows=[], reported_count=None, status="personal_only", complete=False, error=str(exc))
    if observations:
        from collections import defaultdict

        signatures = defaultdict(set)
        for row in observations:
            signatures[row["registry_id"]].add(
                tuple(
                    row.get(k)
                    for k in (
                        "registration",
                        "presentation",
                        "effective_raw",
                        "decision",
                        "ceiling_rub_ex_vat",
                        "active_marker",
                    )
                )
            )
        report.update(
            observations=observations,
            observed=len(observations),
            registry_numbers=len(signatures),
            distinct_versions=sum(len(v) for v in signatures.values()),
            conflicting_versions=sum(len(v) > 1 for v in signatures.values()),
            all_pages_received=len(observations) + len(report["rejected"]) == report["reported_count"]
            and not report["page_errors"],
        )
        # Different versions share a number. Retain every observation, but do
        # not pass an arbitrarily selected version to financial calculations.
        report["rows"] = [
            dict(r, active_marker=False, version_conflict=True) if len(signatures[r["registry_id"]]) > 1 else r
            for r in report["rows"]
        ]
        if report["all_pages_received"] and len(observations) > len(signatures):
            report.update(status="multiple_versions", truncated=False)
    live = {r["registry_id"] for r in report["rows"]}
    report["personal_observations"] = imported
    for row in imported:
        if row["registry_id"] not in live:
            report["rows"].append(dict(row, active_marker=False, local_only=True))
            live.add(row["registry_id"])
    return report


def market(store, net, grls, inn, cache, offline=False):
    # No repository defaults: request-scoped dependencies preserve B's exact
    # registration matching, procurement matching and all finance gates.
    def load_prices(*args, **kw):
        return price_pages(store, net, *args, **kw)

    result = bind(comp.build_competitor_report, load_grls=grls, search_prices_all=load_prices)(
        inn, cache, offline=offline, procurement_dir=store.home / "cache" / "procurement"
    )
    result["source_scope"] = "Библиотека ГРЛС и ЕИС, запрос по точному МНН в реестре цен"
    for hit in result["price_rows_matched_to_grls"]:
        item = hit["price"]
        forms = hit["grls_match"]["forms"]
        hit["presentation_match"] = (
            "exact_text" if forms and links.key(forms) == links.key(item["presentation"]) else "not_established"
        )
        hit["brand_match"] = links.key(item["brand"]) == links.key(hit["grls_match"]["product"])
    products = {comp.registration_key(r["registration"]): r for r in result["grls"]["products"]}
    for row in links.records(store, "eis", "procurement"):
        path = library_files.file(store, row)
        snap = comp.parse_procurement_snapshot(path, inn)
        result["procurement_snapshots"].append(snap)
        obs = comp.link_procurement_prices(snap["observations"], result["price_registry"]["rows"], products)
        result["procurement_observations"].extend(obs)
    obs = result["procurement_observations"]
    result["summary"].update(
        local_procurement_snapshots=len(result["procurement_snapshots"]),
        local_procurement_contract_lines=len(obs),
        procurement_lines_exactly_matched_to_grls=sum(bool(r["grls_match"]) for r in obs),
        procurement_lines_with_same_registration_price_candidate=sum(
            bool(r["price_registry_matches"]) for r in obs
        ),
    )
    net.job.preview(
        "Цены · " + inn,
        dict(
            summary=result["summary"],
            state=result["price_registry"]["status"],
            first_rows=result["price_registry"]["rows"][:5],
        ),
    )
    return result

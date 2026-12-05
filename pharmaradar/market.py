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
    """Parse a registered presentation only when form, strength and pack count are explicit."""
    if not isinstance(text, str) or not text.strip():
        return None
    p = re.sub(r"\s+", " ", text.casefold().replace("ё", "е")).strip()
    p = re.sub(r"(?<=\d),(?=\d)", ".", p)
    standard = market_reference.normalize_pack(text)
    if standard:
        parsed = dict(standard, pack_text=prices.clean(text), parser="market_reference")
        # The number before "шт." is the total retail-pack count. A number in
        # parentheses after "блистеры" is units per blister, never a multiplier.
        total_match = re.search(r"(\d+(?:\.\d+)?)\s*шт\.?", p)
        ambiguous_container = re.search(r"(?:банк\w*|флакон\w*)\s*\((\d+)\)", p)
        if parsed.get("unit") in ("tablet", "capsule") and ambiguous_container and int(ambiguous_container.group(1)) != 1:
            return None
        blister_match = re.search(r"(?:блистер\w*|упаковк\w* ячейков\w* контурн\w*|контурн\w* ячейков\w* упаковк\w*)\s*\((\d+)\)", p)
        if parsed.get("unit") in ("tablet", "capsule") and total_match and blister_match:
            total = Decimal(total_match.group(1))
            per_blister = Decimal(blister_match.group(1))
            if (total <= 0 or per_blister <= 0 or total != total.to_integral_value()
                    or per_blister != per_blister.to_integral_value() or total % per_blister != 0):
                return None
            parsed["units_per_pack"] = int(total)
            parsed["units_per_blister"] = int(per_blister)
            parsed["blisters_per_pack"] = int(total / per_blister)
        return parsed
    p = re.sub(r"(?<=\d),(?=\d)", ".", p)
    m = re.fullmatch(
        r"раствор для подкожного введения,\s*(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)*)\s*мг(?:/(доза|мл))?,\s*(\d+(?:\.\d+)?)\s*мл\s*[—–-]\s*(шприц-ручк[аи]|шприцы в автоинжекторах|картридж[и]?(?: в шприц-ручках)?)\s*\((\d+)\)\s*[—–-]\s*пачк[аи] картонн(?:ые|ая)(.*)",
        p,
    )
    if m and not any(Decimal(x) <= 0 for x in (*m[1].split("/"), m[3], m[5])):
        return dict(form=m[4], strength=m[1], strengths=m[1].split("/"),
                    strength_unit=("мг/" + m[2] if m[2] else "мг"),
                    volume_ml=m[3], units_per_pack=int(m[5]), unit=m[4],
                    accessories=m[6].strip(), doses_per_pack=None,
                    pack_text=prices.clean(text), parser="subcutaneous_presentation")

    form_patterns = (
        ("powder_for_inhalation", r"порош\w*\s+для\s+ингаляц\w*"),
        ("powder_for_solution", r"порош\w*\s+для\s+приготовлен\w*\s+раствор\w*"),
        ("solution_for_injection", r"раствор\w*\s+для\s+(?:подкожн\w*|инъекц\w*)"),
        ("solution_for_infusion", r"раствор\w*\s+для\s+инфуз\w*"),
        ("oral_solution", r"раствор\w*\s+для\s+приема\s+внутрь"),
        ("powder_for_oral_use", r"порош\w*\s+для\s+приема\s+внутрь"),
        ("tablet", r"\bтаблет\w*"),
        ("capsule", r"\bкапсул\w*"),
        ("powder", r"\bпорош\w*"),
        ("solution", r"\bраствор\w*"),
        ("suspension", r"\bсуспенз\w*"),
        ("cream", r"\bкрем\w*"),
        ("ointment", r"\bмаз\w*"),
        ("gel", r"\bгел\w*"),
        ("drops", r"\bкапл\w*"),
        ("spray", r"\bспре[йя]\w*"),
        ("patch", r"\bпластыр\w*|\bтрансдермальн\w*"),
        ("suppository", r"\bсуппозитор\w*|\bсвеч\w*"),
        ("inhalation", r"\bингаляц\w*|\bингалятор\w*"),
        ("lyophilisate", r"\bлиофилизат\w*"),
        ("granules", r"\bгранул\w*"),
        ("syrup", r"\bсироп\w*"),
        ("implant", r"\bимплант\w*"),
    )
    form = next((name for name, pattern in form_patterns if re.search(pattern, p)), None)
    if not form:
        return None

    ratio = re.search(r"(\d+(?:\.\d+)?)\s*(мг|мкг|г|ме|ед)\s*/\s*(\d+(?:\.\d+)?)\s*(мл|г|доза|ч|сут)", p)
    if ratio:
        strength = ratio.group(1) + "/" + ratio.group(3)
        strength_unit = ratio.group(2) + "/" + ratio.group(4)
    else:
        strength_match = re.search(
            r"(\d+(?:\.\d+)?(?:/\d+(?:\.\d+)?)?)\s*(мг|мкг|г|ме|ед|%)\s*(?:/\s*(мл|г|доза|ч|сут))?",
            p,
        )
        if not strength_match:
            return None
        strength = strength_match.group(1)
        strength_unit = strength_match.group(2) + (("/" + strength_match.group(3)) if strength_match.group(3) else "")

    containers = (
        ("tablet", r"таблет\w*"), ("capsule", r"капсул\w*"),
        ("ampoule", r"ампул\w*"), ("vial", r"флакон\w*"),
        ("syringe", r"шприц(?:-ручк\w*)?"), ("cartridge", r"картридж\w*"),
        ("sachet", r"саше|пакетик\w*"), ("patch", r"пластыр\w*"),
        ("inhaler", r"ингалятор\w*"), ("tube", r"туб\w*"),
        ("suppository", r"суппозитор\w*|свеч\w*"), ("implant", r"имплант\w*"),
        ("bottle", r"бутыл\w*|флакон\w*"),
    )
    unit, unit_pattern = next(
        ((name, pattern) for name, pattern in containers if re.search(pattern, p)),
        (None, None),
    )
    if unit is None and form in ("tablet", "capsule", "patch", "suppository", "implant"):
        unit = form
        unit_pattern = {
            "tablet": r"таблет\w*", "capsule": r"капсул\w*",
            "patch": r"пластыр\w*", "suppository": r"суппозитор\w*|свеч\w*",
            "implant": r"имплант\w*",
        }[form]
    if unit is None:
        return None
    ambiguous_container = re.search(r"(?:банк\w*|флакон\w*)\s*\((\d+)\)", p)
    if unit in ("tablet", "capsule") and ambiguous_container and int(ambiguous_container.group(1)) != 1:
        return None

    count_match = re.search(r"(\d+)\s*(?:" + unit_pattern + r")", p)
    if count_match:
        count = int(count_match.group(1))
    else:
        count_match = re.search(r"(?:" + unit_pattern + r")\s*\((\d+)\)", p)
        if count_match:
            count = int(count_match.group(1))
        else:
            count_match = re.search(r"(\d+(?:\.0+)?)\s*шт\.?", p)
            if count_match:
                count = int(Decimal(count_match.group(1)))
            else:
                count_match = re.search(r"(?:№|#)\s*(\d+)", p)
                count = int(count_match.group(1)) if count_match else None
    if not count or count <= 0:
        return None
    units_per_blister = blisters_per_pack = None
    if unit in ("tablet", "capsule") and re.search(r"\d+(?:\.0+)?\s*шт", p):
        blisters = re.search(r"(?:блистер\w*\s*\((\d+)\)|(\d+)\s*блистер\w*)", p)
        if blisters:
            per_blister = int(blisters.group(1) or blisters.group(2))
            if per_blister <= 0 or count % per_blister:
                return None
            units_per_blister = per_blister
            blisters_per_pack = count // per_blister
    volume = re.search(r"(\d+(?:\.\d+)?)\s*мл", p)
    doses = re.search(r"(\d+)\s*доз\w*", p)
    return dict(form=form, strength=strength, strength_unit=strength_unit,
                units_per_pack=count, unit=unit,
                units_per_blister=units_per_blister, blisters_per_pack=blisters_per_pack,
                volume_ml=volume.group(1) if volume else None,
                doses_per_pack=int(doses.group(1)) if doses else None,
                pack_text=prices.clean(text), parser="generic")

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





def _pack_complete(value):
    if not isinstance(value, dict):
        return False
    try:
        count = int(value.get("units_per_pack") or 0)
    except (TypeError, ValueError):
        return False
    return bool(value.get("form") and value.get("strength") and value.get("strength_unit")
                and value.get("unit") and count > 0)


def _pack_signature(value):
    return tuple(str(value.get(key) or "").casefold().replace(" ", "")
                 for key in ("form", "strength", "strength_unit", "units_per_pack",
                             "unit", "volume_ml", "doses_per_pack",
                             "units_per_blister", "blisters_per_pack"))





def _presentation_match(forms, presentation):
    values = forms if isinstance(forms, list) else ([forms] if isinstance(forms, str) and forms.strip() else [])
    if not values:
        return None
    return "exact_text" if any(
        isinstance(value, str) and links.key(value) == links.key(presentation)
        for value in values
    ) else "not_established"


def _annotate_price_pack_matches(result):
    """Only parsed, exact-registration packs flow into the existing price-anchor funnel."""
    all_matches = list(result.get("price_rows_matched_to_grls") or [])
    exact = []
    review = []
    inactive = []
    options = []
    grls_pack_fields_available = False
    for hit in all_matches:
        price = hit.get("price") or {}
        grls = hit.get("grls_match") or {}
        parsed = price.get("parsed_pack") or pack(price.get("presentation"))
        if parsed:
            price["parsed_pack"] = parsed
        grls_forms = grls.get("forms")
        grls_pack_values = grls_forms if isinstance(grls_forms, list) else ([grls_forms] if isinstance(grls_forms, str) and grls_forms.strip() else [])
        grls_packs = [pack(value) for value in grls_pack_values]
        grls_packs = [value for value in grls_packs if _pack_complete(value)]
        grls_pack_fields_available = grls_pack_fields_available or bool(grls_pack_values)
        presentation_match = _presentation_match(grls_forms, price.get("presentation"))
        hit["presentation_match"] = presentation_match
        if not price.get("active_marker"):
            status = "inactive_price_row"
            basis = "Exact INN, registration and parsed package candidate, but the price row is not marked active."
            reason = "The registered price row is inactive; it is excluded from automatic price anchors."
        elif not _pack_complete(parsed):
            status = "needs_manual_review"
            basis = "Exact INN and GRLS registration candidate; the price-registry presentation did not yield all required package fields."
            reason = "Form, strength or unit count is missing/ambiguous in the registered presentation. Import the original price-registry HTML and review the row."
        elif grls_pack_values and grls_packs:
            if any(_pack_signature(parsed) == _pack_signature(value) for value in grls_packs):
                if presentation_match == "exact_text":
                    status = "exact_cross_source_pack_match"
                    basis = "Exact INN and GRLS registration; the complete package presentation matches in both sources."
                    reason = "Exact presentation text and structured package attributes agree."
                else:
                    status = "structured_match_requires_review"
                    basis = "Exact INN and registration; normalized form, strength and unit count agree, but the source presentation text is not identical."
                    reason = "Structured attributes agree, but the financial anchor contract still requires exact source presentation text."
            else:
                status = "package_mismatch"
                basis = "Exact INN and registration, but parsed price-registry package differs from GRLS package fields."
                reason = "Package form, strength or unit count conflicts with the GRLS record; excluded from automatic price anchors."
        elif grls_pack_values and presentation_match == "exact_text":
            status = "exact_registration_pack_parsed"
            basis = "Exact INN and registration; identical presentation text in the source records and a complete package parse."
            reason = "The same registered presentation is present in both records; price remains a ceiling benchmark, not net price."
        elif grls_pack_values:
            status = "needs_manual_review"
            basis = "Exact INN and GRLS registration; GRLS package field exists but cannot be parsed consistently."
            reason = "GRLS package details are present but not machine-readable or do not establish an exact presentation match."
        else:
            status = "exact_registration_pack_parsed"
            basis = ("Exact INN and GRLS registration; form, strength and unit count parsed from the official price-registry presentation. "
                     "The current GRLS snapshot does not expose package-level fields for an independent cross-check.")
            reason = "Registered price row is tied to the exact active GRLS registration and its package fields are parsed; this is a ceiling benchmark, not net price."
        hit["pack_match_status"] = status
        hit["pack_match_basis"] = basis
        hit["pack_match_reason"] = reason
        hit["grls_pack_details_available"] = bool(grls_pack_values)
        # None explicitly means the current GRLS snapshot has no full presentation field.
        # The finance contract permits that documented benchmark-only limitation.
        hit["presentation_match"] = presentation_match
        price["pack_match_status"] = status
        price["pack_match_basis"] = basis
        price["pack_match_reason"] = reason
        price["value"] = price.get("ceiling_rub_ex_vat")
        price["unit"] = "one_registered_pack"
        price["status"] = "benchmark" if status in ("exact_registration_pack_parsed", "exact_cross_source_pack_match") else "needs_review"
        price["method"] = basis
        price["source_date"] = price.get("effective_raw")
        price["locator"] = dict(registry_id=price.get("registry_id"),
                                registration=grls.get("registration"),
                                presentation=price.get("presentation"),
                                record_url=price.get("registry_url"))
        price["usable_as_target_net_price"] = False
        options.append(dict(
            registry_id=price.get("registry_id"), registration=grls.get("registration"),
            presentation=price.get("presentation"), parsed_pack=parsed,
            ceiling_rub_ex_vat=price.get("ceiling_rub_ex_vat"),
            pack_match_status=status, reason=reason,
            registry_url=price.get("registry_url"),
        ))
        if status in ("exact_registration_pack_parsed", "exact_cross_source_pack_match"):
            exact.append(hit)
        elif status == "inactive_price_row":
            inactive.append(hit)
        else:
            review.append(hit)

    without_grls = list(result.get("price_rows_without_grls_match") or [])
    for hit in without_grls:
        price = hit.get("price") or hit
        hit["pack_match_status"] = "no_grls_registration_match"
        hit["pack_match_reason"] = "No exact active GRLS registration match; not eligible for automatic price anchors."
        price["value"] = price.get("ceiling_rub_ex_vat")
        price["unit"] = "one_registered_pack"
        price["status"] = "needs_review"
        price["method"] = hit["pack_match_reason"]
        price["source_date"] = price.get("effective_raw")
        price["locator"] = dict(registry_id=price.get("registry_id"),
                                registration=price.get("registration"),
                                presentation=price.get("presentation"),
                                record_url=price.get("registry_url"))
        price["usable_as_target_net_price"] = False

    registry = result.get("price_registry") or {}
    source_status = registry.get("status")
    source_complete = bool(registry.get("complete"))
    if exact and not source_complete:
        summary_status = "partial_source_with_exact_options"
    elif len(exact) == 1:
        summary_status = "single_exact_pack_option"
    elif len(exact) > 1:
        summary_status = "multiple_exact_pack_options"
    elif review:
        summary_status = "needs_manual_review"
    elif inactive:
        summary_status = "inactive_price_candidates_only"
    elif source_status in ("source_unavailable", "source_error", "error", "unavailable_or_blocked",
                           "personal_only", "ru_inn_required", "partial_or_unknown_total") or not source_complete:
        summary_status = "source_unavailable_or_import_required"
    else:
        summary_status = "no_exact_registration_match"
    result["price_rows_matched_to_grls"] = exact
    result["price_rows_needing_pack_review"] = review
    result["price_rows_inactive"] = inactive
    result["price_pack_match_summary"] = dict(
        status=summary_status, source_status=source_status,
        exact_registration_candidates=len(all_matches), exact_pack_matches=len(exact),
        needs_manual_review=len(review), inactive_price_rows=len(inactive),
        without_grls_match=len(without_grls),
        grls_pack_fields_available=grls_pack_fields_available,
        options=options,
        manual_import_path="Sources → Import → prices (official Ministry price-registry HTML)",
        manual_import_endpoint="/api/source-import?source=prices&consent=true&date=YYYY-MM-DD",
        source_complete=source_complete,
        reason=(registry.get("error") or registry.get("reason")
                or ("Price source is incomplete; the returned exact package options are not an exhaustive registry search." if exact and not source_complete
                    else "Multiple package options retained; no row is selected arbitrarily." if len(exact) > 1
                    else "One exact registration-linked package was parsed; price remains a registered ceiling benchmark, not net price." if len(exact) == 1
                    else "Registration candidates require manual review because form, strength or unit count is incomplete." if review
                    else "Only inactive price rows match the registration; no automatic price anchor is available." if inactive
                    else "No exact active GRLS registration match was found in the returned price rows.")),
    )
    summary = result.setdefault("summary", {})
    summary.update(
        price_rows_exact_registration=len(all_matches),
        price_rows_exact_pack_matches=len(exact),
        price_rows_needing_pack_review=len(review),
        price_rows_inactive=len(inactive),
        price_rows_without_grls_match=len(without_grls),
    )
    return result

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
        hit["brand_match"] = links.key(item["brand"]) == links.key(hit["grls_match"]["product"])
    _annotate_price_pack_matches(result)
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
            pack_match=result.get("price_pack_match_summary"),
            state=result["price_registry"]["status"],
            first_rows=result["price_registry"]["rows"][:5],
            matched_pack_options=result.get("price_pack_match_summary", {}).get("options", [])[:5],
        ),
    )
    return result

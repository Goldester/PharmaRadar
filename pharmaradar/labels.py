"""Independent US SPL channel. An indication is not a guideline or an approval decision."""

from urllib.parse import urlencode
from datetime import date
import re
from lxml import etree
from radar import therapy_discovery as us
from . import catalog, connections

BASE = "https://dailymed.nlm.nih.gov/dailymed/services/v2/spls"
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", re.I)


def spl(raw):
    tree = etree.fromstring(raw, parser=etree.XMLParser(resolve_entities=False, no_network=True))

    def get(expr):
        return tree.xpath(expr, namespaces={"d": "urn:hl7-org:v3"})

    def scalar(expr):
        return next(iter(get(expr)), "")

    ident = scalar("./d:setId/@root")
    if not UUID.fullmatch(ident):
        raise ValueError("Не найден setId документа SPL.")
    active = sorted(
        set(get(".//d:ingredient[starts-with(@classCode,'ACTI')]/d:ingredientSubstance/d:name/text()"))
    )
    sections = get(".//d:section[d:code/@code='34067-9']")
    chunks = [
        us.clean(" ".join(e.itertext())) for s in sections for e in s.xpath(".//*[local-name()='paragraph']")
    ]
    chunks.extend(us.clean(" ".join(e.itertext())) for e in sections)
    chunks = [re.sub(r"\bindicated:\s*[•·]?\s*", "indicated ", x, flags=re.I) for x in chunks]
    dosage = get(".//d:section[d:code/@code='34068-7']")
    dose_chunks = [us.clean(" ".join(node.itertext())) for section in dosage
        for node in section.xpath(".//d:text/d:paragraph[not(ancestor::d:table)] | .//d:text/d:list/d:item[not(.//d:paragraph) and not(ancestor::d:table)]",
                                  namespaces={"d": "urn:hl7-org:v3"})]
    return dict(
        set_id=ident,
        id=scalar("./d:id/@root"),
        effective_time=scalar("./d:effectiveTime/@value"),
        version=scalar("./d:versionNumber/@value"),
        indications_and_usage=chunks,
        dosage_and_administration=dose_chunks,
        openfda=dict(
            substance_name=active,
            generic_name=active,
            brand_name=sorted(set(get(".//d:manufacturedProduct/d:name/text()"))),
            application_number=sorted(set(get(".//d:approval/d:id/@extension"))),
        ),
    )


def products(store, phrases):
    if not store.active():
        return []
    args = [x.lower() for x in phrases if x]
    folder = store.active()
    if (folder / "links.parquet").is_file():
        import polars as pl

        condition = pl.col("conditions").list.join(" | ").str.to_lowercase()
        studies = (
            pl.scan_parquet(folder / "studies.parquet")
            .filter(pl.any_horizontal(condition.str.contains(q, literal=True) for q in args))
            .select("nct_id")
        )
        names = (
            pl.scan_parquet(folder / "links.parquet")
            .filter(
                pl.col("molecule_id").str.starts_with("CHEMBL"),
                pl.col("display").str.contains(r"^[A-Za-z]{6,35}$"),
            )
            .join(studies, on="nct_id", how="semi")
        )
        return (
            names.group_by("display")
            .len()
            .sort("len", "display", descending=[True, False])
            .limit(6)
            .collect()["display"]
            .str.to_lowercase()
            .to_list()
        )
    with catalog.read(store.active()) as db:
        rows = db.execute(
            "SELECT m.display FROM study s JOIN link l ON l.study=s.id JOIN molecule m ON m.id=l.molecule "
            "WHERE m.id LIKE 'CHEMBL%' AND json_extract(l.evidence,'$.role')='investigational' AND ("
            + " OR ".join("instr(lower(json_extract(s.data,'$.conditions')),?)>0" for _ in args)
            + ") GROUP BY m.id ORDER BY count(*) DESC,m.id",
            args,
        )
        return [s.lower() for (s,) in rows if re.fullmatch(r"[a-zA-Z]{6,35}", s)][:6]


def _aggregate_dailymed_status(targets, receipts, records, inputs):
    statuses = {str(item.get("status") or "") for item in receipts}
    checked = "checked" in statuses
    unavailable = "source_unavailable" in statuses
    if records:
        return "found"
    if checked and unavailable:
        return "partial"
    if checked:
        return "not_found_in_checked_search"
    if unavailable and inputs:
        return "partial"
    if unavailable:
        return "source_unavailable"
    if not targets:
        return "local_checked" if inputs else "not_requested"
    return "not_requested"


def discover(store, selected, net):
    phrases = us.terms(selected["family_name_en"])
    targets = products(store, phrases)
    inputs = []
    receipts = []
    for src in ("openfda", "dailymed"):
        for r in connections.records(store, src, "spl"):
            inputs.append((r["details"], dict(url=r["url"], receipt=r["receipt"], kind="user_import")))
    for target in targets:
        url = BASE + ".json?" + urlencode(dict(drug_name=target, pagesize=3))
        try:
            listing = net.json(url, ttl=7 * 86400)
            checked = 0
            for rec in listing.payload["data"][:2]:
                sid = rec["setid"]
                if not UUID.fullmatch(sid):
                    continue
                raw, meta = net.read(BASE + "/" + sid + ".xml", ttl=7 * 86400)
                row = spl(raw)
                if row["set_id"].lower() != sid.lower():
                    raise ValueError("Не совпал setId")
                if target not in {s.lower() for s in row["openfda"]["substance_name"]}:
                    continue
                inputs.append((row, meta))
                checked += 1
                if us.label_records([row], phrases)[1]:
                    break
            receipts.append(dict(source="DailyMed", query=target, status="checked", labels=checked))
        except (OSError, KeyError, ValueError, etree.XMLSyntaxError) as exc:
            receipts.append(
                dict(source="DailyMed", query=target, status="source_unavailable", reason=str(exc)[:150])
            )
    docs, records = [], []
    for x, meta in inputs:
        d, r = us.label_records([x], phrases)
        for item in d + r:
            item["receipt"] = meta
        docs.extend(d)
        records.extend(r)
    return dict(
        documents=docs,
        therapy_evidence=records,
        discovery=dict(
            sources=[
                *receipts,
                dict(
                    source="DailyMed",
                    status=_aggregate_dailymed_status(targets, receipts, records, inputs),
                    targets=targets,
                    checked=len(inputs),
                    matched=len(records),
                    scope="До 6 названий из локального каталога по показанию и импортированные инструкции. Только раздел 34067-9.",
                ),
            ]
        ),
    )


def molecule_label_context(store, terms, net, *, search_remote=False):
    """Independent product-label path for medicines with no matching trial.

    Match exact active ingredient names; label-only evidence never becomes a
    fabricated NCT, a guideline or a reviewed Russian indication.
    """
    wanted = {connections.key(t) for t in terms if isinstance(t, str) and t.strip()}
    records, diagnostics, seen = [], [], set()

    def collect(row, receipt, origin):
        if not isinstance(row, dict):
            return False
        fields = row.get("openfda") or {}
        if not isinstance(fields, dict):
            return False
        def names(field):
            raw = fields.get(field) or []
            if not isinstance(raw, list):
                return []
            return sorted({str(n).strip() for n in raw if isinstance(n, str) and n.strip()})
        active = names("substance_name")
        generic = names("generic_name")
        exact = wanted & {connections.key(n) for n in active or generic}
        if not exact:
            return False
        sid = row.get("set_id")
        if not isinstance(sid, str) or not UUID.fullmatch(sid):
            return False
        edition = (sid.lower(), *(str(row.get(k) or "") for k in ("id", "version", "effective_time")),
                   origin, str(receipt.get("sha256") or receipt.get("receipt") or ""))
        if edition in seen:
            return False
        section = row.get("indications_and_usage")
        if not isinstance(section, list) or not any(isinstance(t, str) and t.strip() for t in section):
            return False
        seen.add(edition)
        raw_date = str(row.get("effective_time") or "")
        observed_date = raw_date if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date) else (
            raw_date[:4] + "-" + raw_date[4:6] + "-" + raw_date[6:8]
            if re.fullmatch(r"\d{8}", raw_date) else None)
        try:
            if observed_date:
                date.fromisoformat(observed_date)
        except ValueError:
            observed_date = None
        entry = dict(
            set_id=sid, version=row.get("version"), source_date=observed_date,
            url="https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + sid,
            origin=origin, source=receipt, active_ingredients=active, generic_names=generic,
            matched_names=sorted(exact),
            identity_scope=("combination_context_only" if len(active) > 1 else
                            "exact_active_ingredient_candidate" if active else "generic_name_only"),
            section_locator="SPL 34067-9: Indications and Usage",
            # Local research evidence only; retain the receipt and label edition.
            indication_text_candidates=[t[:4000] for t in section[:4] if isinstance(t, str) and t.strip()],
            jurisdiction="US", status="label_indication_candidate",
            review_status="pending", anchor_nct=None, usable_in_financial_model=False,
        )
        from radar.commercial.regimen_candidates import fixed_schedules
        entry["regimen_candidates"] = fixed_schedules(row.get("dosage_and_administration"), entry)
        records.append(entry)
        return True

    for source in ("openfda", "dailymed"):
        scanned, matched = 0, 0
        for item in connections.records(store, source, "spl"):
            scanned += 1
            matched += int(collect(item["details"], dict(url=item.get("url"),
                receipt=item.get("receipt"), imported_on=item.get("since")), "user_import"))
        diagnostics.append(dict(source=source, status="local_checked" if scanned else "not_installed",
                                records_scanned=scanned, matched=matched))
    if search_remote:
        # Bounded exact-name lookups; no general scraping, no inferred diagnosis.
        names_to_query = list(dict.fromkeys(t for t in terms if isinstance(t, str) and
                              re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '-]{1,119}", t)))[:2]
        for term in names_to_query:
            url = BASE + ".json?" + urlencode(dict(drug_name=term, pagesize=5))
            try:
                listing = net.json(url, ttl=7 * 86400)
                rows = listing.payload.get("data")
                if not isinstance(rows, list):
                    raise ValueError("DailyMed list response missing data")
            except (OSError, KeyError, TypeError, ValueError) as exc:
                diagnostics.append(dict(source="DailyMed", query=term,
                    status="source_unavailable", error=type(exc).__name__, url=url))
                continue
            checked, matched, errors = 0, 0, []
            for item in rows[:3]:
                sid = item.get("setid") if isinstance(item, dict) else None
                if not isinstance(sid, str) or not UUID.fullmatch(sid):
                    errors.append("invalid_set_id")
                    continue
                try:
                    raw, receipt = net.read(BASE + "/" + sid + ".xml", ttl=7 * 86400)
                    row = spl(raw)
                    if row["set_id"].lower() != sid.lower():
                        raise ValueError("DailyMed setId mismatch")
                    checked += 1
                    matched += int(collect(row, receipt, "dailymed_xml"))
                except (OSError, KeyError, TypeError, ValueError, etree.XMLSyntaxError) as exc:
                    errors.append(type(exc).__name__)
            diagnostics.append(dict(source="DailyMed", query=term,
                status="partial" if errors else "checked_bounded", checked=checked, matched=matched,
                page_records=len(rows), errors=errors, receipt=listing.reference()))
    else:
        diagnostics.append(dict(source="DailyMed", status="remote_not_requested",
                                reason="Registry dossier available; local labels checked separately"))
    checked = any(d["status"] in {"local_checked", "checked_bounded", "partial"} for d in diagnostics)
    errors = any(d["status"] in {"source_unavailable", "partial"} for d in diagnostics)
    status = ("found" if records else "partial_no_exact_label" if checked and errors else
              "no_exact_label_in_checked_sources" if checked else
              "source_unavailable" if errors else "not_installed_or_not_searched")
    return dict(schema="pharmaradar.commercial.molecule_label_context.v1",
                status=status, coverage="partial" if errors else "bounded",
                records=records, sources=diagnostics, review_gates=dict(identity="pending", commercial="pending"),
                usable_in_financial_model=False,
                limitation="US label evidence only, not verified current FDA approval, Russian registration or trial evidence.")


def indication_mentions(label_context, condition):
    """Literal, dated US SPL mention only; no approval or negative inference."""
    def tokens(value):
        return re.findall(r"[^\W_]+", str(value or "").casefold(), flags=re.UNICODE)
    phrase = tokens(condition)
    matches = []
    for row in label_context.get("records", []):
        if (not isinstance(row, dict)
                or row.get("identity_scope") != "exact_active_ingredient_candidate"
                or row.get("jurisdiction") != "US"
                or row.get("usable_in_financial_model") is not False
                or not row.get("source_date") or not row.get("set_id")
                or not row.get("source") or not phrase):
            continue
        for part in row.get("indication_text_candidates", []):
            words = tokens(part)
            if any(words[i:i+len(phrase)] == phrase for i in range(len(words)-len(phrase)+1)):
                matches.append({k: row.get(k) for k in ("set_id", "version", "source_date", "url",
                    "source", "section_locator", "jurisdiction")})
                break
    return dict(status="dated_us_label_text_mention" if matches else
                "no_literal_mention_in_checked_labels" if label_context.get("records") else "label_evidence_unavailable",
                matches=matches, label_search_status=label_context.get("status"),
                russian_indication_status="not_verified", clinical_applicability="not_reviewed",
                usable_in_financial_model=False,
                limitation="Literal mention may be restricted or negated; verify full current product label and RU indication independently.")

"""Independent US SPL channel. An indication is not a guideline or an approval decision."""

from urllib.parse import urlencode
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
    return dict(
        set_id=ident,
        id=scalar("./d:id/@root"),
        effective_time=scalar("./d:effectiveTime/@value"),
        version=scalar("./d:versionNumber/@value"),
        indications_and_usage=chunks,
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
                    targets=targets,
                    checked=len(inputs),
                    matched=len(records),
                    scope="До 6 названий из локального каталога по показанию и импортированные инструкции. Только раздел 34067-9.",
                ),
            ]
        ),
    )

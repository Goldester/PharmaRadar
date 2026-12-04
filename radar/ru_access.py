"""Search dated procurement list records of the Russian Krug Dobra fund.

The checked snapshot is a human-reviewed transcription of two public HTML
tables; it is not an exhaustive legal register or an individual eligibility decision.
"""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen

from lxml import html
from radar.ru_registration import key

INDEX = Path(__file__).with_name("ru_access_index.json")
SCHEMA = "pharmaradar.ru_access_evidence.v1"
URL = "https://xn--80abfdb8athfre5ah.xn--p1ai/biblioteka-znaniy/perechni/perechen-dlya-zakupok/"


def norm(value):
    return re.sub(r"\s*\+\s*", "+", key(value))


def read_index(path=INDEX):
    path = Path(path)
    if path.stat().st_size > 8_000_000:
        raise ValueError("Access index too large")
    raw = path.read_bytes()
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("source_url") != URL or not isinstance(data.get("rows"), list):
        raise ValueError("Invalid access snapshot source or structure")
    observed = date.fromisoformat(data["observed_on"])
    if observed > datetime.now(timezone.utc).date():
        raise ValueError("Future observation date")
    counts = data.get("counts")
    if (not isinstance(counts, dict) or set(counts) != {"1", "2"}
            or any(type(n) is not int or not 1 <= n <= 10000 for n in counts.values())
            or len(data["rows"]) != sum(counts.values())
            or not isinstance(data.get("provenance"), str) or not data["provenance"]
            or not isinstance(data.get("scope"), str) or not data["scope"]
            or "general_age_rule" not in data):
        raise ValueError("Invalid access snapshot counts or provenance")
    for row in data["rows"]:
        if (not isinstance(row, dict) or type(row.get("list")) is not int or row["list"] not in (1, 2)
                or type(row.get("row")) is not int or not isinstance(row.get("name"), str) or not row["name"].strip()
                or not isinstance(row.get("decision_dates"), list) or not row["decision_dates"]):
            raise ValueError("Invalid access snapshot row")
    for group in (1, 2):
        items = [r for r in data["rows"] if r["list"] == group]
        if [r["row"] for r in items] != list(range(1, data["counts"][str(group)]+1)):
            raise ValueError("Incomplete or duplicate snapshot rows")
    for r in data["rows"]:
        if not r["name"] or not r["decision_dates"]:
            raise ValueError("Missing row evidence")
        for d in r["decision_dates"]:
            if date.fromisoformat(d) > observed:
                raise ValueError("Decision date later than observation")
    return data, hashlib.sha256(raw).hexdigest()


def text(node):
    return " ".join(" ".join(node.itertext()).split())


def parse_tables(raw, minimum_counts):
    """Extract both complete numbered drug tables; refuse truncated or ambiguous layouts."""
    root = html.fromstring(raw, parser=html.HTMLParser(encoding="utf-8"))
    tables = []
    for table in root.xpath("//table"):
        header = " ".join(text(n) for n in table.xpath(".//th"))
        if "Наименование лекарственного препарата" not in header or "Попечительского совета" not in header:
            continue
        items = []
        for tr in table.xpath(".//tr[td]"):
            cells = [text(n) for n in tr.xpath("./td")]
            if not cells or not cells[0].isdigit():
                continue
            if len(cells) != 4:
                raise ValueError("Unexpected procurement row width")
            dates = [datetime.strptime(d, "%d.%m.%Y").date().isoformat()
                     for d in re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", cells[3])]
            if not cells[1] or not dates:
                raise ValueError("Missing name or board date")
            items.append(dict(row=int(cells[0]), name=cells[1], decision_dates=dates))
        if items:
            tables.append(items)
    if len(tables) != 2:
        raise ValueError("Expected two dated drug tables")
    result = []
    for group, items in enumerate(tables, 1):
        if len(items) < minimum_counts[str(group)] or [r["row"] for r in items] != list(range(1, len(items)+1)):
            raise ValueError("Truncated or non-contiguous drug table")
        for row in items:
            result.append(dict(list=group, **row))
    return result


def fetch(url=URL):
    req = Request(url, headers={"User-Agent": "PharmaRadar source evidence/1.0"})
    with urlopen(req, timeout=20) as response:
        raw = response.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError("Response exceeds bounded HTML size")
        return raw


def search(inn, *, aliases=(), index=None, live=False, loader=fetch, raw_only=False):
    names = [inn, *aliases]
    if any(not isinstance(n, str) or not norm(n) for n in names):
        raise ValueError("Nonempty INN or explicit aliases required")
    terms = {norm(n) for n in names}
    result = dict(schema=SCHEMA, query=dict(inn=inn, aliases=list(aliases)), territory="RU",
                  program="Круг добра", checked_at=datetime.now(timezone.utc).isoformat(),
                  coverage="none", records=[], funded_patients=None, funded_share=None)
    from radar.source_profile import access_index_path
    if index is None:
        index = access_index_path(INDEX)
    try:
        data, digest = read_index(index)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(result, status="source_unavailable" if isinstance(exc, OSError) else "needs_manual_review",
                    source=dict(url=URL, observed_on=None, legal_currentness_verified=False), error=str(exc))
    source = dict(url=data["source_url"], observed_on=data["observed_on"],
                  provenance=data["provenance"], sha256=digest, counts=data["counts"],
                  scope=data["scope"], raw_sha256=data.get("raw_sha256"), legal_currentness_verified=False)
    result.update(source=source, general_age_rule=data["general_age_rule"])
    rows = data["rows"]
    if live:
        try:
            raw = loader(data["source_url"])
        except (OSError, TimeoutError, ValueError) as exc:
            return dict(result, status="source_unavailable", error=str(exc), live=True)
        try:
            live_rows = parse_tables(raw, data["counts"])
        except ValueError as exc:
            return dict(result, status="needs_manual_review", error=str(exc), live=True)
        # Only attach reviewed enrichment on exact row name + list + decision dates.
        # The criteria pages were reviewed separately; do not relabel as live-verified.
        reviewed = {(r["list"], norm(r["name"]), tuple(r["decision_dates"])):r for r in rows}
        rows = [dict(reviewed.get((r["list"], norm(r["name"]), tuple(r["decision_dates"])), {}), **r)
                for r in live_rows]
        source.update(observed_on=datetime.now(timezone.utc).date().isoformat(),
                      provenance="live_public_html", sha256=hashlib.sha256(raw).hexdigest(),
                      counts={str(g):sum(r["list"]==g for r in rows) for g in (1,2)})
    for r in rows:
        if raw_only:
            # A workspace import is not a reviewed enrichment/alias attestation.
            r = {k: r[k] for k in ("list", "row", "name", "decision_dates")}
        if not ({norm(r["name"]), norm(r.get("inn", r["name"]))} & terms):
            continue
        # Compound names and dosage annotations are not split into singleton INNs.
        # Exact raw strings remain searchable; selected reviewed aliases are explicit.
        result["records"].append(dict(
            source_record_id=f"KRUG:{source['observed_on']}:{r['list']}:{r['row']}",
            territory="RU", program="Круг добра", status="listed_in_checked_snapshot",
            inn=r.get("inn", r["name"]), raw_name=r["name"], form=r.get("form"), brand=r.get("brand"),
            source_url=source["url"], locator=dict(list=r["list"], row=r["row"]),
            purchaser="Минздрав / подведомственное казенное учреждение" if r["list"]==1 else "Фонд Круг добра",
            board_meeting_dates=r["decision_dates"], approval=r.get("approval"),
            effective_from=None, effective_until=None, status_as_of=source["observed_on"],
            eligibility=r.get("criteria", []), eligibility_coverage="partial" if r.get("criteria") else "not_reviewed",
            funded_patients=None, funded_share=None, individual_eligibility=None))
    result.update(status="found" if result["records"] else "not_found_in_checked_edition", coverage="partial",
                  limits=["Lists 1 and 2 only; not all RU programs or even all Fund channels.",
                          "Snapshot date and board decision dates are not inferred effective dates.",
                          "No exact match is not proof of exclusion; explicit aliases and combined products may need review.",
                          "Eligibility is separately reviewed for selected records only, never inferred from purchase listing.",
                          "No guarantee of individual approval, funded cohort, procurement volume or manufacturer revenue."])
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inn")
    cli.add_argument("--alias", action="append", default=[])
    cli.add_argument("--live", action="store_true")
    cli.add_argument("--index", type=Path, help="Local approved access snapshot")
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    result = search(args.inn, aliases=args.alias, live=args.live, index=args.index)
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)+"\n"
    if args.out:
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output, end="")
    return 0 if result["status"] in {"found","not_found_in_checked_edition"} else 2


if __name__ == "__main__":
    raise SystemExit(main())

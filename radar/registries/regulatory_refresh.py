"""Create a dated, replayable regulatory issue from official FDA, PMDA and NMPA files."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree

from lxml import html
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

ROOT = Path(__file__).resolve().parents[2]
REGULATORS = {"FDA": "US", "PMDA": "JP", "NMPA": "CN"}
COVERAGE = {"FDA": "Original NDA/BLA submissions with AP or TA in the supplied Drugs@FDA snapshot",
            "PMDA": "Numbered approval rows in the supplied Japanese fiscal-year new-drug list, including changes",
            "NMPA": "Certificate cancellations in the supplied numbered notices; national month completeness unknown"}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def iso(value):
    return date.fromisoformat(value).isoformat()


def atomic(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf8", newline="\n") as out:
            json.dump(obj, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def event(key, regulator, day, typ, polarity, obj, product, ingredient, holder, url, locator, detail):
    return dict(event_id=key, jurisdiction=REGULATORS[regulator], regulator=regulator, decision_date=iso(day),
                event_type=typ, polarity=polarity, object_id=obj, product=product, ingredient=ingredient,
                holder=holder, source_url=url, locator=locator, detail=detail, source_publication_date=None)


def fda(raw, src):
    def table(z, name):
        with z.open(name + ".txt") as s:
            yield from csv.DictReader(io.TextIOWrapper(s, encoding="windows-1252", errors="replace", newline=""),
                                      delimiter="\t", quoting=csv.QUOTE_NONE)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        apps = {r["ApplNo"]: r for r in table(z, "Applications") if r["ApplType"].strip() in {"NDA", "BLA"}}
        products = defaultdict(list)
        for row in table(z, "Products"):
            if row["ApplNo"] in apps:
                products[row["ApplNo"]].append(row)
        for row in table(z, "Submissions"):
            num, kind, status = row["ApplNo"], row["SubmissionType"].strip(), row["SubmissionStatus"].strip()
            if num not in apps or kind != "ORIG" or status not in {"AP", "TA"} or not row["SubmissionStatusDate"]:
                continue
            day = row["SubmissionStatusDate"][:10]
            app = apps[num]
            ident = app["ApplType"].strip() + num
            prods = products[num]
            names = sorted({p["DrugName"].strip() for p in prods if p["DrugName"].strip()})
            ingr = sorted({p["ActiveIngredient"].strip() for p in prods if p["ActiveIngredient"].strip()})
            sub = row["SubmissionNo"].strip()
            typ = ("original_application_tentative" if status == "TA" else
                   "original_application_approved" if sub == "1" else "additional_original_submission_approved")
            yield event(f"FDA:{ident}:{kind}:{sub}", "FDA", day, typ,
                        "positive" if status == "AP" else "tentative", ident, " / ".join(names) or None,
                        " / ".join(ingr) or None, app["SponsorName"].strip() or None,
                        "https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo=" + num,
                        f"Submissions.txt / {num} / {kind} / {sub}",
                        dict(status=status, submission_number=sub, application_products=names, application_ingredients=ingr,
                             product_fields_scope="application-level current snapshot"))


def jp_date(value, epoch):
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (float, int)):
        return from_excel(value, epoch).date().isoformat()
    m = re.fullmatch(r"(R|令和)?\s*(\d+)[.年/]\s*(\d+)[.月/]\s*(\d+)日?", str(value).strip(), re.I)
    if not m:
        raise ValueError(f"Unrecognized approval date {value!r}")
    return date(int(m[2]) + (2018 if m[1] else 0), int(m[3]), int(m[4])).isoformat()


def pmda(raw, src):
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for sheet in wb:
            for rid, values in enumerate(sheet.values, start=1):
                if len(values) < 7 or not isinstance(values[2], int):
                    continue
                area, dt, number, product, action, ingredient, notes = values[:7]
                day = jp_date(dt, wb.epoch)
                product = str(product or "").strip()
                if not product or not ingredient or not str(action or "").strip():
                    raise ValueError(f"Incomplete PMDA row {sheet.title}/{rid}")
                y, m, _ = map(int, day.split("-"))
                fy = y - (m < 4)
                corp = re.search(r"(?<!\d)(\d{13})(?!\d)", product)
                key = f"PMDA:{fy}:{day[:7]}:{number}"
                raw_action = re.sub(r"\s+", "", str(action))
                actions = set(re.findall("承認|一変", raw_action))
                if not actions or re.sub("承認|一変", "", raw_action):
                    raise ValueError(f"Unrecognized PMDA action {action!r}")
                kind = ("listed_approval_and_partial_change" if len(actions) == 2 else
                        "listed_partial_change" if "一変" in actions else "listed_approval")
                company = re.search(r"[(（]([^\n]*?)[、,]\s*\d{13}", product)
                yield event(key, "PMDA", day, kind, "positive", key.partition(":")[2],
                            product, str(ingredient).strip(), company[1].strip() if company else None, src["url"],
                            f"{sheet.title} / row {rid} / item {number}",
                            dict(action=str(action).strip(), indication_and_notes=str(notes or "").strip(),
                                 corporate_id=corp[1] if corp else None, area=str(area or "").strip(),
                                 identifier_basis="numbered monthly row, not a product authorization"))
    finally:
        wb.close()


def notice_info(raw):
    h = html.fromstring(raw.decode("utf8"))
    title = " ".join("".join(h.xpath("//h1//text()")).split())
    match = re.search(r"(\d+)个药品注册证书.*?(\d{4})年第(\d+)号", title)
    text = re.sub(r"\s+", "", h.text_content())
    stated = re.search(r"国家药监局(20\d{2})年(\d{1,2})月(\d{1,2})日", text)
    published = re.search(r"发布(?:时间|日期)[：:](\d{4}-\d{2}-\d{2})", text)
    annexes = set(h.xpath('//a[contains(@href,".docx")]/@href'))
    if not match or not stated or not published or len(annexes) != 1:
        raise ValueError("Notice does not unambiguously identify a cancellation, date, count and one DOCX")
    return dict(notice=f"{match[2]}-{match[3]}", expected=int(match[1]), published=iso(published[1]),
                decision=date(*map(int, stated.groups())).isoformat(), annex=annexes.pop())


def nmpa(raw, src, notice):
    meta = notice_info(notice)
    if src["url"] != meta["annex"]:
        raise ValueError("NMPA notice links a different annex")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        doc = ElementTree.fromstring(z.read("word/document.xml"))
    tables = doc.findall(".//{*}tbl")
    if len(tables) != 1:
        raise ValueError("Unknown NMPA document layout")
    rows = [["".join(x.text or "" for x in cell.iterfind(".//{*}t")).strip()
             for cell in tr.findall("{*}tc")] for tr in tables[0].findall("{*}tr")]
    if rows[0][:3] != ["序号", "药品通用名称", "批准文号"] or len(rows)-1 != meta["expected"]:
        raise ValueError("Announced count or certificate columns disagree")
    seen = set()
    for idx, values in enumerate(rows[1:], 1):
        number, name, cert, form, strength, holder, reason = values
        cert = "".join(cert.split())
        if int(number) != idx or not cert or cert in seen or not name:
            raise ValueError("Invalid NMPA certificate row")
        seen.add(cert)
        r = event(f"NMPA:{meta['notice']}:{cert}", "NMPA", meta["decision"], "registration_certificate_cancelled",
                  "negative", cert, name, None, holder, src["url"], f"{meta['notice']} / item {number}",
                  dict(form=form, strength=strength, reason=reason, notice=meta["notice"],
                       notice_url=src["notice_url"], publication_basis="publication on the supplied notice page"))
        r["source_publication_date"] = meta["published"]
        yield r


def input_bytes(base, src, prefix=""):
    value = (base / src[prefix + "file"]).read_bytes()
    if sha(value) != src[prefix + "sha256"]:
        raise ValueError(f"Snapshot checksum mismatch: {src[prefix+'file']}")
    return value


def read_confirmations(path):
    if not path:
        return {}
    packed = json.loads(path.read_bytes())
    result = {}
    for p in packed["confirmations"]:
        key = p["event_id"]
        digest = p.get("raw_sha256")
        if key in result or not p["url"].startswith("https://") or (digest and not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("Duplicate or incomplete publication confirmation")
        if not digest:
            excerpt = input_bytes(path.parent, p, "excerpt_").decode("utf-8")
            if not all(p[k] in excerpt for k in ("date_evidence", "action_evidence", "url")):
                raise ValueError("Publication proof excerpt does not match")
        if p["product_token"].casefold() not in p["action_evidence"].casefold():
            raise ValueError("Evidence does not identify the proposed product")
        token = re.sub(r"(\d+)(?:st|nd|rd|th)\b", r"\1", p["date_evidence"])
        token = re.sub(r"\s*([年月日])\s*", r"\1", token)
        for pattern in ("%Y-%m-%d", "%Y.%m.%d", "%Y年%m月%d日", "%d %B %Y", "%B %d, %Y"):
            try:
                documented = datetime.strptime(token.strip(), pattern).date().isoformat()
                break
            except ValueError:
                pass
        else:
            raise ValueError("Unparsed publication date evidence")
        if documented != iso(p["publication_date"]) or not p["publisher"] or not p["action_evidence"].strip():
            raise ValueError("Inconsistent dated source evidence")
        result[key] = p
    return result


def build(manifest_path, start, through, previous=None, basis="decision", confirmations=None):
    start, through = iso(start), iso(through)
    if start > through:
        raise ValueError("Start follows end")
    if basis not in {"decision", "publication"}:
        raise ValueError("Unknown date basis")
    manifest = json.loads(manifest_path.read_bytes())
    proofs, checked = read_confirmations(confirmations), set()
    previous_rows = previous["ledger"] if previous else {}
    ledger, issue, coverage = dict(previous_rows), {}, []
    for src in manifest["sources"]:
        regulator = src["regulator"]
        raw = input_bytes(manifest_path.parent, src)
        rows = nmpa(raw, src, input_bytes(manifest_path.parent, src, "notice_")) if regulator == "NMPA" else {"FDA": fda, "PMDA": pmda}[regulator](raw, src)
        total, count, seen, dates, decision_rows, unknown_public = 0, 0, set(), [], 0, 0
        observed = iso(src["observed_on"])
        for r in rows:
            key, day = r["event_id"], r["decision_date"]
            if key in seen:
                raise ValueError(f"Duplicate source key {key}")
            seen.add(key)
            total += 1
            dates.append(day)
            proof = proofs.get(key)
            published = r["source_publication_date"]
            public_url = r["detail"].get("notice_url")
            if proof:
                if (any(proof[k] != r[k] for k in ("event_type", "object_id", "decision_date"))
                        or not r["product"] or proof["product_token"].casefold() not in r["product"].casefold()
                        or not day <= proof["publication_date"] <= observed):
                    raise ValueError("Publication confirmation does not match event identity, action, product and decision: " + key)
                checked.add(key)
                if not published or proof["publication_date"] < published:
                    published, public_url = proof["publication_date"], proof["url"]
            if start <= day <= through:
                decision_rows += 1
                unknown_public += int(not published or published > through)
            selected_day = day if basis == "decision" else published
            if not selected_day or not start <= selected_day <= through:
                continue
            if day > observed or (r["source_publication_date"] and not day <= r["source_publication_date"] <= observed):
                raise ValueError("Source observation or publication precedes its decision")
            # A changed URL or new digest for the whole rolling file does not change a decision.
            decision_fields = {k:v for k,v in r.items() if k not in {"source_url", "locator", "source_publication_date"}}
            decision_fields["detail"] = {k:v for k,v in r["detail"].items() if k not in {"notice_url", "publication_basis"}}
            fingerprint = sha(json.dumps(decision_fields, ensure_ascii=False, sort_keys=True).encode())
            if key in issue:
                if ledger[key]["fingerprint"] != fingerprint:
                    raise ValueError(f"Conflicting evidence for {key}")
                continue
            prior = previous_rows.get(key)
            if prior and observed < prior["last_observed_at"]:
                raise ValueError(f"Older observation than prior run for {key}")
            change = ("revised" if prior["fingerprint"] != fingerprint else "unchanged") if prior else ("first_observed" if previous else "baseline")
            first = prior["first_observed_at"] if prior else observed
            available = bool(published and published <= through)
            r.update(source_publication_date=published if available else None, public_source_url=public_url if available else None,
                     published_after_window=published if published and published > through else None,
                     public_evidence_by_cutoff=available, first_observed_at=first, observed_at=observed, change=change,
                     source_dataset_url=src["url"], snapshot_sha256=src["sha256"])
            issue[key] = r
            ledger[key] = dict(fingerprint=fingerprint, first_observed_at=first, last_observed_at=observed)
            count += 1
        coverage.append(dict(regulator=regulator, status="document_scope" if regulator == "NMPA" else "snapshot_scope",
                             scope=COVERAGE[regulator], source_url=src["url"],
                             sha256=src["sha256"], observed_on=observed, parsed_records=total,
                             unique_period_records=count, decisions_in_period=decision_rows,
                             decisions_without_public_proof_by_cutoff=unknown_public, earliest_record=min(dates, default=None),
                             latest_record=max(dates, default=None)))
    if set(proofs) != checked:
        raise ValueError("Confirmation IDs absent from supplied source snapshots: " + ", ".join(sorted(set(proofs)-checked)))
    for regulator in sorted(set(REGULATORS) - {s["regulator"] for s in manifest["sources"]}):
        coverage.append(dict(regulator=regulator, status="not_acquired", scope=COVERAGE[regulator],
                             unique_period_records=None))
    return dict(schema_version=1, window=dict(start=start, through=through, basis=basis+"_date_inclusive"),
                coverage=coverage, acquisition_issues=manifest.get("issues", []),
                events=sorted(issue.values(), key=lambda r:(r["decision_date"], r["event_id"])), ledger=ledger)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Manifest of lawful archived primary files with SHA-256")
    parser.add_argument("--from", dest="start", required=True)
    parser.add_argument("--through", required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--basis", choices=("decision", "publication"), default="decision")
    parser.add_argument("--confirmations", type=Path, help="Reviewed dated primary-source disclosures matched to registry IDs")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prior = json.loads(args.previous.read_bytes()) if args.previous else None
    result = build(args.input, args.start, args.through, prior, args.basis, args.confirmations)
    atomic(args.out, result)
    print(len(result["events"]), "regulatory records", dict(Counter(e["regulator"] for e in result["events"])))

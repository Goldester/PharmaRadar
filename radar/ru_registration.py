"""Exact INN lookup in a dated Russian GRLS workbook; no live-status inference."""
import argparse
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import re
from openpyxl import load_workbook

from radar.catalog.ingredient_names import name_key

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/evidence/dossier_competitors"
DEFAULT = FOLDER / "grls_active_20261126.xlsx"
MANIFEST = FOLDER / "sources.json"
PORTAL = "https://grls.minzdrav.gov.ru/grls.aspx"
SPEC = "https://minzdrav.gov.ru/documents/9892-opisanie-tehnicheskih-trebovaniy-k-vzaimodeystviyu-informatsionnoy-sistemy-posrednicheskoy-tsifrovoy-platformy-s-gosudarstvennoy-informatsionnoy-sistemoy-reestrom"
SCHEMA = "pharmaradar.ru_registration_evidence.v1"
# Verified positional layout of the existing, hash-bound workbook. Never use
# this fallback for another file. Other exports must identify their headers.
PINNED_COLUMNS = dict(certificate=2, registration_date=3, expiry_date=4,
                      holder=6, holder_country=7, trade_name=8, inn=9)
STATUSES = {
    "действующий": "listed_active",
    "действует на подтверждении государственной регистрации": "listed_pending_confirmation",
    "действует в иностранных упаковках": "listed_foreign_packaging",
    "выдано по правилам еаэс": "listed_eaeu_rules",
}
HEADERS = {
    "certificate": ("номер регистрационного удостоверения", "номер ру", "регистрационное удостоверение"),
    "registration_date": ("дата регистрации",),
    "expiry_date": ("дата окончания действия",),
    "cancellation_date": ("дата аннулирования",),
    "holder": ("юридическое лицо, на имя которого выдано", "держатель регистрационного удостоверения", "держатель ру"),
    "holder_country": ("страна держателя", "страна юридического лица"),
    "trade_name": ("торговое наименование",),
    "inn": ("международное непатентованное", "мнн"),
    "forms": ("формы выпуска", "лекарственная форма"),
    "manufacturing_stages": ("сведения о стадиях производства", "стадии производства"),
    "essential_list": ("жнвлп", "жизненно необходимых и важнейших"),
}
REQUIRED = {"certificate", "inn", "trade_name", "registration_date", "holder"}


def key(value):
    return name_key(str(value or "")).replace("ё", "е")


def scalar(value):
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    return str(value).strip() if value is not None else None


def value_at(row, col):
    return scalar(row[col]) if col is not None and col < len(row) else None


def day(value):
    if not value:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def flag(value):
    if key(value) in {"да", "yes", "true", "1"}:
        return True
    if key(value) in {"нет", "no", "false", "0"}:
        return False
    return None


def find_columns(top):
    # Map only unambiguous, co-located headers; no guessed columns.
    for _, row in top:
        mapping = {}
        for field, labels in HEADERS.items():
            candidates = [i for i, cell in enumerate(row)
                          if any(key(cell) == label or (len(label) > 5 and label in key(cell))
                                 for label in labels)]
            if len(candidates) == 1:
                mapping[field] = candidates[0]
        if REQUIRED <= mapping.keys() and len(set(mapping.values())) == len(mapping):
            return mapping
    return {}


def search(inn, *, aliases=(), workbook=DEFAULT, snapshot_date=None, sheet="Действующий"):
    query = [inn, *aliases]
    if any(not isinstance(n, str) or not key(n) for n in query):
        raise ValueError("Supply a nonempty INN and explicit spelling aliases")
    terms = {key(n) for n in query}
    workbook = Path(workbook)
    raw = workbook.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    pinned = workbook.resolve() == DEFAULT.resolve()
    if pinned:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        source = manifest["sources"][DEFAULT.name]
        if digest != source["sha256"]:
            raise ValueError("GRLS archived workbook checksum mismatch")
        if snapshot_date and snapshot_date != manifest["retrieved_utc"]:
            raise ValueError("Snapshot date disagrees with pinned manifest")
        snapshot_date = manifest["retrieved_utc"]
    else:
        source = {}
    if not snapshot_date:
        raise ValueError("External workbook requires explicit snapshot_date")
    snapshot_date = date.fromisoformat(snapshot_date).isoformat()
    sheet_status = STATUSES.get(key(sheet).replace("_", " "))
    if sheet_status is None:
        raise ValueError("Unsupported status sheet; review official specification")
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    records = []
    try:
        ws = wb[sheet]
        rows = enumerate(ws.values, 1)
        top = []
        for _ in range(20):
            item = next(rows, None)
            if item is None:
                break
            top.append(item)
        columns = find_columns(top)
        if pinned:
            if sheet != "Действующий":
                raise ValueError("Pinned archive contains active sheet only")
            # Existing competitor builder verifies row 3 / column D.
            marker = value_at(dict(top).get(3, ()), 3) or ""
            expected = date.fromisoformat(snapshot_date).strftime("%d.%m.%Y")
            if expected not in marker:
                raise ValueError("Pinned workbook date marker mismatch")
            if any(columns.get(k, v) != v for k, v in PINNED_COLUMNS.items()):
                raise ValueError("Pinned workbook header conflicts with known layout")
            columns = {**columns, **PINNED_COLUMNS}
        elif not columns:
            raise ValueError("Unrecognized GRLS header; no status conclusion")
        # Replay the inspected prefix as it can already contain data rows.
        from itertools import chain
        for row_number, row in chain(top, rows):
            get = lambda field: value_at(row, columns.get(field))
            original = get("inn")
            if key(original) not in terms:
                continue
            certificate = get("certificate")
            if not certificate or not get("trade_name") or not get("holder"):
                raise ValueError(f"Incomplete matching GRLS record at row {row_number}")
            raw_dates = {field: get(field) for field in
                         ("registration_date", "expiry_date", "cancellation_date")}
            records.append(dict(
                source_record_id=f"GRLS:{digest}:{sheet}:{row_number}",
                territory="RU", source_status=sheet, registration_status=sheet_status,
                status_as_of=snapshot_date, source_url=source.get("url", PORTAL),
                locator=dict(file=workbook.name, sheet=sheet, row=row_number),
                match_basis="exact_inn_or_explicit_alias", matched_inn=original,
                registration_number=certificate, trade_name=get("trade_name"),
                holder=get("holder"), holder_country=get("holder_country"),
                dates={k: day(v) for k, v in raw_dates.items()}, raw_dates=raw_dates,
                essential_list=flag(get("essential_list")),
                essential_list_raw=get("essential_list"),
                forms_raw=get("forms"), manufacturing_stages_raw=get("manufacturing_stages"),
                original_product=None, actual_availability=None, access_programs=None,
                freedom_to_operate=None, manufacturing_readiness=None))
    finally:
        wb.close()
    return dict(schema=SCHEMA, query=dict(inn=inn, aliases=list(aliases)),
                territory="RU", status="found" if records else "not_found_in_checked_snapshot",
                coverage="partial", source=dict(id="GRLS", url=source.get("url", PORTAL),
                    specification_url=SPEC, archive_url=source.get("archive_url"),
                    snapshot_date=snapshot_date, sha256=digest, sheet=sheet,
                    provenance="manifest_hash_verified" if pinned else "user_supplied_unverified",
                    retrieved_at=source.get("retrieved_at") or (snapshot_date if pinned else None),
                    columns=columns),
                checked_at=datetime.now(timezone.utc).isoformat(), records=records,
                limits=["Only one supplied status sheet and its snapshot date; not current legal status.",
                        "Exact full INN field or explicitly supplied alias; no automatic cross-language, salt or combination resolution.",
                        "No match is not proof of non-registration. No original, stock, access, FTO or capacity claim.",
                        "External workbooks have caller-provided provenance/date; verify against the official portal."])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inn")
    cli.add_argument("--alias", action="append", default=[])
    cli.add_argument("--workbook", type=Path, default=DEFAULT)
    cli.add_argument("--snapshot-date")
    cli.add_argument("--sheet", default="Действующий")
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    try:
        result = search(args.inn, aliases=args.alias, workbook=args.workbook,
                        snapshot_date=args.snapshot_date, sheet=args.sheet)
    except (OSError, ValueError, KeyError) as exc:
        result = dict(schema=SCHEMA, query=dict(inn=args.inn, aliases=args.alias),
                      territory="RU", status="source_unavailable" if isinstance(exc, OSError)
                      else "needs_manual_review", coverage="none", records=[], error=str(exc))
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.out:
        args.out.write_text(output, encoding="utf-8")
    else:
        print(output, end="")
    return 0 if result["status"] in {"found", "not_found_in_checked_snapshot"} else 2


if __name__ == "__main__":
    raise SystemExit(main())

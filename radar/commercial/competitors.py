"""Auditable Russian competitor environment from GRLS, MoH prices and local EIS snapshots."""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from html import escape

from openpyxl import load_workbook

from .prices import search_prices_all
from .sources import SourceError

ROOT = Path(__file__).resolve().parents[2]
GRLS_DEFAULT = ROOT / "data/evidence/dossier_competitors/grls_active_20261126.xlsx"
GRLS_MANIFEST = ROOT / "data/evidence/dossier_competitors/sources.json"
PROCUREMENT_DEFAULT = ROOT / "data/evidence/procurement"


def norm(value):
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    return "".join(ch for ch in text if ch.isalnum())


def clean(value):
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    text = " ".join(str(value).split())
    return text or None


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def parse_grls_rows(rows, target_inn, as_of, *, identity_lookup=False):
    marker = None
    products = []
    scanned = 0
    for idx, row in enumerate(rows, start=1):
        row = list(row)
        if idx == 3 and len(row) > 3:
            marker = clean(row[3])
        if idx <= 3 or len(row) < 10:
            continue
        registration, inn = clean(row[2]), clean(row[9])
        if registration and inn:
            scanned += 1
        if identity_lookup:
            from .identity_resolution import key, transliterate
            query_key = key(target_inn)
            # Exact literal names and separately marked cross-script INN hints.
            product = clean(row[8])
            literal_match = query_key in {key(inn), key(product)}
            transliteration_match = (bool(inn) and query_key.isascii()
                and not key(inn).isascii() and transliterate(inn) == query_key)
            if not (literal_match or transliteration_match):
                continue
        elif norm(inn) != norm(target_inn):
            continue
        if not registration or not clean(row[8]):
            continue
        products.append({
            "registration": registration, "registered": clean(row[3]),
            "stated_expiry": clean(row[4]), "holder": clean(row[6]),
            "country": clean(row[7]), "product": clean(row[8]), "inn": inn,
            "status": "Действующий", "source_row": idx,
            "snapshot_date": as_of,
        })
    expected_marker = date.fromisoformat(as_of).strftime("%d.%m.%Y")
    if not marker or expected_marker not in marker:
        raise ValueError("GRLS sheet date marker is absent or differs from the pinned snapshot")
    if scanned == 0:
        raise ValueError("GRLS workbook layout changed: no registration/INN rows detected")
    return products, {"rows_scanned": scanned, "date_marker": marker}


def load_grls(target_inn, workbook_path=GRLS_DEFAULT, manifest_path=GRLS_MANIFEST, *, identity_lookup=False):
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    sources = manifest.get("sources", {})
    filename = Path(workbook_path).name
    source = sources.get(filename)
    if not source or not source.get("sha256"):
        raise ValueError(f"GRLS source receipt missing for {filename}")
    if digest(workbook_path) != source["sha256"]:
        raise ValueError("GRLS workbook SHA-256 mismatch; restore the pinned snapshot")
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        if "Действующий" not in workbook.sheetnames:
            raise ValueError("GRLS workbook has no Действующий worksheet")
        products, coverage = parse_grls_rows(workbook["Действующий"].values, target_inn,
                                              manifest["retrieved_utc"], identity_lookup=identity_lookup)
    finally:
        workbook.close()
    return {
        "status": "snapshot_parsed", "as_of": manifest["retrieved_utc"],
        "source_url": source.get("url"), "archive_url": source.get("archive_url"),
        "archive_sha256": source.get("archive_sha256"), "sha256": source["sha256"],
        "coverage": coverage, "products": products,
        "limitation": "Only the pinned active-products sheet is parsed. An INN match does not prove indication, treatment line, current supply or market share.",
    }


def _list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _decimal(value):
    try:
        result = Decimal(str(value).replace(" ", "").replace(",", "."))
        return result if result.is_finite() else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _positions(line):
    drug = (line.get("drugPurchaseObjectInfo") or {}).get("drugInfoUsingReferenceInfo") or {}
    mnn_info = (drug.get("MNNsInfo") or {}).get("MNNInfo") or {}
    names = _list((mnn_info.get("positionsTradeName") or {}).get("positionTradeName"))
    return mnn_info.get("MNNName"), names


def parse_procurement_snapshot(path, target_inn):
    path = Path(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    docs = payload.get("docs")
    if not isinstance(docs, list):
        raise ValueError(f"{path.name}: missing docs list")
    source_sha = payload.get("raw_response_sha256")
    if not re.fullmatch(r"[0-9a-f]{64}", str(source_sha or "")):
        raise ValueError(f"{path.name}: invalid upstream response SHA-256")
    result, contracts_seen, checked_lines = [], set(), 0
    for doc in docs:
        if doc.get("doc_type") != "contract":
            continue
        contract = doc.get("source") or {}
        contract_no = clean(contract.get("regNum"))
        if not contract_no:
            continue
        lines = _list((contract.get("products") or {}).get("product"))
        all_sums = [_decimal(line.get("sum")) for line in lines if isinstance(line, dict)]
        contract_sum = _decimal((contract.get("priceInfo") or {}).get("price"))
        reconciles = bool(all_sums) and all(x is not None for x in all_sums) and contract_sum is not None \
            and sum(all_sums, Decimal("0")) == contract_sum
        for line in lines:
            if not isinstance(line, dict):
                continue
            mnn, positions = _positions(line)
            if norm(mnn) != norm(target_inn):
                continue
            checked_lines += 1
            unit_code = clean((line.get("OKEI") or {}).get("code"))
            unit_name = clean((mnn_info_unit(line)) or (line.get("OKEI") or {}).get("name"))
            line_price = _decimal(line.get("price"))
            quantity = _decimal(line.get("quantity"))
            line_sum = _decimal(line.get("sum"))
            vat = line.get("VATRateInfo") or {}
            for position in positions:
                if not isinstance(position, dict):
                    continue
                dosage = position.get("dosageInfo") or {}
                strength_name = clean(dosage.get("dosageName"))
                strength_value = _decimal(dosage.get("dosageValue"))
                strength_label = clean(dosage.get("dosageGRLSValue")) or clean(dosage.get("dosageNormName"))
                form = clean((position.get("medicamentalFormInfo") or {}).get("medicamentalFormName"))
                pack = (position.get("packagingsInfo") or {}).get("packagingInfo") or {}
                primary_pack = clean((pack.get("primaryPackagingInfo") or {}).get("primaryPackagingName"))
                pack_quantity = clean(pack.get("drugQuantity"))
                trade = (position.get("tradeInfo") or {}).get("tradeName")
                certificate = clean(position.get("certificateNumber"))
                manufacturer = clean((position.get("manufacturerInfo") or {}).get("manufacturerName"))
                rub_per_mg = None
                if (unit_code == "111" and strength_name and strength_name.casefold() in {"мг/мл", "mg/ml"}
                        and strength_value and strength_value > 0 and line_price is not None):
                    rub_per_mg = line_price / strength_value
                result.append({
                    "contract_number": contract_no, "contract_subject": clean(contract.get("contractSubject")),
                    "signed_date": clean(contract.get("signDate")), "published_date": clean(contract.get("publishDate")),
                    "contract_total_rub_as_reported": str(contract_sum) if contract_sum is not None else None,
                    "contract_total_reconciles_to_lines": reconciles,
                    "inn": clean(mnn), "trade_name": clean(trade), "registration": certificate,
                    "dosage_form": form, "strength": strength_label, "strength_value": str(strength_value) if strength_value is not None else None,
                    "strength_unit": strength_name, "primary_packaging": primary_pack,
                    "pack_quantity_raw": pack_quantity, "manufacturer": manufacturer,
                    "line_quantity": str(quantity) if quantity is not None else None,
                    "line_unit_code": unit_code, "line_unit_name": unit_name,
                    "unit_price_rub_as_reported": str(line_price) if line_price is not None else None,
                    "line_sum_rub_as_reported": str(line_sum) if line_sum is not None else None,
                    "vat_code": clean(vat.get("VATCode")), "vat_name": clean(vat.get("VATName")),
                    "price_per_mg_rub_as_reported": str(rub_per_mg) if rub_per_mg is not None else None,
                    "price_per_60mg_rub_as_reported": str(rub_per_mg * 60) if rub_per_mg is not None else None,
                    "allocation_status": "single_trade_presentation" if len(positions) == 1 else "shared_line_multiple_presentations",
                    "source_url": payload.get("mirror_url"), "source_file": path.name,
                    "download_date_utc": payload.get("download_date_utc"),
                    "upstream_response_sha256": source_sha, "local_file_sha256": digest(path),
                    "price_basis": "EIS contract line as reported; VAT treatment not independently normalized",
                })
        contracts_seen.add(contract_no)
    return {
        "file": path.name, "mirror_url": payload.get("mirror_url"),
        "download_date_utc": payload.get("download_date_utc"),
        "upstream_response_sha256": source_sha, "local_file_sha256": digest(path),
        "contract_documents": len(contracts_seen), "target_inn_lines": checked_lines,
        "observations": result,
        "limitation": "Only locally archived contract documents are searched. No live EIS query is performed. Shared lines and package allocations are not split.",
    }


def mnn_info_unit(line):
    drug = (line.get("drugPurchaseObjectInfo") or {}).get("drugInfoUsingReferenceInfo") or {}
    mnn_info = (drug.get("MNNsInfo") or {}).get("MNNInfo") or {}
    return (mnn_info.get("dosageUser") or {}).get("dosageUserName")


def registration_key(value):
    return norm(value)


def link_procurement_prices(procurement_rows, price_rows, grls_by_reg):
    by_registration = {}
    for price in price_rows:
        key = (registration_key(price.get("registration")), norm(price.get("inn")))
        by_registration.setdefault(key, []).append(price)
    linked = []
    for row in procurement_rows:
        key = registration_key(row.get("registration"))
        same_reg = by_registration.get((key, norm(row.get("inn"))), []) if key else []
        # Registration-level link only. Pack, dose and effective-date equivalence remain review items.
        linked.append({
            **row,
            "grls_match": grls_by_reg.get(key) if key else None,
            "price_registry_matches": same_reg,
            "price_registry_match_status": "same_registration_candidate" if same_reg else "no_same_registration_price_row",
            "match_basis": "exact_registration_number" if key and grls_by_reg.get(key) else "no_exact_GRLS_registration_match",
        })
    return linked


def build_competitor_report(inn, cache, offline=False, grls_path=GRLS_DEFAULT,
                            grls_manifest=GRLS_MANIFEST, procurement_dir=PROCUREMENT_DEFAULT):
    if not inn or len(str(inn)) > 200:
        raise ValueError("Provide a confirmed Russian INN")
    grls = load_grls(inn, grls_path, grls_manifest)
    grls_by_reg = {registration_key(x["registration"]): x for x in grls["products"]}
    try:
        prices = search_prices_all(inn, cache, offline=offline)
    except (SourceError, ValueError, OSError) as exc:
        prices = {"status": "unavailable_or_blocked", "error": str(exc), "rows": [],
                  "reported_count": None, "complete": False}
    price_matches, unmatched_prices = [], []
    for price in prices.get("rows", []):
        grls_row = grls_by_reg.get(registration_key(price.get("registration")))
        record = {"price": price, "grls_match": grls_row,
                  "match_basis": "exact_registration_number_and_requested_INN" if grls_row else "no_exact_GRLS_registration_match"}
        (price_matches if grls_row else unmatched_prices).append(record)

    snapshots = []
    folder = Path(procurement_dir)
    if folder.is_dir():
        for path in sorted(folder.glob("gosplan_*.json")):
            snapshots.append(parse_procurement_snapshot(path, inn))
    procurement_rows = [row for snapshot in snapshots for row in snapshot["observations"]]
    procurement_matches = link_procurement_prices(procurement_rows, prices.get("rows", []), grls_by_reg)
    return {
        "schema": "pharmaradar.commercial.competitors.v1",
        "inn": inn, "source_scope": "pinned GRLS snapshot + local EIS contract archives + Ministry of Health price-registry query/cache",
        "price_registry_mode": "offline_cache" if offline else "live_or_cache",
        "grls": grls, "price_registry": prices,
        "price_rows_matched_to_grls": price_matches,
        "price_rows_without_grls_match": unmatched_prices,
        "procurement_snapshots": snapshots,
        "procurement_observations": procurement_matches,
        "summary": {
            "grls_active_product_rows": len(grls["products"]),
            "price_rows": len(prices.get("rows", [])),
            "price_rows_exactly_matched_to_grls": len(price_matches),
            "price_rows_without_exact_grls_match": len(unmatched_prices),
            "local_procurement_snapshots": len(snapshots),
            "local_procurement_contract_lines": len(procurement_matches),
            "procurement_lines_exactly_matched_to_grls": sum(x["grls_match"] is not None for x in procurement_matches),
            "procurement_lines_with_same_registration_price_candidate": sum(bool(x["price_registry_matches"]) for x in procurement_matches),
        },
        "interpretation": [
            "INN identifies the active substance, not the target indication or treatment line.",
            "Only exact registration-number matches link price/procurement rows to GRLS products.",
            "Price ceiling and contract unit price are separate observations; neither is assumed to be manufacturer net revenue.",
            "No local procurement rows means no observation in the archived sample, not absence of procurement in Russia.",
            "Dose, form, pack size, tax, contract quantity and supply terms need review before price comparison.",
        ],
    }


def render_competitors(report):
    out = [
        "<!doctype html><html lang='ru'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>PharmaRadar · конкуренты</title>",
        "<style>body{font:15px system-ui;max-width:1100px;margin:30px auto;padding:0 16px;color:#183148}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #ddd;text-align:left;padding:7px;vertical-align:top}section{margin:24px 0;padding:16px;border:1px solid #ccd5df;border-radius:8px}.warn{background:#fff4d8;padding:12px}a{color:#176193}</style>",
        f"<h1>Конкурентное окружение · {escape(report['inn'])}</h1>",
        "<p class='warn'>Совпадение по МНН не доказывает совпадение показания, линии терапии или когорты. Реестровая цена не равна чистой цене производителя. Отсутствие строки в локальном архиве закупок не означает отсутствие закупок.</p>",
    ]
    grls = report["grls"]
    out.append(f"<section><h2>ГРЛС · действующие регистрации</h2><p>Снимок: {escape(str(grls['as_of']))}; SHA-256: {escape(grls['sha256'])}</p>")
    out.append("<table><tr><th>РУ</th><th>Препарат</th><th>Держатель</th><th>Страна</th><th>Регистрация</th><th>Срок</th></tr>")
    for row in grls["products"]:
        out.append("<tr>" + "".join(f"<td>{escape(str(row.get(k) or '—'))}</td>" for k in
                    ("registration", "product", "holder", "country", "registered", "stated_expiry")) + "</tr>")
    out.append("</table></section>")
    prices = report["price_registry"]
    out.append("<section><h2>Предельные цены Минздрава</h2>")
    if prices.get("error"):
        out.append(f"<p>{escape(prices['error'])}</p>")
    out.append(f"<p>Строк найдено: {escape(str(len(prices.get('rows', []))))}; страниц: {escape(str(prices.get('pages_checked', 0)))}; полный охват: {escape(str(prices.get('complete', False)))}</p>")
    pack_summary = report.get("price_pack_match_summary") or {}
    if pack_summary:
        out.append(f"<p>Сопоставление упаковки: {escape(str(pack_summary.get('status')))}; точных вариантов: {escape(str(pack_summary.get('exact_pack_matches', 0)))}; требуют проверки: {escape(str(pack_summary.get('needs_manual_review', 0)))}. {escape(str(pack_summary.get('reason') or ''))}</p>")
        out.append(f"<p>Ручной импорт при недоступности источника: {escape(str(pack_summary.get('manual_import_path')))} · {escape(str(pack_summary.get('manual_import_endpoint')))}</p>")
    out.append("<table><tr><th>Реестровая запись</th><th>РУ</th><th>Форма / дозировка / упаковка</th><th>Цена без НДС, ₽</th><th>Действует</th><th>Совпадение с ГРЛС</th><th>Статус упаковки</th><th>Разобранные атрибуты</th><th>URL записи</th><th>Причина / ограничение</th></tr>")
    price_rows = list(report.get("price_rows_matched_to_grls") or [])
    price_rows.extend(report.get("price_rows_needing_pack_review") or [])
    price_rows.extend(report.get("price_rows_inactive") or [])
    price_rows.extend(report.get("price_rows_without_grls_match") or [])
    for item in price_rows:
        row = item.get("price") or item
        parsed = row.get("parsed_pack") or {}
        pack_label = (", ".join(str(parsed.get(k)) for k in ("form", "strength", "strength_unit")
                                if parsed.get(k)) +
                      (f"; {parsed.get('units_per_pack')} {parsed.get('unit')}"
                       if parsed.get("units_per_pack") and parsed.get("unit") else "") +
                      (f"; {parsed.get('volume_ml')} мл" if parsed.get("volume_ml") else "") +
                      (f"; {parsed.get('doses_per_pack')} доз" if parsed.get("doses_per_pack") else ""))
        status = item.get("pack_match_status") or "no_grls_registration_match"
        reason = item.get("pack_match_reason") or item.get("match_basis") or "Не сопоставлено с действующей регистрацией ГРЛС."
        out.append(f"<tr><td>{escape(str(row.get('registry_id')))}</td><td>{escape(str(row.get('registration')))}</td><td>{escape(str(row.get('presentation')))}</td><td>{escape(str(row.get('ceiling_rub_ex_vat')))}</td><td>{escape(str(row.get('active_marker')))}</td><td>{escape(str(item.get('match_basis') or '—'))}</td><td>{escape(str(status))}</td><td>{escape(pack_label or 'не разобрана')}</td><td>{escape(str(row.get('registry_url') or '—'))}</td><td>{escape(str(reason))}</td></tr>")
    out.append("</table></section>")
    out.append("<section><h2>ЕИС · сохранённые контракты</h2>")
    out.append(f"<p>Локальных снимков: {len(report['procurement_snapshots'])}; строк по МНН: {len(report['procurement_observations'])}. Живой поиск по ЕИС не выполняется.</p>")
    out.append("<table><tr><th>Дата</th><th>Контракт</th><th>Торговое название / РУ</th><th>Форма / дозировка</th><th>Цена единицы, ₽</th><th>Количество</th><th>НДС</th><th>РУ в ГРЛС</th><th>Строки реестра цен</th></tr>")
    for row in report["procurement_observations"]:
        out.append("<tr>" + "".join(f"<td>{escape(str(value or '—'))}</td>" for value in (
            row.get("signed_date"), row.get("contract_number"), (row.get("trade_name") or "") + " / " + (row.get("registration") or ""),
            (row.get("dosage_form") or "") + " / " + (row.get("strength") or ""),
            row.get("unit_price_rub_as_reported"), (row.get("line_quantity") or "") + " " + (row.get("line_unit_name") or ""),
            row.get("vat_name"), row.get("match_basis"), ", ".join(x.get("registry_id", "") for x in row.get("price_registry_matches", [])))) + "</tr>")
    out.append("</table></section>")
    out.append("</html>")
    return "\n".join(out)

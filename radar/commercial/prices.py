"""Russian MoH price ceilings: source-bound observations, not future net prices."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from lxml import html

from .sources import SourceError, MAX_BYTES

BASE = "https://pots.minzdrav.gov.ru"
ROOT = Path(__file__).resolve().parents[2]
FROZEN_OLAPARIB = ROOT / "data/evidence/dossier_competitors/olaparib_ru_prices.html"
FROZEN_MANIFEST = ROOT / "data/evidence/dossier_competitors/sources.json"
FIELDS = {
    "Номер реестровой записи:": "registry_id",
    "Лекарственная форма, дозировка, упаковка (полная):": "presentation",
    "МНН:": "inn",
    "Предельная цена руб. без НДС:": "ceiling_raw",
    "Дата регистрации цены:": "registered_raw",
    "Дата вступления в силу:": "effective_raw",
    "Номер РУ:": "registration",
    "Номер решения:": "decision",
    "Владелец РУ/производитель/упаковщик/Выпускающий контроль:": "holder_raw",
}


def clean(text):
    return " ".join(text.split())


def parse_prices(raw, inn, receipt):
    doc = html.fromstring(raw.decode("utf-8"))
    rows, rejected = [], []
    expected = clean(inn).casefold()
    candidates = doc.xpath("//tr[contains(concat(' ',normalize-space(@class),' '),' mz-register-row ')]")
    for tr in candidates:
        fields = {}
        for label in tr.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' table_input_header ')]"):
            value = label.xpath("following-sibling::*[1][contains(concat(' ',normalize-space(@class),' '),' table_input_value ')]")
            if value and clean(label.text_content()) in FIELDS:
                fields[FIELDS[clean(label.text_content())]] = clean(value[0].text_content())
        if fields.get("inn", "").casefold() != expected:
            rejected.append({"reason": "INN mismatch or missing", "registry_id": fields.get("registry_id")})
            continue
        if not all(fields.get(key) for key in ("registry_id", "presentation", "registration",
                                              "ceiling_raw", "effective_raw")):
            rejected.append({"reason": "Incomplete row", "registry_id": fields.get("registry_id")})
            continue
        status = tr.xpath(".//*[contains(concat(' ',normalize-space(@class),' '),' badge_style ')]")
        status_text = clean(status[0].text_content()) if status else None
        status_label = status[0].get("data-original-title") if status else None
        try:
            price = Decimal(fields["ceiling_raw"].replace(" ", "").replace(",", "."))
            if not price.is_finite() or price < 0:
                raise InvalidOperation
        except InvalidOperation:
            rejected.append({"reason": "Invalid price", "registry_id": fields.get("registry_id")})
            continue
        name = tr.xpath("./td[1]/div[1]")
        rows.append({**fields, "brand": clean(name[0].text_content()) if name else None,
                     "status_raw": status_text, "status_label": status_label,
                     "active_marker": status_text == "Д" and status_label == "Действующее",
                     "ceiling_rub_ex_vat": str(price), "price_kind": "registered_ceiling",
                     "registry_url": BASE + "/public_price_limits?" + urlencode({
                         "q[external_registry_number_eq]": fields["registry_id"]}),
                     "source": receipt, "usable_as_net_price": False})
    text = clean(doc.text_content())
    count = re.search(r"Найдено:\s*([\d\s]+)", text)
    hit_count = int("".join(count[1].split())) if count else None
    if not candidates and hit_count != 0:
        raise SourceError("Price table missing or changed; absence not established")
    return {"inn": inn, "reported_count": hit_count, "rows": rows,
            "rejected": rejected, "page_only": True, "source": receipt,
            "warning": "Ceilings exclude VAT. No automatic equivalence of dose, pack or indication; not net price."}


def search_prices(inn, cache, offline=False, timeout=20, page=1, per_page=45):
    inn = clean(inn)
    if not inn or len(inn) > 200:
        raise ValueError("Provide a confirmed Russian INN, not a development code")
    if page < 1 or not 1 <= per_page <= 100:
        raise ValueError("page must be positive and per_page must be 1..100")
    url = BASE + "/public_price_limits?" + urlencode({
        "page": page, "per_page": per_page, "q[mnn_or_inn_ru_name_cont]": inn})
    folder = Path(cache) / hashlib.sha256(url.encode()).hexdigest()
    raw_path, meta_path = folder / "response.html", folder / "meta.json"
    if raw_path.is_file() and meta_path.is_file():
        raw = raw_path.read_bytes()
        receipt = json.loads(meta_path.read_text(encoding="utf-8"))
        if receipt.get("url") != url or receipt.get("sha256") != hashlib.sha256(raw).hexdigest():
            raise SourceError("Price cache checksum or URL mismatch")
    else:
        if offline:
            # The repository contains one checksum-pinned historical query result.
            # It is a snapshot, not a fresh price lookup.
            if page == 1 and clean(inn).casefold() == "олапариб" and FROZEN_OLAPARIB.is_file():
                manifest = json.loads(FROZEN_MANIFEST.read_text(encoding="utf-8"))
                receipt = manifest["sources"]["olaparib_ru_prices.html"]
                raw = FROZEN_OLAPARIB.read_bytes()
                if hashlib.sha256(raw).hexdigest() != receipt["sha256"]:
                    raise SourceError("Frozen olaparib price snapshot checksum mismatch")
                return parse_prices(raw, inn, {**receipt, "retrieved_at": manifest["retrieved_utc"],
                                                "source_kind": "frozen_repository_snapshot"})
            raise SourceError(f"No cached price response for page {page}")
        req = Request(url, headers={"Accept": "text/html", "User-Agent": "PharmaRadar-commercial/0.1"})
        try:
            with urlopen(req, timeout=timeout) as response:
                final = urlparse(response.geturl())
                if final.scheme != "https" or final.hostname != "pots.minzdrav.gov.ru":
                    raise SourceError("Unexpected price registry redirect")
                raw = response.read(MAX_BYTES + 1)
        except OSError as exc:
            raise SourceError(f"Price source unavailable: {exc}") from exc
        if len(raw) > MAX_BYTES:
            raise SourceError("Price response too large")
        receipt = {"url": url, "page": page, "per_page": per_page,
                   "sha256": hashlib.sha256(raw).hexdigest(),
                   "retrieved_at": datetime.now(timezone.utc).isoformat()}
        result = parse_prices(raw, inn, receipt)
        folder.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(raw)
        meta_path.write_text(json.dumps(receipt), encoding="utf-8")
        return result
    return parse_prices(raw, inn, receipt)


def search_prices_all(inn, cache, offline=False, timeout=20, per_page=45, max_pages=20):
    first = search_prices(inn, cache, offline, timeout, page=1, per_page=per_page)
    total = first["reported_count"]
    requested = min(max_pages, max(1, (total + per_page - 1) // per_page)) if total is not None else 1
    pages = [first]
    page_errors = []
    for page in range(2, requested + 1):
        try:
            pages.append(search_prices(inn, cache, offline, timeout, page=page, per_page=per_page))
        except SourceError as exc:
            page_errors.append({"page": page, "error": str(exc)})
            break
    rows, rejected, seen = [], [], set()
    for result in pages:
        rejected.extend(result["rejected"])
        for row in result["rows"]:
            key = row["registry_id"]
            if key in seen:
                continue
            seen.add(key)
            rows.append(row)
    return {
        "inn": inn, "reported_count": total, "pages_checked": len(pages),
        "page_size": per_page, "rows": rows, "rejected": rejected,
        "complete": total is not None and len(rows) >= total,
        "truncated": total is not None and len(rows) < total,
        "sources": [x["source"] for x in pages], "page_errors": page_errors,
        "status": "complete" if total is not None and len(rows) >= total
                  else "partial_or_unknown_total",
        "warning": "Registered ceiling price excluding VAT is not a tender price or manufacturer net price. Presentation and indication equivalence require review.",
    }

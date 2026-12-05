"""Read operator-authorized aggregate statistics, never clinical market counts."""
from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zipfile import ZipFile, BadZipFile

SCHEMA = 'pharmaradar.official_statistics.v1'
HOSTS = {'rosstat': ('rosstat.gov.ru',), 'emiss': ('fedstat.ru',),
         'minzdrav': ('minzdrav.gov.ru', 'mednet.ru', 'niig.su')}
METRICS = {'registered_total': {'persons', 'cases', 'per_1000_population', 'per_100000_population'},
           'first_diagnosis': {'persons', 'cases', 'per_1000_population', 'per_100000_population'},
           'registered_stock': {'persons'}, 'population': {'persons'}}
MAX_FILE = 32 * 1024**2
CELL = re.compile(r'[A-Z]{1,3}[1-9]\d{0,5}')
ICD = re.compile(r'[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?')

DIAREGISTRY_SOURCE = {
    "provider": "diaregistry",
    "url": "https://sd.diaregistry.ru/content/o-proekte.html",
    "codes": ["E11"],
    "aliases": [
        "сахарный диабет 2 типа", "сахарный диабет ii типа",
        "сахарный диабет второго типа", "сд2",
        "type 2 diabetes mellitus", "type 2 diabetes", "diabetes mellitus type 2",
    ],
    "title": "Распространенность СД 2 типа в РФ",
    "organization": "ГНЦ РФ ФГБУ «НМИЦ эндокринологии им. академика И.И. Дедова» Минздрава России",
}


def digest(raw):
    return sha256(raw).hexdigest()


def required(x):
    if not isinstance(x, str) or not x.strip() or len(x) > 1000:
        raise ValueError('required text')
    return x.strip()


def value(raw, unit):
    if raw is None or isinstance(raw, str) and raw.strip() in ('', '-', '—', '…', '...'):
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise ValueError('invalid number')
    s = str(raw).replace('\u00a0', '').replace('\u202f', '').replace(' ', '').replace(',', '.')
    if not re.fullmatch(r'\d+(?:\.\d+)?', s):
        raise ValueError('invalid numeric syntax')
    try:
        n = Decimal(s)
    except InvalidOperation:
        raise ValueError('invalid number') from None
    if not n.is_finite() or n > 10**12 or unit in ('persons', 'cases') and n != n.to_integral_value():
        raise ValueError('invalid count or rate')
    return int(n) if unit in ('persons', 'cases') else float(n)


def read_book(raw):
    from openpyxl import load_workbook
    with ZipFile(BytesIO(raw)) as z:
        parts = z.infolist()
        if (len(parts) > 250 or sum(p.file_size for p in parts) > 128 * 1024**2
                or len({p.filename for p in parts}) != len(parts)
                or any(p.flag_bits & 1 or '..' in Path(p.filename).parts or '\\' in p.filename
                       or p.file_size > max(p.compress_size, 1) * 300 for p in parts)):
            raise ValueError('unsafe workbook')
    return load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)


def cell(ws, address):
    if not isinstance(address, str) or not CELL.fullmatch(address):
        raise ValueError('invalid cell locator')
    from openpyxl.utils.cell import coordinate_to_tuple
    y, x = coordinate_to_tuple(address)
    if y > 200000 or x > 256 or (ws.max_row is not None and y > ws.max_row) or (ws.max_column is not None and x > ws.max_column):
        raise ValueError('cell outside workbook bounds')
    c = ws[address]
    if c.data_type in ('f', 'e'):
        raise ValueError('formula or error cell requires verified static export')
    return c.value


def record(ws, row, source, today):
    metric, unit = row['metric'], row['unit']
    if unit not in METRICS.get(metric, set()):
        raise ValueError('metric/unit mismatch')
    year = row['year']
    if type(year) is not int or not 1900 <= year <= today.year or year > source['observed_on_year']:
        raise ValueError('invalid observation year')
    fields = {k: required(row[k]) for k in ('id', 'disease', 'geography', 'population', 'denominator_definition')}
    scope = row['scope']
    if scope not in ('exact_icd', 'reported_group', 'population_only'):
        raise ValueError('invalid scope')
    codes = row['codes']
    if not isinstance(codes, list) or len(codes) > 50 or any(not isinstance(c, str) or not ICD.fullmatch(c) for c in codes):
        raise ValueError('explicit ICD codes required')
    if len(set(codes)) != len(codes) or (scope == 'exact_icd' and len(codes) != 1) or (scope == 'population_only') != (metric == 'population') or (scope == 'population_only' and codes):
        raise ValueError('invalid code scope')
    aliases = row.get('aliases', [])
    if not isinstance(aliases, list) or len(aliases) > 20:
        raise ValueError('invalid aliases')
    aliases = [required(a) for a in aliases]
    if scope == 'exact_icd' and not aliases:
        raise ValueError('explicit exact disease aliases required')
    if scope == 'reported_group' and not codes:
        raise ValueError('explicit related code mapping required')
    geo = row['geography_level']
    if geo not in ('national', 'regional', 'district') or (geo == 'national' and fields['geography'] != 'Российская Федерация'):
        raise ValueError('geography mismatch')
    anchors = row['anchors']
    labels = dict(disease=fields['disease'], geography=fields['geography'], population=fields['population'], year=str(year), metric=required(row['metric_label']), unit=required(row['unit_label']))
    if not isinstance(anchors, dict) or set(anchors) != set(labels):
        raise ValueError('six source label anchors required')
    addresses = [*anchors.values(), row['cell']]
    if len(set(addresses)) != len(addresses):
        raise ValueError('reused cell locator')
    for k, label in labels.items():
        if str(cell(ws, anchors[k])).strip() != label:
            raise ValueError('source label mismatch: ' + k)
    v = value(cell(ws, row['cell']), unit)
    return dict(**fields, territory='RU', geography_level=geo, scope=scope, codes=codes, aliases=aliases,
                metric=metric, unit=unit, year=year, value=v, status='missing_in_source' if v is None else 'reference_only',
                source=source, locator=dict(sheet=ws.title, cell=row['cell'], anchors=anchors),
                source_labels=labels, eligible_population=None, usable_in_financial_model=False,
                usable_as_eligible_population=False, extrapolation_allowed=False)


def load(root, *, today=None):
    today = today or date.today()
    root = Path(root).resolve()
    manifest = root / 'manifest.json'
    if not manifest.exists():
        return [], dict(status='not_installed', records=0)
    try:
        if not manifest.is_file() or not manifest.resolve().is_relative_to(root) or manifest.stat().st_size > 2_000_000:
            raise ValueError('manifest outside bounds')
        raw_manifest = manifest.read_bytes()
        data = json.loads(raw_manifest)
        if data.get('schema') != SCHEMA or not isinstance(data.get('files'), list) or not 1 <= len(data['files']) <= 20:
            raise ValueError('manifest schema')
        rows = []
        for entry in data['files']:
            provider = entry['provider']
            url = urlsplit(entry['url'])
            if url.scheme != 'https' or not url.hostname or url.username or url.password or url.port not in (None, 443) or not any(url.hostname == h or url.hostname.endswith('.'+h) for h in HOSTS.get(provider, ())):
                raise ValueError('unrecognized source host')
            rights = entry['rights']
            if rights.get('local_processing_allowed') is not True:
                raise ValueError('permission required')
            required(rights['basis'])
            reviewed = date.fromisoformat(rights['reviewed_on'])
            observed = date.fromisoformat(entry['observed_on'])
            if max(reviewed, observed) > today:
                raise ValueError('future source date')
            path = (root / entry['path']).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() != '.xlsx' or path.stat().st_size > MAX_FILE:
                raise ValueError('workbook outside bounds')
            raw = path.read_bytes()
            if digest(raw) != entry['sha256']:
                raise ValueError('workbook checksum mismatch')
            source = dict(provider=provider, url=entry['url'], title=required(entry['title']),
                          observed_on=observed.isoformat(), observed_on_year=observed.year,
                          sha256=entry['sha256'], rights_basis=rights['basis'], rights_reviewed_on=reviewed.isoformat(),
                          provenance='operator_supplied_workbook_not_independently_verified')
            observations = entry['observations']
            if not isinstance(observations, list) or not 1 <= len(observations) <= 500 or len(rows)+len(observations)>2000:
                raise ValueError('observation bounds')
            wb = read_book(raw)
            try:
                for r in observations:
                    rows.append(record(wb[r['sheet']], r, source, today))
            finally:
                wb.close()
        if len({r['id'] for r in rows}) != len(rows):
            raise ValueError('duplicate observation ID')
        return rows, dict(status='loaded_reference_only', records=len(rows), manifest_sha256=digest(raw_manifest))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, BadZipFile) as exc:
        return [], dict(status='needs_manual_review', records=0, reason=type(exc).__name__)


def matching(rows, indication, normalize):
    term = normalize(indication)
    return [dict(r, match_scope='related_group_not_exact' if r['scope']=='reported_group' else 'exact_asserted_scope')
            for r in rows if r['scope'] != 'population_only' and term in {normalize(x) for x in [*r['codes'], *r['aliases']]}]



def _registry_key(value):
    import unicodedata
    text = unicodedata.normalize("NFKC", str(value or "")).casefold().replace("ё", "е")
    return " ".join(re.sub(r"[^a-z0-9а-я]+", " ", text).split())


def _registry_count(value):
    text = re.sub(r"[\s\u00a0\u202f]", "", str(value or ""))
    if not re.fullmatch(r"\d+", text):
        raise ValueError("invalid registry count")
    return int(text)


def _registry_rate(value):
    text = str(value or "").replace("\u00a0", "").replace("\u202f", "").replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        raise ValueError("invalid registry rate")
    return float(text)


def parse_diaregistry(raw, *, retrieved_at=None, sha256=None, network_status="unknown"):
    """Parse only the labelled national T2D row; never infer subtype or eligible patients."""
    from lxml import html

    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            pass
    root = html.fromstring(raw)
    heading = None
    heading_text = ""
    for node in root.iter():
        text = " ".join(" ".join(node.itertext()).split())
        if len(text) <= 220 and "распространенность сд 2 типа" in _registry_key(text):
            if re.search(r"\d{2}\.\d{2}\.\d{4}", text):
                heading, heading_text = node, text
                break
    if heading is None:
        raise ValueError("registry_t2d_heading_missing")
    date_match = re.search(r"(\d{2})\.(\d{2})\.(\d{4})", heading_text)
    if not date_match:
        raise ValueError("registry_observation_date_missing")
    day, month, year = (int(x) for x in date_match.groups())
    observed = date(year, month, day)
    tables = heading.xpath(".//table")
    if not tables:
        tables = heading.xpath("following::table[1]")
    national = None
    if tables:
        for row in tables[0].xpath(".//tr"):
            cells = row.xpath("./th|./td")
            if len(cells) < 3:
                continue
            labels = [" ".join(" ".join(cell.itertext()).split()) for cell in cells[:3]]
            region = _registry_key(labels[0])
            region_count = re.search(r"(\d+)\s*регион", labels[0], re.I)
            if not region.startswith("рф") or not region_count:
                continue
            national = (int(region_count.group(1)), _registry_count(labels[1]), _registry_rate(labels[2]), labels[0])
            break
    if national is None:
        text_nodes = [" ".join(str(x).split()) for x in root.xpath("//text()") if str(x).strip()]
        heading_index = next((i for i, x in enumerate(text_nodes)
                              if "распространенность сд 2 типа" in _registry_key(x)), 0)
        section_nodes = text_nodes[heading_index:]
        for index, token in enumerate(section_nodes):
            region_count = re.search(r"рф\s+(\d+)\s+регион\w*", token, re.I)
            if not region_count:
                continue
            tail = token[region_count.end():]
            if not tail.strip():
                tail = " ".join(section_nodes[index + 1:index + 6])
            numbers = re.findall(r"\d+(?:[\s\u00a0\u202f]\d{3})*(?:[.,]\d+)?", tail)
            if len(numbers) >= 2:
                regions = int(region_count.group(1))
                national = (regions, _registry_count(numbers[0]), _registry_rate(numbers[1]),
                            "РФ " + str(regions) + " регионов")
                break
    if national is None:
        raise ValueError("registry_national_row_missing")
    regions, count, rate, region_label = national
    if regions < 1 or count < 0 or rate < 0:
        raise ValueError("invalid_registry_observation")
    source_date = observed.isoformat()
    title = DIAREGISTRY_SOURCE["title"] + " на " + observed.strftime("%d.%m.%Y")
    population = ("Пациенты с СД2, зарегистрированные в базе клинико-эпидемиологического мониторинга; "
                  + str(regions) + " регионов РФ")
    definition = ("Число пациентов с СД2, внесённых в базу клинико-эпидемиологического мониторинга "
                  "на дату среза; покрытие " + str(regions) +
                  " регионов. Не включает невыявленных пациентов и не является лекарственно-пригодной когортой.")
    source = dict(provider=DIAREGISTRY_SOURCE["provider"], url=DIAREGISTRY_SOURCE["url"],
                  title=title, organization=DIAREGISTRY_SOURCE["organization"],
                  source_date=source_date, retrieved_at=retrieved_at, sha256=sha256,
                  network_status=network_status, provenance="public_registry_page_transcription")
    common = dict(
        disease="Сахарный диабет II типа", territory="RU",
        geography="Российская Федерация", geography_level="national",
        population=population, denominator_definition=definition, method=definition,
        code_mapping_basis=("E11 is the ICD-10 mapping for the source-labelled T2D group; "
                            "the registry table labels the disease, not the code."),
        scope="reported_group", codes=list(DIAREGISTRY_SOURCE["codes"]),
        aliases=list(DIAREGISTRY_SOURCE["aliases"]), metric="registered_total",
        year=observed.year, source_date=source_date, status="benchmark",
        source=source, limitations=("Зарегистрированная популяция регистра, охват указанного числа регионов; "
                                    "не оценка невыявленного диабета, не клиническая подгруппа и не eligible-когорта."),
        eligible_population=None, usable_in_financial_model=False,
        usable_as_eligible_population=False, extrapolation_allowed=False,
    )
    return [
        dict(**common, id="DIAREGISTRY:E11:" + str(observed.year) + ":persons",
             value=count, unit="persons",
             locator=dict(section=title, row=region_label, column="кол-во чел.")),
        dict(**common, id="DIAREGISTRY:E11:" + str(observed.year) + ":per_100000_population",
             value=rate, unit="per_100000_population",
             locator=dict(section=title, row=region_label, column="на 100 тыс нас.")),
    ]


def discover(indication, *, fetch, aliases=(), codes=(), network_enabled=True):
    """Match an indication/ICD code to the permitted source index and fetch its dated aggregate."""
    aliases = aliases or ()
    codes = codes or ()
    terms = {_registry_key(x) for x in [indication, *aliases, *codes] if x}
    supported = {_registry_key(x) for x in [*DIAREGISTRY_SOURCE["codes"], *DIAREGISTRY_SOURCE["aliases"]]}
    if not terms.intersection(supported):
        return dict(status="no_matching_source", records=[], search=dict(
            provider=DIAREGISTRY_SOURCE["provider"], status="no_matching_source",
            value=0, unit="observations", network_status="not_queried",
            matched_indication=indication, usable_in_financial_model=False))
    try:
        fetched = fetch(DIAREGISTRY_SOURCE["url"])
        if not isinstance(fetched, tuple) or len(fetched) not in (2, 3):
            raise ValueError("invalid registry fetch receipt")
        raw, receipt = fetched[:2]
        network_status = fetched[2] if len(fetched) == 3 else (
            "live_enabled" if network_enabled else "offline_cache_only")
        if not isinstance(receipt, dict):
            raise ValueError("invalid registry receipt")
        rows = parse_diaregistry(raw, retrieved_at=receipt.get("retrieved_at"),
                                 sha256=receipt.get("sha256"), network_status=network_status)
        source = rows[0]["source"]
        summary = dict(provider=DIAREGISTRY_SOURCE["provider"], status="found",
                       value=len(rows), unit="observations", network_status=network_status,
                       checked_at=receipt.get("retrieved_at"), source=source,
                       matched_indication=indication, matched_codes=list(DIAREGISTRY_SOURCE["codes"]),
                       usable_in_financial_model=False)
        return dict(status="found", records=rows, search=summary)
    except Exception as exc:
        status = "source_unavailable" if isinstance(exc, OSError) else "needs_manual_review"
        return dict(status=status, records=[], search=dict(
            provider=DIAREGISTRY_SOURCE["provider"], status=status, value=0,
            unit="observations", network_status="error", matched_indication=indication,
            reason=type(exc).__name__, detail=str(exc)[:240], usable_in_financial_model=False))

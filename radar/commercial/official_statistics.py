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

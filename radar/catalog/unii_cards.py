"""Preserve the fields that name trial interventions, their source addresses and observation dates."""

import csv
import functools
import gzip
import hashlib
import json
import re
import xml.etree.ElementTree as ET

from radar.catalog.unii_aact import ct_page, ct_pages, digest, load


SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE source_file(id INTEGER PRIMARY KEY, source TEXT NOT NULL, relative_path TEXT NOT NULL UNIQUE,
    as_of TEXT, sha256 TEXT NOT NULL, expected_cards INTEGER NOT NULL);
CREATE TABLE study(id INTEGER PRIMARY KEY, registry TEXT NOT NULL, trial_id TEXT NOT NULL, UNIQUE(registry,trial_id));
CREATE INDEX study_by_trial_id ON study(trial_id);
CREATE TABLE version(id INTEGER PRIMARY KEY, study_id INTEGER NOT NULL REFERENCES study, source TEXT NOT NULL,
    signature TEXT);
CREATE TABLE observation(file_id INTEGER NOT NULL REFERENCES source_file, version_id INTEGER NOT NULL REFERENCES version,
    locator TEXT NOT NULL, registry_date TEXT, native_intervention_ids TEXT, PRIMARY KEY(file_id,locator)) WITHOUT ROWID;
CREATE TABLE raw_value(id INTEGER PRIMARY KEY, raw TEXT NOT NULL, sha256 BLOB NOT NULL UNIQUE, match_status TEXT);
CREATE TABLE intervention(id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES version,
    ordinal INTEGER NOT NULL, kind TEXT NOT NULL, name_id INTEGER REFERENCES raw_value, status TEXT, unii TEXT REFERENCES molecule);
CREATE TABLE molecule(unii TEXT PRIMARY KEY, preferred_name TEXT NOT NULL, substance_type TEXT, ingredient_type TEXT,
    record_origin TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE field(id INTEGER PRIMARY KEY, source TEXT NOT NULL, path_format TEXT NOT NULL, role TEXT NOT NULL,
    UNIQUE(source,path_format,role));
CREATE TABLE occurrence(id INTEGER PRIMARY KEY, version_id INTEGER NOT NULL REFERENCES version,
    intervention_id INTEGER REFERENCES intervention, field_id INTEGER NOT NULL REFERENCES field, value_id INTEGER NOT NULL REFERENCES raw_value,
    i INTEGER, j INTEGER, k INTEGER, start_offset INTEGER, end_offset INTEGER);
"""


class Writer:
    def __init__(self, db):
        self.db = db
        self.fields = {(src, path, role): i for i, src, path, role in db.execute('SELECT id,source,path_format,role FROM field')}
        self.studies = {(reg, nct): i for i, reg, nct in db.execute('SELECT id,registry,trial_id FROM study')}
        self.value = functools.lru_cache(80_000, typed=False)(self._value)
        self.pending = []

    def _value(self, raw):
        signature = hashlib.sha256(raw.encode()).digest()
        row = self.db.execute('SELECT id FROM raw_value WHERE sha256=?', (signature,)).fetchone()
        if row:
            return row[0]
        return self.db.execute('INSERT INTO raw_value(raw,sha256) VALUES(?,?)', (raw, signature)).lastrowid

    def file(self, src, path, date, sha, count):
        return self.db.execute('INSERT INTO source_file(source,relative_path,as_of,sha256,expected_cards) VALUES(?,?,?,?,?)',
                               (src, str(path).replace('\\', '/'), date, sha, count)).lastrowid

    def version(self, registry, native, src, signature=None):
        if not native:
            raise ValueError(f'Missing trial ID in {src}')
        key = registry, native
        if key not in self.studies:
            self.studies[key] = self.db.execute('INSERT INTO study(registry,trial_id) VALUES(?,?)', key).lastrowid
        return self.db.execute('INSERT INTO version(study_id,source,signature) VALUES(?,?,?)',
                               (self.studies[key], src, signature)).lastrowid

    def observation(self, fid, ver, locator, day=None, ids=None):
        self.db.execute('INSERT INTO observation VALUES(?,?,?,?,?)', (fid, ver, locator, day, ids))

    def item(self, ver, ordinal, kind, name):
        return self.db.execute('INSERT INTO intervention(version_id,ordinal,kind,name_id) VALUES(?,?,?,?)',
                               (ver, ordinal, kind, self.value(name) if name and name.strip() else None)).lastrowid

    def add(self, src, ver, iid, path, role, value, i=None, j=None, k=None, span=(None, None)):
        if value is None or not value.strip():
            return
        field = src, path, role
        if field not in self.fields:
            self.fields[field] = self.db.execute('INSERT INTO field(source,path_format,role) VALUES(?,?,?)', field).lastrowid
        self.pending.append((ver, iid, self.fields[field], self.value(value), i, j, k, *span))
        if len(self.pending) >= 8192:
            self.flush()

    def flush(self):
        self.db.executemany('INSERT INTO occurrence(version_id,intervention_id,field_id,value_id,i,j,k,start_offset,end_offset) '
                            'VALUES(?,?,?,?,?,?,?,?,?)', self.pending)
        self.pending.clear()


def ct_study(w, ver, s):
    p = s['protocolSection']
    def add(path, role, val, *pos, iid=None):
        w.add('CTgov', ver, iid, path, role, val, *pos)
    ident = p['identificationModule']
    for field in ('briefTitle', 'officialTitle', 'acronym'):
        add('protocolSection.identificationModule.' + field, 'study_title', ident.get(field))
    for field in ('briefSummary', 'detailedDescription'):
        add('protocolSection.descriptionModule.' + field, 'narrative', p.get('descriptionModule', {}).get(field))
    for i, kw in enumerate(p.get('conditionsModule', {}).get('keywords', [])):
        add('protocolSection.conditionsModule.keywords[%d]', 'keyword', kw, i)
    module = p.get('armsInterventionsModule', {})
    arms = 'protocolSection.armsInterventionsModule.'
    for i, item in enumerate(module.get('interventions', [])):
        iid = w.item(ver, i, item.get('type', ''), item.get('name'))
        root = arms + 'interventions[%d].'
        add(root + 'name', 'name', item.get('name'), i, iid=iid)
        add(root + 'description', 'intervention_description', item.get('description'), i, iid=iid)
        for field, role in [('otherNames', 'alias'), ('armGroupLabels', 'arm_label')]:
            for j, value in enumerate(item.get(field, [])):
                add(root + field + '[%d]', role, value, i, j, iid=iid)
    for i, arm in enumerate(module.get('armGroups', [])):
        root = arms + 'armGroups[%d].'
        for field, role in [('label', 'arm_label'), ('description', 'arm_description'), ('type', 'arm_type')]:
            add(root + field, role, arm.get(field), i)
        for j, name in enumerate(arm.get('interventionNames', [])):
            add(root + 'interventionNames[%d]', 'arm_intervention_name', name, i, j)
    browse = s.get('derivedSection', {}).get('interventionBrowseModule', {})
    for group, field, role in [('meshes', 'term', 'mesh'), ('ancestors', 'term', 'mesh_ancestor'),
                               ('browseLeaves', 'name', 'mesh'), ('browseLeaves', 'asFound', 'mesh'),
                               ('browseBranches', 'name', 'mesh_ancestor')]:
        for i, row in enumerate(browse.get(group, [])):
            add(f'derivedSection.interventionBrowseModule.{group}[%d].{field}', role, row.get(field), i)
    result = s.get('resultsSection', {})
    for mod, group in [('participantFlowModule', 'groups'), ('baselineCharacteristicsModule', 'groups'),
                       ('adverseEventsModule', 'eventGroups')]:
        for i, row in enumerate(result.get(mod, {}).get(group, [])):
            for field in ('title', 'description'):
                add(f'resultsSection.{mod}.{group}[%d].{field}', 'result_group', row.get(field), i)
    for i, outcome in enumerate(result.get('outcomeMeasuresModule', {}).get('outcomeMeasures', [])):
        for j, row in enumerate(outcome.get('groups', [])):
            for field in ('title', 'description'):
                add(f'resultsSection.outcomeMeasuresModule.outcomeMeasures[%d].groups[%d].{field}',
                    'result_group', row.get(field), i, j)


def import_ct(w, history):
    folder = history / 'clinicaltrials'
    meta = load(folder / 'manifest.json')
    seen = set()
    for path, info in ct_pages(folder):
        fid = w.file('CTgov', path.relative_to(history), meta['source_version']['dataTimestamp'], info['sha256_gzip'], info['records'])
        for i, s in enumerate(ct_page(path, info)):
            p = s['protocolSection']
            nct = p['identificationModule']['nctId']
            day = p['statusModule']['lastUpdatePostDateStruct']['date']
            if nct in seen or not meta['range'][0] <= day <= meta['range'][1]:
                raise ValueError(f'Duplicate or out-of-range CTgov card: {nct}')
            seen.add(nct)
            ver = w.version('ClinicalTrials.gov', nct, 'CTgov')
            w.observation(fid, ver, f'studies[{i}]', day)
            ct_study(w, ver, s)
        w.flush()
        if path.name == 'page-0001.json.gz':
            print('ClinicalTrials.gov', path.parent.name, flush=True)
    if len(seen) != meta['unique_records']:
        raise ValueError('Incomplete ClinicalTrials.gov cohort')
    return meta


BREAK = re.compile(r'<br\s*/?\s*>|[;；\n]+', re.I)
ARM_PREFIX = re.compile(r'^([^:：\n]{1,100})[:：]\s*')
CONTROL = re.compile(r'\b(?:placebos?|sham)\b|プラセボ|安慰[剂劑]', re.I)


def who_parts(raw):
    """Decoded XML text offsets; separate explicit arms and line-delimited entries only."""
    start = 0
    ends = [(m.start(), m.end()) for m in BREAK.finditer(raw)]
    for end, following in [*ends, (len(raw), len(raw))]:
        text = raw[start:end]
        lead = len(text) - len(text.lstrip())
        text = text.strip()
        prefix = ARM_PREFIX.match(text)
        label = ''
        label_span = (None, None)
        # Keep chemical/system identifiers, ratios and non-arm prefixes intact.
        if prefix and re.search(r'group|arm|cohort|intervention|control|comparison|placebo|treatment|组|群', prefix[1], re.I):
            label = prefix[1]
            label_span = (start + lead, start + lead + len(label))
            lead += prefix.end()
            text = text[prefix.end():].rstrip()
        if text:
            at = start + lead
            yield text, (at, at + len(text)), label, label_span
        start = following


def import_who(w, history):
    folder = history / 'who'
    manifest, progress = load(folder / 'manifest.json'), load(folder / 'progress.json')
    total = 0
    for row in manifest:
        path = folder / row['file']
        if digest(path) != row['saved_sha256']:
            raise ValueError(f'WHO checksum mismatch: {path}')
        with gzip.open(path) as f:
            root = ET.parse(f).getroot()
        if len(root) != row['selected']:
            raise ValueError(f'WHO count mismatch: {path}')
        fid = w.file('WHO', path.relative_to(history), None, row['saved_sha256'], len(root))
        for idx, node in enumerate(root):
            native = (node.findtext('TrialID') or '').strip()
            register = (node.findtext('Source_Register') or '').strip()
            registry, tid = ('WHO/' + register, native)
            if re.fullmatch(r'(?:JPRN-)?UMIN\d+', native, re.I):
                registry, tid = 'UMIN', native.upper().removeprefix('JPRN-')
            elif re.fullmatch(r'ChiCTR[A-Z0-9-]+', native, re.I):
                registry = 'ChiCTR'
            elif re.fullmatch(r'(?:JPRN-)?jRCT[A-Z0-9-]+', native, re.I):
                registry, tid = 'jRCT', re.sub(r'^JPRN-', '', native, flags=re.I)
            ver = w.version(registry, tid, 'WHO')
            w.observation(fid, ver, f'Trial[{idx}] {native}', (node.findtext('Date_registration') or '').strip())
            for field in ('Public_title', 'Scientific_title', 'Public_acronym', 'Scientific_acronym'):
                w.add('WHO', ver, None, 'Trial/' + field, 'study_title', (node.findtext(field) or '').strip())
            raw = (node.findtext('Intervention') or '').strip()
            if raw:
                w.add('WHO', ver, None, 'Trial/Intervention', 'intervention_text', raw)
                for i, (name, span, label, label_span) in enumerate(who_parts(raw)):
                    if raw[slice(*span)] != name:
                        raise ValueError(f'WHO quotation offset mismatch: {native}')
                    kind = 'PLACEBO_ARM' if CONTROL.search(label) else 'REPORTED'
                    iid = w.item(ver, i, kind, name)
                    w.add('WHO', ver, iid, 'Trial/Intervention', 'name', name, span=span)
                    if label:
                        w.add('WHO', ver, iid, 'Trial/Intervention', 'arm_label', label, span=label_span)
        w.flush()
        total += len(root)
    if total != progress['saved_records']:
        raise ValueError('Incomplete local WHO export')
    w.db.execute('INSERT INTO metadata VALUES(?,?)', ('who_archive_gaps', json.dumps([r[0] for r in progress['failed']])))
    print('WHO ICTRP', f'{total:,}', flush=True)


def import_umin(w, history, period):
    folder = history / 'umin'
    meta = load(folder / 'manifest.json')
    path = folder / meta['local_filename']
    if digest(path) != meta['sha256']:
        raise ValueError('UMIN checksum mismatch')
    expected = meta['registered_between_2020_11_26_and_2026_11_26']
    fid = w.file('UMIN', path.relative_to(history), meta['received_date'], meta['sha256'], expected)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        next(reader)
        header = next(reader)
        if not (header[134].endswith('/Registered date') and header[1].endswith('/Unique ID issued by UMIN')
                and all(header[42+i*2].endswith('Interventions/Control_'+str(i+1)) for i in range(10))):
            raise ValueError('Unexpected UMIN schema')
        count = total = 0
        for row_no, row in enumerate(reader, 3):
            total += 1
            if len(row) != len(header):
                raise ValueError(f'UMIN row {row_no}: invalid column count')
            date = row[134][:10].replace('/', '-')
            if not period[0] <= date <= period[1]:
                continue
            count += 1
            ver = w.version('UMIN', row[1], 'UMIN')
            w.observation(fid, ver, f'CSV record {row_no} {row[1]}', date)
            for i in range(2, 10):
                lang = 'ja' if i % 2 == 0 else 'en'
                w.add('UMIN', ver, None, f'column {i+1} {header[i]} ({lang})', 'study_title', row[i])
            w.add('UMIN', ver, None, 'column 42 ' + header[41], 'intervention_type', row[41])
            for i in range(10):
                jp, en = 42 + i*2, 43 + i*2
                if not row[jp].strip() and not row[en].strip():
                    continue
                primary = en if row[en].strip() else jp
                iid = w.item(ver, i, 'REPORTED', row[primary])
                for col, lang in [(jp, 'ja'), (en, 'en')]:
                    w.add('UMIN', ver, iid, f'column {col+1} {header[col]} ({lang})',
                          'name' if col == primary else 'translation', row[col])
        if total != meta['public_records'] or count != expected:
            raise ValueError(f'UMIN count mismatch: {count}/{total}')
    w.flush()
    print('UMIN', f'{count:,}', flush=True)


def primary_cards(db, history):
    csv.field_size_limit(32_000_000)
    db.executescript(SCHEMA)
    w = Writer(db)
    meta = import_ct(w, history)
    db.execute('INSERT INTO metadata VALUES(?,?)', ('archive_range', json.dumps(meta['range'])))
    import_who(w, history)
    import_umin(w, history, meta['range'])
    w.value.cache_clear()
    db.commit()


def historical_cards(db, directory, inventory=None):
    if inventory is None:
        inventory = load(directory / 'inventory.json')
    w = Writer(db)
    known = {}
    role = {'studies.brief_title':'study_title', 'studies.official_title':'study_title','studies.acronym':'study_title',
            'design_groups.title':'arm_label', 'design_groups.group_type':'arm_type', 'design_groups.description':'arm_description',
            'keywords.name':'keyword','browse_interventions.mesh_term':'mesh','result_groups.title':'result_group',
            'result_groups.description':'result_group'}
    for meta in inventory:
        fid = w.file('AACT', 'aact/' + meta['path'], meta['date'], meta['sha256'], meta['count'])
        count = 0
        with gzip.open(directory / meta['file']) as src:
            for line in src:
                nct, ids, signature, *payload = json.loads(line)
                label = nct, signature
                if payload:
                    ver = w.version('ClinicalTrials.gov', nct, 'AACT', signature)
                    known[label] = ver
                    entries, contexts = payload[0]
                    for i, (kind, name, aliases, desc, arms) in enumerate(entries):
                        iid = w.item(ver, i, kind, name)
                        w.add('AACT', ver, iid, 'interventions.name', 'name', name, i)
                        w.add('AACT', ver, iid, 'interventions.description', 'intervention_description', desc, i)
                        for j, alias in enumerate(aliases):
                            w.add('AACT', ver, iid, 'intervention_other_names.name', 'alias', alias, i, j)
                        for j, arm in enumerate(arms):
                            w.add('AACT', ver, iid, 'design_group_interventions -> design_groups.title', 'arm_label', arm, i, j)
                    for i, (field, value) in enumerate(contexts):
                        w.add('AACT', ver, None, field, role[field], value, i)
                else:
                    ver = known[label]
                w.observation(fid, ver, nct, None, json.dumps(ids, separators=(',', ':')))
                count += 1
        if count != meta['count']:
            raise ValueError(f'AACT observation count mismatch: {meta["date"]}')
        w.flush()
        print('Imported AACT', meta['date'], f'{count:,}', flush=True)
    w.value.cache_clear()
    db.commit()

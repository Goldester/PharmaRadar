"""Read the dated AACT flat files, retaining source-specific IDs and distinct card versions."""

import csv
import gzip
import hashlib
import io
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path


def load(path):
    return json.loads(Path(path).read_bytes())


def packed(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def ct_pages(folder):
    for manifest in sorted(folder.glob('[0-9][0-9][0-9][0-9]/manifest.json')):
        info = load(manifest)
        if sum(row['records'] for row in info['pages']) != info['records']:
            raise ValueError(f'Incomplete page manifest: {manifest}')
        for row in info['pages']:
            yield manifest.parent / row['file'], row


def ct_page(path, receipt):
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != receipt['sha256_gzip']:
        raise ValueError(f'Changed ClinicalTrials.gov page: {path}')
    page = json.loads(gzip.decompress(blob))['studies']
    if len(page) != receipt['records']:
        raise ValueError(f'Wrong study count: {path}')
    return page


def rows(archive, name, columns, eligible=None):
    with archive.open(name + '.txt') as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as text:
        reader = csv.reader(text, delimiter='|')
        header = next(reader)
        idx = [header.index(c) for c in columns.split()]
        id_col = header.index('nct_id')
        for r in reader:
            if eligible is None or r[id_col] in eligible:
                yield tuple(r[i] for i in idx)


def version_rows(path, cohort, period, day):
    """Include the current API cohort's earlier versions and historical entries meeting its query."""
    with zipfile.ZipFile(path) as archive:
        contexts, historical = {}, set()
        for nct, kind, phase, updated, brief, official, acronym in rows(
                archive, 'studies', 'nct_id study_type phase last_update_posted_date brief_title official_title acronym'):
            if nct not in cohort:
                if not (period[0] <= updated <= min(day, period[1]) and kind.lower() == 'interventional'
                        and re.search(r'phase\s*[123]', phase, re.I)):
                    continue
                historical.add(nct)
            contexts[nct] = [('studies.' + field, value) for field, value in
                             [('brief_title', brief), ('official_title', official), ('acronym', acronym)] if value]
        by_nct = defaultdict(list)
        by_id = {}
        has_drug = set()
        for nct, native, kind, name, desc in rows(archive, 'interventions',
                                                  'nct_id id intervention_type name description', contexts):
            item = [kind, name, [], desc, []]
            by_nct[nct].append((item, native))
            by_id[native] = (nct, item)
            if kind.upper() in {'DRUG', 'BIOLOGICAL', 'GENETIC'}:
                has_drug.add(nct)
        for nct in historical - has_drug:
            del contexts[nct]
        for nct, parent, alt in rows(archive, 'intervention_other_names', 'nct_id intervention_id name', contexts):
            if by_id[parent][0] != nct:
                raise ValueError(f'{day}: invalid parent of alternative name in {nct}')
            if alt:
                by_id[parent][1][2].append(alt)
        groups = {}
        for nct, native, label, kind, desc in rows(archive, 'design_groups', 'nct_id id title group_type description', contexts):
            groups[native] = (nct, label)
            for key, value in [('title', label), ('description', desc), ('group_type', kind)]:
                if value:
                    contexts[nct].append(('design_groups.' + key, value))
        for nct, gid, iid in rows(archive, 'design_group_interventions', 'nct_id design_group_id intervention_id', contexts):
            if by_id[iid][0] != nct or groups[gid][0] != nct:
                raise ValueError(f'{day}: invalid arm/intervention link in {nct}')
            if groups[gid][1]:
                by_id[iid][1][4].append(groups[gid][1])
        for table, cols in [('keywords', ['name']), ('browse_interventions', ['mesh_term']),
                            ('result_groups', ['title', 'description'])]:
            for nct, *values in rows(archive, table, 'nct_id ' + ' '.join(cols), contexts):
                for key, value in zip(cols, values):
                    if value:
                        contexts[nct].append((table + '.' + key, value))
        for nct in sorted(contexts):
            for item, _ in by_nct[nct]:
                item[2].sort()
                item[4].sort()
            pairs = sorted(by_nct[nct])
            yield nct, [x[1] for x in pairs], [[x[0] for x in pairs], sorted(contexts[nct])]


def stage(history, directory):
    csv.field_size_limit(32_000_000)
    directory.mkdir(parents=True, exist_ok=True)
    ct = history / 'clinicaltrials'
    meta = load(ct / 'manifest.json')
    cohort = set()
    for path, receipt in ct_pages(ct):
        cohort.update(s['protocolSection']['identificationModule']['nctId'] for s in ct_page(path, receipt))
    if len(cohort) != meta['unique_records']:
        raise ValueError('Incomplete clinical cohort for AACT extraction')
    paths = sorted((history / 'aact').glob('????????_flat.zip'))
    if not paths:
        raise ValueError('AACT snapshots are missing')
    known_versions = set()
    inventory = []
    for path in paths:
        receipt = load(path.with_suffix('.zip.json'))
        day = receipt['date']
        if path.stat().st_size != receipt['size_bytes'] or day.replace('-', '') != path.name[:8]:
            raise ValueError(f'AACT receipt mismatch: {path}')
        # The digest covers all archive members, including those outside the name extract.
        if digest(path) != receipt['sha256']:
            raise ValueError(f'Changed AACT archive: {path}')
        target = directory / (day + '.jsonl.gz')
        count = new = 0
        with gzip.open(target, 'wb', compresslevel=1) as out:
            for nct, ids, card in version_rows(path, cohort, meta['range'], day):
                signature = hashlib.sha256(packed(card)).hexdigest()
                key = (nct, signature)
                entry = [nct, ids, signature]
                if key not in known_versions:
                    entry.append(card)
                    known_versions.add(key)
                    new += 1
                out.write(packed(entry) + b'\n')
                count += 1
        inventory.append(dict(path=path.name, sha256=receipt['sha256'], date=day, file=target.name, count=count, new=new))
        print(f'AACT {day}: {count:,} observations, {new:,} new versions', flush=True)
    (directory / 'inventory.json').write_bytes(packed(inventory))
    return inventory


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('history', type=Path)
    cli.add_argument('staging', type=Path)
    args = cli.parse_args()
    stage(args.history, args.staging)

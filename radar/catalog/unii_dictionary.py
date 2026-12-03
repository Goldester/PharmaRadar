"""Build the local FDA UNII reference from the Names, Records and Legacy tables."""

import contextlib
import csv
import datetime as dt
import io
import os
import re
import sqlite3
import tempfile
import unicodedata
import zipfile
from pathlib import Path

from radar.catalog.unii_aact import digest


DASHES = str.maketrans({'‐': '-', '‑': '-', '–': '-'})
CODE = re.compile(r'([a-z]{2,8})[ -]?(\d{3,10})(-[a-z0-9]{1,8})?')
RECORD_COLUMNS = ('UNII DISPLAY_NAME RN EC NCIT RXCUI PUBCHEM SMSID EPA_CompTox CATALOGUE_OF_LIFE '
                  'ITIS NCBI PLANTS POWO GRIN MPNS INN_ID USAN_ID DAILYMED MF INCHIKEY SMILES '
                  'INGREDIENT_TYPE UTF8_DISPLAY_NAME SUBSTANCE_TYPE').split()


def key(value):
    if not value.isascii():
        value = unicodedata.normalize('NFC', value).translate(DASHES)
    return ' '.join(value.lower().split())


def code_key(value):
    match = CODE.fullmatch(value)
    return ''.join(x for x in match.groups() if x) if match else None


def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


@contextlib.contextmanager
def new_database(target):
    target = Path(target).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=target.stem + '-', suffix='.building', dir=target.parent)
    os.close(fd)
    db = sqlite3.connect(tmp, uri=True)
    try:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA journal_mode=OFF')
        db.execute('PRAGMA synchronous=OFF')
        db.execute('PRAGMA temp_store=FILE')
        db.execute('PRAGMA cache_size=-200000')
        yield db
        db.commit()
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',) or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError(f'SQLite verification failed: {target}')
        db.close()
        os.replace(tmp, target)
    finally:
        db.close()
        Path(tmp).unlink(missing_ok=True)


def member(z, prefix):
    candidates = [n for n in z.namelist() if Path(n).name.startswith(prefix) and n.lower().endswith('.txt')]
    if len(candidates) != 1:
        raise ValueError(f'Expected one {prefix} table in {z.filename}')
    return candidates[0]


def tsv(z, name, header):
    with z.open(name) as raw, io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as text:
        rows = csv.reader(text, delimiter='\t', quoting=csv.QUOTE_NONE)
        if next(rows) != header:
            raise ValueError(f'Unexpected columns in {name}')
        for number, row in enumerate(rows, 2):
            if len(row) != len(header):
                raise ValueError(f'{name}:{number}: invalid number of fields')
            yield row


def index_legacy(db):
    db.executemany("INSERT OR REPLACE INTO name_index VALUES('exact',?,?,?,'legacy_UNII')",
                   ((key(old), current, old) for old, current in db.execute('SELECT legacy_unii,unii FROM legacy')))


def build(names_file, records_file, legacy_file, target):
    names_file, records_file = Path(names_file), Path(records_file)
    dates = [re.search(r'(\d{8})(?:\s*\(\d+\))?\.zip$', p.name, re.I) for p in (names_file, records_file)]
    if not all(dates) or dates[0][1] != dates[1][1]:
        raise ValueError('UNII Names and Records must belong to the same dated release')
    release = dt.datetime.strptime(dates[0][1], '%Y%m%d').date().isoformat()
    with new_database(target) as db, zipfile.ZipFile(names_file) as names, zipfile.ZipFile(records_file) as records:
        cols = [c.lower() for c in RECORD_COLUMNS]
        db.execute('CREATE TABLE substance(unii TEXT PRIMARY KEY, ' +
                   ', '.join(c + ' TEXT' for c in cols[1:]) +
                   ', record_origin TEXT NOT NULL) WITHOUT ROWID')
        db.executescript("""
          CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
          CREATE TABLE source_file(file TEXT PRIMARY KEY, member TEXT, sha256 TEXT NOT NULL);
          CREATE TABLE dictionary_name(id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_type TEXT NOT NULL,
            unii TEXT NOT NULL REFERENCES substance, display_name_in_names TEXT NOT NULL);
          CREATE TABLE legacy(legacy_unii TEXT PRIMARY KEY, unii TEXT NOT NULL REFERENCES substance, pt TEXT NOT NULL);
          CREATE TABLE name_index(method TEXT NOT NULL, key TEXT NOT NULL, unii TEXT NOT NULL REFERENCES substance,
            dictionary_spelling TEXT NOT NULL, name_type TEXT NOT NULL, PRIMARY KEY(method,key,unii)) WITHOUT ROWID;
        """)
        nm, rec, leg = member(names, 'UNII_Names_'), member(records, 'UNII_Records_'), member(records, 'Legacy UNII')
        db.executemany('INSERT INTO source_file VALUES(?,?,?)',
                       [(names_file.name, nm, digest(names_file)), (records_file.name, rec + ' | ' + leg, digest(records_file))])
        if legacy_file:
            legacy_file = Path(legacy_file)
            if legacy_file.read_bytes() != records.read(leg):
                raise ValueError('The separate Legacy UNII table differs from this release')
            db.execute('INSERT INTO source_file VALUES(?,?,?)', (legacy_file.name, 'same as ' + leg, digest(legacy_file)))
        inserts = 'INSERT INTO substance VALUES(' + ','.join('?' for _ in range(len(cols) + 1)) + ')'
        db.executemany(inserts, ((*row, 'records') for row in tsv(records, rec, RECORD_COLUMNS)))
        db.executemany('INSERT INTO legacy VALUES(?,?,?)', tsv(records, leg, ['Legacy UNII', 'UNII', 'PT']))
        known = {r[0] for r in db.execute('SELECT unii FROM substance')}
        def names_rows():
            for name, typ, unii, display in tsv(names, nm, ['NAME', 'TYPE', 'UNII', 'DISPLAY_NAME']):
                if unii not in known:
                    db.execute("INSERT INTO substance(unii,display_name,record_origin) VALUES(?,?,'names_only')",
                               (unii, display))
                    known.add(unii)
                yield name, typ, unii, display
        db.executemany('INSERT INTO dictionary_name(name,name_type,unii,display_name_in_names) VALUES(?,?,?,?)', names_rows())
        db.execute('CREATE INDEX dictionary_name_by_unii ON dictionary_name(unii)')
        db.create_function('namekey', 1, key, deterministic=True)
        db.create_function('codekey', 1, code_key, deterministic=True)
        db.execute("""INSERT OR IGNORE INTO name_index
                    SELECT 'exact', namekey(name), unii, name, name_type FROM dictionary_name ORDER BY id""")
        for column, tag in [('display_name', 'preferred'), ('utf8_display_name', 'preferred_utf8'), ('unii', 'UNII'),
                            ('rn', 'RN')]:
            db.execute(f"""INSERT OR IGNORE INTO name_index SELECT 'exact', namekey({column}), unii, {column}, ?
                            FROM substance WHERE {column} IS NOT NULL AND {column} <> ''""", (tag,))
        index_legacy(db)
        for column in ['ncit', 'rxcui', 'pubchem', 'inchikey']:
            entries = ((prefix + one, unii, one, column.upper())
                       for unii, val in db.execute(f"SELECT unii,{column} FROM substance WHERE {column} <> ''")
                       for atom in val.split(';') if (one := atom.strip())
                       for prefix in (['', 'INCHIKEY:'] if column == 'inchikey' else
                                      [column.upper() + ':', column.upper() + ': ']))
            db.executemany("INSERT OR IGNORE INTO name_index VALUES('exact',namekey(?),?,?,?)", entries)
        db.execute("""INSERT OR IGNORE INTO name_index SELECT 'code', codekey(key), unii, dictionary_spelling, name_type
                      FROM name_index WHERE method='exact' AND name_type IN ('cd','of','preferred')
                      AND codekey(key) IS NOT NULL ORDER BY key""")
        db.executemany('INSERT INTO metadata VALUES(?,?)',
                       [('release', release), ('created_utc', utc()), ('source_url', 'https://precision.fda.gov/uniisearch/archive'),
                        ('normalization', 'NFC, lowercase, whitespace and typographic hyphens; code spacing only on fallback')])
        print('UNII reference', release, db.execute('SELECT count(*) FROM substance').fetchone()[0],
              'substances;', db.execute('SELECT count(*) FROM dictionary_name').fetchone()[0], 'names', flush=True)


if __name__ == '__main__':
    import argparse
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('names', type=Path)
    cli.add_argument('records', type=Path)
    cli.add_argument('target', type=Path)
    cli.add_argument('--legacy', type=Path)
    args = cli.parse_args()
    build(args.names, args.records, args.legacy, args.target)

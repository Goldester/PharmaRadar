"""Build a self-contained trial-to-UNII crosswalk from the local six-year archive."""

import argparse
import functools
import itertools
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from radar.catalog.ingredient_names import ingredient_display_name
from radar.catalog.unii_aact import stage
from radar.catalog.unii_cards import CONTROL, historical_cards, primary_cards
from radar.catalog.unii_dictionary import code_key, digest, key, new_database, utc


TYPES = {'DRUG', 'BIOLOGICAL', 'GENETIC', 'DIETARY_SUPPLEMENT', 'COMBINATION_PRODUCT', 'REPORTED'}
COMBINATION = re.compile(r'\b(?:plus|versus|vs\.?|with|and|or|combined|combination|regimen)\b|'
                         r'\s[+&/]\s|(?<=\w)\+(?=\w)|(?<=[a-z])/(?=[a-z])', re.I)
TYPE_PREFIX = re.compile(r'^(?:drug|biological|genetic|dietary supplement|combination product|other):\s*', re.I)
SHORT = re.compile(r'[^\W_]+', re.UNICODE)
WORD = re.compile(r'[A-Za-z0-9]+(?:[-‐‑–\'][A-Za-z0-9]+)*')
PLAIN_PHRASE = re.compile(r"[a-z0-9]+(?:[ '-][a-z0-9]+){0,12}")
# These short/general English words are especially frequent as non-substance trial prose.
# They remain available for whole-field dictionary matching.
COMMON = set('study control treatment group tablet capsule solution injection oral active placebo matching '
             'standard test drug water air oxygen nitrogen carbon blood plasma serum protein cells cell '
             'iron calcium sodium potassium phosphorus therapy medicine lead gold silver normal '
             'complete response balance free comfort rescue boost energy focus clear vision select '
             'plus life advanced impact ensure recovery relief support target basic natural'.split())
SCHEMA = """
CREATE TABLE name_match(value_id INTEGER NOT NULL REFERENCES raw_value, unii TEXT NOT NULL REFERENCES molecule,
   method TEXT NOT NULL, dictionary_spelling TEXT NOT NULL, name_type TEXT NOT NULL, PRIMARY KEY(value_id,unii)) WITHOUT ROWID;
CREATE TABLE mention(value_id INTEGER NOT NULL REFERENCES raw_value, start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL,
   unii TEXT NOT NULL REFERENCES molecule, dictionary_spelling TEXT NOT NULL, candidate_count INTEGER NOT NULL,
   PRIMARY KEY(value_id,start_offset,end_offset,unii)) WITHOUT ROWID;
CREATE INDEX occurrence_by_value ON occurrence(value_id,field_id);
CREATE INDEX occurrence_by_intervention ON occurrence(intervention_id,field_id,value_id) WHERE intervention_id IS NOT NULL;
CREATE INDEX intervention_by_version ON intervention(version_id);
CREATE INDEX version_by_study ON version(study_id,source);
CREATE INDEX observation_by_version ON observation(version_id,file_id);
"""


class Lookup:
    def __init__(self, db):
        self.db = db
        self.find = functools.lru_cache(75_000)(self._find)

    def _find(self, spelling):
        if not spelling:
            return ()
        for mode, token in [('exact', spelling), ('code', code_key(spelling))]:
            if token:
                rows = tuple(self.db.execute('SELECT unii,dictionary_spelling,name_type FROM ref.name_index '
                                             'WHERE method=? AND key=?', (mode, token)))
                if rows:
                    return tuple((u, mode, word, typ) for u, word, typ in rows)
        return ()

    def whole(self, raw):
        normalized = key(raw)
        hits = self.find(normalized)
        if hits:
            return normalized, hits
        no_type = TYPE_PREFIX.sub('', raw.strip())
        variations = []
        if no_type != raw.strip():
            variations.append(('registry_prefix', no_type))
        stripped = ingredient_display_name(no_type)
        if stripped != unicodedata.normalize('NFKC', no_type).strip():
            variations.append(('labelled_strength', stripped))
        for method, spelling in variations:
            token = key(spelling)
            hits = self.find(token)
            if hits:
                return token, tuple((u, method + '/' + basis, word, typ) for u, basis, word, typ in hits)
        return normalized, ()


def match_status(token, hits):
    if not hits:
        return 'unmatched'
    if len(hits) > 1:
        return 'ambiguous'
    if hits[0][3] not in {'UNII', 'legacy_UNII', 'RN', 'INCHIKEY'}:
        joined = ''.join(SHORT.findall(token))
        punctuated_code = hits[0][3] == 'cd' and '-' in token and any(c.isdigit() for c in token)
        if (len(joined) <= 3 and not punctuated_code) or joined.isdigit():
            return 'review_short'
    return 'unique'


def whole_fields(db, lookup):
    direct = {v for v, in db.execute("""SELECT DISTINCT o.value_id FROM field f JOIN occurrence o ON o.field_id=f.id
                                         WHERE f.role IN ('name','alias','translation','arm_intervention_name')""")}
    max_length = db.execute("SELECT max(length(key)) FROM ref.name_index WHERE method='exact'").fetchone()[0]
    updated, matches = [], []
    counts = Counter()
    def flush():
        db.executemany('UPDATE raw_value SET match_status=? WHERE id=?', updated)
        db.executemany('INSERT INTO name_match VALUES(?,?,?,?,?)', matches)
        updated.clear()
        matches.clear()
    for i, raw in db.execute('SELECT id,raw FROM raw_value ORDER BY id'):
        # The longest dictionary key bounds literal matches even in narrative fields.
        if i not in direct and len(raw) > max_length and len(key(raw)) > max_length:
            status = 'unmatched'
        else:
            token, hits = lookup.whole(raw)
            status = match_status(token, hits)
            matches.extend((i, *hit) for hit in hits)
        counts[status] += 1
        updated.append((status, i))
        if len(updated) >= 10_000:
            flush()
    flush()
    print('Whole-field spellings', dict(counts), flush=True)


def resolve(kind, raw, status, primary_ids, alternatives):
    if kind == 'PLACEBO_ARM' or CONTROL.search(raw):
        return 'placebo_or_sham', None
    if kind.upper().replace(' ', '_') not in TYPES:
        return 'other_intervention_type', None
    if COMBINATION.search(ingredient_display_name(raw)):
        return 'regimen_or_combination', None
    if status in {'ambiguous', 'review_short'}:
        return 'review_' + ('ambiguous' if status == 'ambiguous' else 'short'), None
    if primary_ids:
        primary, = primary_ids
        if any(primary not in ids for ids in alternatives):
            return 'review_conflict', None
        return 'mapped_name', primary
    if not alternatives:
        return 'unmatched', None
    union = set.union(*alternatives)
    if len(union) > 1:
        return 'review_conflict', None
    if code_key(key(ingredient_display_name(raw))):
        return 'mapped_registry_alias', next(iter(union))
    return 'review_alias', None


def interventions(db):
    identities = defaultdict(set)
    for v, u in db.execute('SELECT value_id,unii FROM name_match'):
        identities[v].add(u)
    alias_rows = db.execute("""SELECT o.intervention_id,o.value_id FROM occurrence o JOIN field f ON f.id=o.field_id
            JOIN raw_value v ON v.id=o.value_id WHERE o.intervention_id IS NOT NULL AND f.role IN ('alias','translation')
            AND v.match_status IN ('unique','ambiguous') ORDER BY o.intervention_id""")
    groups = ((i, [identities[v] for _, v in vals]) for i, vals in itertools.groupby(alias_rows, key=lambda row:row[0]))
    nxt, changes = next(groups, None), []
    query = """SELECT i.id,i.kind,i.name_id,coalesce(v.raw,''),v.match_status FROM intervention i
               LEFT JOIN raw_value v ON v.id=i.name_id ORDER BY i.id"""
    for iid, kind, value, raw, status in db.execute(query):
        alts = []
        if nxt and nxt[0] == iid:
            alts = nxt[1]
            nxt = next(groups, None)
        decision, unii = resolve(kind, raw, status, identities.get(value), alts)
        changes.append((decision, unii, iid))
        if len(changes) == 10_000:
            db.executemany('UPDATE intervention SET status=?,unii=? WHERE id=?', changes)
            changes.clear()
    db.executemany('UPDATE intervention SET status=?,unii=? WHERE id=?', changes)
    print('Resolved interventions', flush=True)


def vocabulary(db):
    """A restricted vocabulary for literal mentions in prose, distinct from identity resolution."""
    phrases = set()
    def add(raw):
        v = key(raw)
        if (v not in COMMON and 4 <= len(v) <= 95 and PLAIN_PHRASE.fullmatch(v)
                and not v.isdigit() and (len(v) >= 5 or any(c.isdigit() for c in v))):
            phrases.add(v)
    for name, typ in db.execute("SELECT name,name_type FROM ref.dictionary_name WHERE name_type IN ('of','bn','cd')"):
        if typ != 'cd' or code_key(key(name)):
            add(name)
    for name, in db.execute("""SELECT DISTINCT m.dictionary_spelling FROM name_match m
             JOIN raw_value r ON r.id=m.value_id WHERE r.match_status='unique' AND EXISTS
             (SELECT 1 FROM occurrence o JOIN field f ON f.id=o.field_id WHERE o.value_id=m.value_id
              AND f.role IN ('name','alias','translation'))"""):
        add(name)
    trie = {}
    for v in sorted(phrases):
        node = trie
        for word in v.split(' '):
            node = node.setdefault(word, {})
        node[None] = v
    return trie


def text_mentions(raw, trie, lookup):
    # Keep offsets in the original Unicode string and require full lexical boundaries.
    # Longest registered phrase wins at a position (e.g. a named salt over a shorter base).
    pos = 0
    while (m := WORD.search(raw, pos)):
        pos = m.end()
        if ((m.start() and (raw[m.start()-1].isalnum() or raw[m.start()-1] in "_-'‐‑–")) or
                (pos < len(raw) and (raw[pos].isalnum() or raw[pos] in "_-'‐‑–"))):
            continue
        node = trie.get(key(m[0]))
        if not node:
            continue
        longest = (pos, node[None]) if None in node else None
        next_at = pos
        while len(node) > (None in node) and next_at < len(raw) and raw[next_at].isspace():
            while next_at < len(raw) and raw[next_at].isspace():
                next_at += 1
            cont = WORD.match(raw, next_at)
            if not cont or (cont.end() < len(raw) and (raw[cont.end()].isalnum() or raw[cont.end()] in "_-'‐‑–")):
                break
            node = node.get(key(cont[0]))
            if not node:
                break
            next_at = cont.end()
            if None in node:
                longest = (next_at, node[None])
        if longest:
            pos, registered = longest
            hits = lookup.find(registered)
            if match_status(registered, hits) in ('unique', 'ambiguous'):
                for u, _, spelling, _ in hits:
                    yield m.start(), pos, u, spelling, len(hits)


def mentions(db, lookup):
    trie = vocabulary(db)
    print('Searching source text for dictionary mentions', flush=True)
    batch = []
    for idx, raw in db.execute("SELECT id,raw FROM raw_value WHERE match_status='unmatched' ORDER BY id"):
        batch.extend((idx, *r) for r in text_mentions(raw, trie, lookup))
        if len(batch) >= 5000:
            db.executemany('INSERT INTO mention VALUES(?,?,?,?,?,?)', batch)
            batch.clear()
    db.executemany('INSERT INTO mention VALUES(?,?,?,?,?,?)', batch)


VIEWS = """
CREATE INDEX name_match_by_unii ON name_match(unii,value_id);
CREATE INDEX name_match_by_spelling ON name_match(dictionary_spelling COLLATE NOCASE,unii);
CREATE INDEX intervention_by_unii ON intervention(unii,version_id) WHERE unii IS NOT NULL;
CREATE INDEX mention_by_unii ON mention(unii,value_id);
CREATE INDEX occurrence_by_version ON occurrence(version_id,field_id);
CREATE TABLE trial_molecule(unii TEXT NOT NULL REFERENCES molecule,study_id INTEGER NOT NULL REFERENCES study,
  source_count INTEGER NOT NULL, current_registry_record INTEGER NOT NULL, PRIMARY KEY(unii,study_id)) WITHOUT ROWID;
INSERT INTO trial_molecule
  SELECT i.unii,v.study_id,count(DISTINCT v.source),max(v.source<>'AACT') FROM intervention i JOIN version v ON v.id=i.version_id
  WHERE i.unii IS NOT NULL GROUP BY i.unii,v.study_id;
CREATE INDEX trial_molecule_by_study ON trial_molecule(study_id,unii);
CREATE VIEW v_molecule_trials AS SELECT t.unii,m.preferred_name,s.registry,s.trial_id,t.source_count,t.current_registry_record
  FROM trial_molecule t JOIN molecule m ON m.unii=t.unii JOIN study s ON s.id=t.study_id;
CREATE VIEW v_name_matches AS SELECT r.id AS value_id,r.raw AS trial_spelling,r.match_status,n.method,n.unii,
  m.preferred_name,n.dictionary_spelling,n.name_type FROM raw_value r LEFT JOIN name_match n ON n.value_id=r.id
  LEFT JOIN molecule m ON m.unii=n.unii;
CREATE VIEW v_interventions AS SELECT s.registry,s.trial_id,v.source,v.id AS version_id,i.id AS intervention_id,
  i.ordinal,i.kind,r.raw AS trial_name,i.status,i.unii,m.preferred_name FROM intervention i JOIN version v ON v.id=i.version_id
  JOIN study s ON s.id=v.study_id LEFT JOIN raw_value r ON r.id=i.name_id LEFT JOIN molecule m ON m.unii=i.unii;
CREATE VIEW v_registry_aliases AS SELECT s.registry,s.trial_id,v.source,i.id AS intervention_id,r.raw AS trial_spelling,
  f.role,i.unii,m.preferred_name,i.status AS intervention_status,
  CASE WHEN n.unii IS NOT NULL THEN 'dictionary' ELSE 'reported_in_this_intervention' END AS alias_basis
  FROM intervention i JOIN version v ON v.id=i.version_id JOIN study s ON s.id=v.study_id
  JOIN molecule m ON m.unii=i.unii JOIN occurrence o ON o.intervention_id=i.id
  JOIN field f ON f.id=o.field_id AND f.role IN ('name','alias','translation') JOIN raw_value r ON r.id=o.value_id
  LEFT JOIN name_match n ON n.value_id=o.value_id AND n.unii=i.unii;
CREATE VIEW v_field_evidence AS SELECT s.registry,s.trial_id,v.source,o.version_id,o.intervention_id,o.id AS occurrence_id,
  sf.relative_path AS source_file,sf.as_of,b.registry_date,b.locator AS card_locator,
  CASE WHEN v.source='AACT' AND i.ordinal IS NOT NULL THEN json_extract(b.native_intervention_ids,'$['||i.ordinal||']') END AS aact_intervention_id,
  printf(f.path_format,o.i,o.j,o.k) AS source_path,f.role,o.start_offset,o.end_offset,r.id AS value_id,r.raw,
  r.match_status,n.unii,n.method,n.dictionary_spelling,n.name_type FROM occurrence o JOIN field f ON f.id=o.field_id
  JOIN version v ON v.id=o.version_id JOIN study s ON s.id=v.study_id JOIN observation b ON b.version_id=v.id
  JOIN source_file sf ON sf.id=b.file_id JOIN raw_value r ON r.id=o.value_id
  LEFT JOIN intervention i ON i.id=o.intervention_id LEFT JOIN name_match n ON n.value_id=r.id;
CREATE VIEW v_context_mentions AS SELECT s.registry,s.trial_id,v.source,o.version_id,o.id AS occurrence_id,o.intervention_id,
  printf(f.path_format,o.i,o.j,o.k) AS source_path,f.role,r.raw AS field_text,
  h.start_offset,h.end_offset,substr(r.raw,h.start_offset+1,h.end_offset-h.start_offset) AS quoted_name,
  h.unii,m.preferred_name,h.dictionary_spelling,h.candidate_count FROM mention h JOIN raw_value r ON r.id=h.value_id
  JOIN occurrence o ON o.value_id=r.id JOIN field f ON f.id=o.field_id JOIN version v ON v.id=o.version_id
  JOIN study s ON s.id=v.study_id JOIN molecule m ON m.unii=h.unii;
"""


def match(db, reference):
    if not reference.is_file():
        raise FileNotFoundError(reference)
    db.execute('ATTACH DATABASE ? AS ref', (reference.resolve().as_uri() + '?mode=ro',))
    db.execute('PRAGMA ref.cache_size=-120000')
    db.execute('PRAGMA ref.mmap_size=536870912')
    db.execute('INSERT INTO molecule SELECT unii,display_name,substance_type,ingredient_type,record_origin FROM ref.substance')
    db.executemany('INSERT INTO metadata VALUES(?,?)', [
        ('dictionary_release', db.execute("SELECT value FROM ref.metadata WHERE key='release'").fetchone()[0]),
        ('dictionary_sha256', digest(reference)), ('created_utc', utc()),
        ('coverage', 'CTgov API cohort, archived AACT versions, local WHO ICTRP intervals, UMIN registrations in archive_range'),
        ('mention_scope', 'Literal Latin-script official/trade names, development codes and observed dictionary terms. Mentions are contextual.'),
    ])
    db.executescript(SCHEMA)
    lookup = Lookup(db)
    whole_fields(db, lookup)
    interventions(db)
    mentions(db, lookup)
    db.executescript(VIEWS)
    validate(db)
    db.commit()
    db.execute('DETACH DATABASE ref')


def validate(db):
    for sql, problem in [
        ('SELECT 1 FROM source_file f LEFT JOIN (SELECT file_id,count(*) AS n FROM observation GROUP BY file_id) x '
         'ON x.file_id=f.id WHERE f.expected_cards<>coalesce(x.n,0)', 'source observation counts'),
        ('SELECT 1 FROM intervention WHERE status IS NULL OR ((unii IS NOT NULL) <> '
         "(status IN ('mapped_name','mapped_registry_alias')))", 'intervention decisions'),
        ("SELECT 1 FROM raw_value WHERE match_status IS NULL", 'unclassified spelling'),
        ("SELECT 1 FROM raw_value r LEFT JOIN (SELECT value_id,count(*) n FROM name_match GROUP BY value_id) m "
         "ON r.id=m.value_id WHERE (r.match_status='unmatched' AND m.n IS NOT NULL) OR "
         "(r.match_status IN ('unique','review_short') AND coalesce(m.n,0)<>1) OR "
         "(r.match_status='ambiguous' AND coalesce(m.n,0)<2)", 'candidate counts')]:
        if db.execute(sql + ' LIMIT 1').fetchone():
            raise ValueError('Crosswalk check failed: ' + problem)


def build(history, reference, output):
    with tempfile.TemporaryDirectory(prefix='unii-aact-', dir=output.parent) as tmp:
        staged = Path(tmp)
        stage(history, staged)
        with new_database(output) as db:
            primary_cards(db, history)
            historical_cards(db, staged)
            match(db, reference)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('history', type=Path)
    cli.add_argument('dictionary', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    build(args.history, args.dictionary, args.output)

"""Local V2 reference index and original MIRA decisions for live registry inputs."""

from collections import defaultdict
from contextlib import closing
from datetime import date
import gzip
import json
from pathlib import Path
import sqlite3
import re
from types import SimpleNamespace

import polars as pl

from phase_rank.identity import Identities, normalize, surface
from radar.catalog import molecule_catalog as catalog, registry_synonyms as synonyms
from radar.registries.regulatory_refresh import atomic
from . import normalizer, ingest, modelpack
from .packages import Problem, digest
from .scoring import fingerprint
from .portable import token


PRESENTATION = re.compile(
    r"([a-z]{2,7}-?\d{3,7}[a-z]?)\s+(?:oral\s+)?"
    r"(?:tablets?|capsules?|suspension|solution|injection)"
    r"(?:\s+(?:fasted|fed|single dose|multiple dose))?",
    re.I,
)


def title_codes(arms, titles):
    """Concordant full drug code in the same trial's title and a complete formulation.

    No substring transfer, no placebo, isotope, mixture or description. This
    is live acquisition only. Never backfill a previous study edition.
    """
    for n, i, raw in arms.select("nct_id", "intervention_id", "name").unique().iter_rows():
        m = PRESENTATION.fullmatch(raw or "")
        if m and re.search(r"(?<![\w-])" + re.escape(m[1]) + r"(?![\w-])", titles.get(n) or "", re.I):
            yield n, i, raw, m[1]


def dictionaries(store):
    return {s["id"]: s["last"] for s in ingest.sources(store) if s["id"] in ("ncit", "unii") and s["last"]}


def signature(store):
    return fingerprint(
        [
            normalizer.REV,
            digest(Path(__file__)),
            {k: (s["sha256"], s["date"]) for k, s in dictionaries(store).items()},
        ]
    )


def references(store, emit, download=False, day=None):
    for k in ("ncit", "unii"):
        if k not in dictionaries(store):
            if not download:
                raise Problem("Нужен словарь " + k + ". Восстанови полный нормализатор.")
            emit("Получаю словарь " + k)
            child = SimpleNamespace(progress=emit, commit=lambda action: (emit("Сохранение словаря"), action()))
            ingest.run(store, SimpleNamespace(source=k, operation="dictionary", consent=True), child)
    files = {}
    for k, s in dictionaries(store).items():
        if (s.get("date") or s["checked_at"][:10]) > str(date.today()):
            raise Problem("Дата словаря " + k + " находится в будущем.")
        if day and (s.get("date") or s["checked_at"][:10]) > str(day):
            raise Problem("Словарь " + k + " появился позже выбранного среза. Нужен выпуск на дату расчёта.")
        f = store.home / "dictionaries" / s["artifact"]
        if f.parent != store.home / "dictionaries" or not f.is_file() or digest(f) != s["sha256"]:
            raise Problem("Проверь целостность словаря " + k)
        files[k] = f
    folder = normalizer.location(store.home)
    dest = folder / (signature(store) + ".sqlite")
    if dest.exists() and dest.with_suffix(".json").exists():
        if digest(dest) == json.loads(dest.with_suffix(".json").read_bytes())["sha256"]:
            return dest
    emit("V2 · объединяю синонимы и идентификаторы FDA UNII и NCIt")
    tmp = dest.with_suffix(".part")
    tmp.unlink(missing_ok=True)
    with closing(sqlite3.connect(tmp, uri=True)) as db, db:
        db.executescript(catalog.SCHEMA)
        db.execute("ATTACH ? AS fda", (files["unii"].as_uri() + "?mode=ro",))
        catalog.reference_index(db, files["ncit"])
    emit("Сохраняю справочник V2")
    tmp.replace(dest)
    atomic(dest.with_suffix(".json"), dict(sha256=digest(dest), inputs=dictionaries(store)))
    return dest


class Full(Identities):
    normalizer_version = 2

    def __init__(self, store, db, blob, labels, emit, force=False):
        self.lookup = catalog.dictionary_lookup(db)
        self.preferred = dict(db.execute("SELECT ref,preferred FROM reference"))
        path = normalizer.dictionary(store.home) / "drug_molecule/00000000.parquet"
        if digest(path) != ingest.TARGETS["drug_molecule"]:
            raise Problem("Повреждён словарь Open Targets.")
        self.names = {}
        self.parent = {}
        lex = defaultdict(set)
        drugs = pl.read_parquet(path, columns=["id", "name", "parentId", "synonyms", "tradeNames"])
        parents = dict(drugs.select("id", "parentId").iter_rows())
        for chem, name, parent, aliases, trades in drugs.iter_rows():
            self.names[chem] = name or chem
            root = chem
            seen = set()
            while root not in seen and parents.get(root) in parents:
                seen.add(root)
                root = parents[root]
            self.parent[chem] = root
            for s in [name, *[x["label"] for x in (aliases or []) + (trades or [])]]:
                if s:
                    lex[surface(s)].add(root)
        self.lexicon = {k: next(iter(v)) for k, v in lex.items() if len(k) >= 4 and len(v) == 1}
        self.bridge = blob["bridge"]
        self.raw_labels = {s: s.lower() for s in labels}
        self.typed = {}
        self.registry_rules = {}
        for key in set(self.raw_labels.values()):
            entry = blob["terms"].get(token(key))
            if entry is not None and not force:
                self.typed[key] = frozenset(entry[0])
        self.extra = normalizer.decisions(store.home, set(self.raw_labels.values()) - self.typed.keys(), emit)
        for label, row in self.extra.items():
            self.typed[label] = frozenset(self.parent[c] for c in row["ids"])
        self.ambiguous = {k for k, v in self.typed.items() if len(v) > 1}
        self.direct = pl.DataFrame(schema=dict(nct_id=pl.String, raw_key=pl.String, molecule_id=pl.String))
        self.builder = synonyms.EvidenceBuilder(db, self.typed, self.names, self.bridge)
        # Reconstruct the dated seed without shipping a registry or a dictionary.
        known = {token(x.lower()): x for x in sorted({*labels, *(normalize(s) for s in labels)})}
        for raw in labels:
            key = normalize(raw)
            marker = token(key)
            if marker in blob["rules"]:
                row = blob["rules"][marker]
                self.registry_rules["", key] = (
                    synonyms.Target(row[0], self.names.get(row[0]) or known.get(row[1], key), row[2])
                    if row
                    else None
                )

    def learn(self, arms, aliases, day, emit):
        # Only explicit aliases of the same intervention on this snapshot vote.
        # Unanchored and conflicting chains go through the original V2 resolver.
        keys = ["nct_id", "intervention_id"]
        pairs = (
            arms.select(*keys, "name")
            .unique()
            .join(aliases.group_by(keys).agg(pl.col("name").unique().sort().alias("other")), on=keys)
        )
        facts = {}
        for i, (raw, other) in enumerate(pairs.select("name", "other").unique().iter_rows()):
            result = self.builder.assess(raw, other)
            if result:
                facts[json.dumps(result)] = str(day)
            if i % 10000 == 0:
                emit(f"V2 · проверяю пары синонимов · {i:,}")
        for (_, k), r in self.registry_rules.items():
            facts[
                json.dumps(
                    [(k, r.ident, r.display, r.ref, "dated_anchor") if r else (k, "", "", "", "conflict")]
                )
            ] = str(day)
        for label, ids in self.typed.items():
            k = normalize(label)
            if ids and synonyms.reusable(k):
                for ident in ids:
                    facts[json.dumps([(k, ident, self.names[ident], "", "MIRA")])] = str(day)
        with closing(sqlite3.connect(":memory:")) as memory:
            memory.execute("CREATE TABLE registry_intervention_input(seen TEXT)")
            self.registry_rules = synonyms.registry_index(memory, str(day), facts, dated_only=True)

    def release(self):
        for f in (self.resolve, self.reference_at, self.fallback_template, self.lookup, self.builder.label):
            if hasattr(f, "cache_clear"):
                f.cache_clear()

    def resolve_in_study(self, raw, aliases, scope=None):
        ordinary = super().resolve_in_study(raw, aliases, scope)
        code = getattr(self, "presentations", {}).get(raw)
        if (
            not code
            or aliases != (code,)
            or ordinary[2]
            not in {"legacy_internal", "unverified_description", "mira_alias", "catalog_global_name"}
        ):
            return ordinary
        actual = super().resolve_in_study(code, ())
        if actual[0] and (
            ordinary[2] in {"legacy_internal", "unverified_description"} or ordinary[0] == actual[0]
        ):
            return actual[0], actual[1], "title_presentation_" + actual[2], *actual[3:]
        return ordinary


def normalize_registry(store, blob, raw, studies, day, emit, quoted):
    arms, aliases = [pl.read_parquet(raw / (k + ".parquet")) for k in ("arms", "aliases")]
    if quoted:
        arms = arms.with_columns(pl.col("name").replace(quoted))
    labels = set(arms["name"]) | set(aliases["name"])
    labels.discard(None)
    titles = dict(pl.read_parquet(raw / "titles.parquet", columns=["nct_id", "brief_title"]).iter_rows())
    pairs = list(title_codes(arms, titles))
    labels.update(code for _, _, _, code in pairs)
    ref = references(store, emit, day=day)
    with closing(sqlite3.connect(ref.as_uri() + "?mode=ro", uri=True)) as db:
        ids = Full(store, db, blob, labels, emit)
        try:
            ids.learn(arms, aliases, day, emit)
            ids.presentations = {}
            supplements = []
            basis = defaultdict(dict)
            supplied = set(aliases.select("nct_id", "intervention_id").unique().iter_rows())
            for n, i, name, code in pairs:
                if (n, i) in supplied:
                    continue
                if ids.resolve_in_study(name, ())[2] not in {"legacy_internal", "unverified_description"}:
                    continue
                ids.presentations[name] = code
                match = ids.resolve_in_study(name, (code,))
                if match[0] and match[2].startswith("title_presentation_"):
                    basis[n, match[0]][name] = code
                    supplements.append((n, i, code))
            if supplements:
                extra = pl.DataFrame(supplements, orient="row", schema=["nct_id", "intervention_id", "name"])
                aliases = pl.concat([aliases.select(extra.columns), extra])
            emit("V2 · определяю роли и связи с исследованиями")
            links, counts = ids.links(arms, studies, aliases)
            if basis:
                evidence = pl.DataFrame(
                    [(n, ident, sorted(set(items.values()))) for (n, ident), items in basis.items()],
                    orient="row",
                    schema=["nct_id", "molecule_id", "title_codes"],
                )
                links = links.join(evidence, on=["nct_id", "molecule_id"], how="left")
                links = links.with_columns(
                    pl.col("source_aliases")
                    .list.set_difference(pl.col("title_codes").fill_null([]))
                    .list.sort()
                )
            counts = counts["identity_routes"]
            counts["out_of_pack"] = len(ids.extra)
            counts["title_presentations"] = len(supplements)
            counts["ambiguous_keys"] = sum(t is None for t in ids.registry_rules.values())
            return links.with_columns(pl.lit(None, dtype=pl.Boolean).alias("mira_nct_agrees")), counts
        finally:
            ids.release()


def sample(store, db, molecules, work, day, emit):
    """Reuse the registry adapter for personal subsets. Keep unassigned originals."""
    from . import ct_delta, portable
    from hashlib import sha256

    groups, others, titles = [], [], []
    literal = {}
    for n, data in db.execute("SELECT id,data FROM study"):
        trial = json.loads(data)
        source = trial["record"].get("arms")
        if not source:
            continue
        rows, aliases = ct_delta.arms(source, n)
        groups.extend(rows)
        others.extend(aliases)
        titles.append((n, trial["title"]))
        for raw in source.get("interventions", []):
            if raw.get("type") in ("DRUG", "BIOLOGICAL") and raw.get("name"):
                name = raw["name"]
                ident = "ct-" + sha256((raw["type"] + "|" + name).encode()).hexdigest()[:32]
                literal[n, name] = ident
    if not groups:
        return
    emit("Сопоставляю выборку с MIRA + V2")
    pl.DataFrame(groups, infer_schema_length=None).write_parquet(work / "arms.parquet")
    pl.DataFrame(
        others, schema=dict(nct_id=pl.String, intervention_id=pl.String, name=pl.String)
    ).write_parquet(work / "aliases.parquet")
    pl.DataFrame(titles, schema=["nct_id", "brief_title"], orient="row").write_parquet(work / "titles.parquet")
    with gzip.open(modelpack.ROOT / "encoder.json.gz") as f:
        blob = json.load(f)
    if normalizer.state(store)["ready"]:
        links, _ = normalize_registry(store, blob, work, None, day, emit, {})
    else:
        links, _, _ = portable.normalize_rows(blob, work, None, emit)
    ownership = defaultdict(set)
    for n, _ in titles:
        db.execute("DELETE FROM link WHERE study=? AND molecule NOT LIKE 'ct-%'", (n,))
    for (n, name), ident in literal.items():
        molecules.setdefault(ident, dict(name=name))
        db.execute(
            "INSERT OR IGNORE INTO link VALUES(?,?,?)",
            (ident, n, json.dumps(dict(role="unassigned", raw_names=[name]))),
        )
    for r in links.iter_rows(named=True):
        mid, n, label = r.pop("molecule_id"), r.pop("nct_id"), r.pop("display")
        target = molecules.setdefault(
            mid,
            dict(
                name=label,
                v2=dict(
                    source="Выборка ClinicalTrials.gov · MIRA + V2 · все роли", aliases={}, catalog_release=day
                ),
            ),
        )
        for name in r["raw_names"]:
            db.execute("DELETE FROM link WHERE molecule=? AND study=?", (literal.get((n, name)), n))
        for name in [*r["raw_names"], *(r["source_aliases"] or []), *(r.get("title_codes") or [])]:
            ownership[name.casefold()].add(mid)
            target["v2"]["aliases"][name] = [None, "ClinicalTrials.gov " + n]
        db.execute("INSERT INTO link VALUES (?,?,?)", (mid, n, json.dumps(r)))
    for record in molecules.values():
        if "v2" in record:
            record["v2"]["aliases"] = {
                s: ref for s, ref in record["v2"]["aliases"].items() if len(ownership[s.casefold()]) == 1
            }


def inspect(store, label, job):
    if not label.strip():
        raise Problem("Введи название или исследовательский код.")
    with gzip.open(modelpack.ROOT / "encoder.json.gz") as stream:
        blob = json.load(stream)
    ref = references(store, job.progress)
    with closing(sqlite3.connect(ref.as_uri() + "?mode=ro", uri=True)) as db:
        ids = Full(store, db, blob, [label], job.progress, force=True)
        try:
            ident, name, method, *_ = ids.resolve_in_study(label, ())
            return dict(
                label=label,
                id=ident,
                display=name,
                method=method,
                reference=ids.reference_at(label),
                in_pack=token(label.lower()) in blob["terms"],
                mira=ids.extra[label.lower()],
                version=signature(store),
                date=date.today().isoformat(),
            )
        finally:
            ids.release()

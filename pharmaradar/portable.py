"""Apply the original V2 resolver with precomputed, spelling-specific MIRA decisions."""

from datetime import date
from pathlib import Path
from functools import lru_cache
import gzip
import hashlib
import json
import re
import shutil

import polars as pl

from phase_rank.identity import Identities, normalize, molecular_programs, entity_kind
from phase_rank.features import ID, phase_value
from radar.catalog.registry_synonyms import Target
from . import engine, modelpack, scoring, pipeline, live_registry
from .packages import Problem, digest
from .projection import project
from .training import TITLES, load


def token(text):
    return hashlib.blake2b(text.encode(), digest_size=16).hexdigest()


class Resolver(Identities):
    """Cache only terminal dictionary operations. Re-evaluate aliases, conflicts,
    object kind, arm membership and eligibility on every new registry record.
    An absent MIRA decision is *never* equivalent to an explicit negative.
    """

    normalizer_version = 2

    def __init__(self, encoder, labels):
        self.names = encoder["names"]
        self.bridge = encoder["bridge"]
        self.classes = encoder["classes"]
        self.terms = encoder["terms"]
        self.parent, self.registry_rules = {}, {}
        self.typed, self.raw_labels = {}, {}
        self.spelling, self.pending = {}, set()
        self.lookup = self.reference_at  # enable V2's verified-reference conflict gate
        self.direct = pl.DataFrame(schema=dict(nct_id=pl.String, raw_key=pl.String, molecule_id=pl.String))
        for label in sorted(labels):
            key = token(label.lower())
            if key in self.classes:
                self.spelling.setdefault(key, label)
            if key not in self.terms:
                self.pending.add(label)
                continue
            self.raw_labels[label] = key
            self.typed[key] = frozenset(self.terms[key][0])
            norm = normalize(label)
            rule = token(norm)
            if rule in encoder["rules"]:
                row = encoder["rules"][rule]
                self.registry_rules["", norm] = Target(*row) if row else None
        # Prefer the source spelling over its stripped presentation.
        for label in sorted(labels):
            norm = normalize(label)
            key = token(norm.lower())
            if key in self.classes:
                self.spelling.setdefault(key, norm)

    def reference_at(self, raw):
        return self.terms[self.raw_labels[raw]][1]

    def single_object(self, raw, pieces):
        return self.terms[self.raw_labels[raw]][2]

    def fallback_template(self, raw):
        result = self.terms[self.raw_labels[raw]][3]
        if result is None:
            raise Problem("Нарушен порядок нормализации MIRA + V2.")
        return tuple(result)

    @lru_cache(maxsize=240000)
    def resolve_in_study(self, raw, aliases, scope=None):
        if any(s not in self.raw_labels for s in (raw, *aliases)):
            return None, None, "awaiting_mira", False, False, False
        return super().resolve_in_study(raw, aliases, scope)

    def apply(self, arms, studies, aliases):
        links, counts = self.links(arms, studies, aliases)
        # The compact release contains neither registry text nor a name
        # dictionary. Recover preferred labels locally. The kind of the
        # original preferred label, which controls eligibility, is pinned.
        candidates = links.select("display", ID, "raw_names").explode("raw_names", empty_as_null=True)
        choices = {}
        for tag, mid, raw in candidates.unique().iter_rows():
            kind = self.classes[tag]
            name = self.spelling.get(tag) or raw
            if kind == "named_intervention" and entity_kind(name) in ("biological_material", "control"):
                name = mid
            option = (name == mid, len(name), name)
            if tag not in choices or option < choices[tag]:
                choices[tag] = option
        links = links.with_columns(
            pl.col("display").replace_strict(self.classes).alias("entity_kind"),
            pl.col("display").replace_strict({k: v[-1] for k, v in choices.items()}),
            pl.lit(None, dtype=pl.Boolean).alias("mira_nct_agrees"),
        )
        return links, counts


def unquoted_terms(blob, names):
    """AACT removes quoting around simple identifiers. Keep both MIRA
    decisions and never override a nonempty, ambiguous or conflicting match.
    The original field stays in the raw registry and the protocol card.
    """
    quoted = [s for s in names if s and re.fullmatch(r'"[A-Za-z][A-Za-z0-9-]{2,45}"', s)]
    if not quoted:
        return {}
    resolver = Resolver(blob, [*quoted, *(s[1:-1] for s in quoted)])
    changes = {}
    for s in quoted:
        outer = resolver.resolve_in_study(s, ())
        inner = resolver.resolve_in_study(s[1:-1], ())
        if outer[2] == "unverified_description" and inner[0] and inner[2] == "legacy_internal":
            changes[s] = s[1:-1]
    resolver.resolve.cache_clear()
    resolver.resolve_in_study.cache_clear()
    return changes


def normalize_rows(blob, raw, studies, emit, quoted=None):
    arms, aliases = [pl.read_parquet(raw / (s + ".parquet")) for s in ("arms", "aliases")]
    if quoted:
        arms = arms.with_columns(pl.col("name").replace(quoted))
    all_names = pl.concat([x.select("nct_id", "name") for x in (arms, aliases)]).unique()
    resolver = Resolver(blob, all_names["name"].unique().drop_nulls().to_list())
    emit(f"MIRA + V2 · {len(resolver.raw_labels):,} написаний · ожидают проверки {len(resolver.pending):,}")
    links, counts = resolver.apply(arms, studies, aliases)
    pending = all_names.filter(pl.col("name").is_in(sorted(resolver.pending))).sort("nct_id", "name")
    resolver.resolve.cache_clear()
    resolver.resolve_in_study.cache_clear()
    return links, pending, counts["identity_routes"]["decisions"].get("awaiting_mira", 0)


def build(store, base, previous, folder, emit, auto, extend=False, local=False):
    from . import full_identity, normalizer
    emit("Сверяю веса, схему признаков и версию MIRA + V2")
    spec = modelpack.manifest(verify=True)
    if spec["pipeline"] != pipeline.pipeline_id():
        raise Problem("Версия кода анализа отличается от пакета моделей.")
    old = load(previous / "installed.json") if previous else {}
    installed = not extend and normalizer.state(store)["ready"]
    runtime = full_identity.signature(store) if installed else None
    revision = scoring.fingerprint([spec["files"]["encoder.json.gz"], digest(Path(__file__)), extend, runtime])
    compatible = (
        old.get("pipeline") == spec["pipeline"]
        and old.get("cohort") == spec["cohort"]
        and old.get("data_series") == live_registry.SERIES
        and old.get("overlay", {}).get("encoder") == revision
    )
    if compatible:
        pipeline.verify_input(previous, old)
    if local:
        overlay = old["overlay"]
        raw = store.home / "ct-live" / live_registry.ct.key(
            [overlay["adapter_sha256"], overlay["source_timestamp"], overlay["previous"]])
        if not raw.is_dir():
            raise Problem("Нормализатор установлен. Исходного среза нет на устройстве. Обнови ClinicalTrials.gov.")
        receipt = live_registry.verified(raw, overlay["adapter_sha256"])
        if receipt["sha256"] != old["archive"]:
            raise Problem("Выбранный срез не соответствует исходной базе.")
    else:
        raw, receipt = live_registry.sync(store, old, emit)
    if receipt["date"] < spec["score_date"]:
        raise Problem("Дата реестра предшествует пакету MIRA. Обновление отклонено.")
    if not local and compatible and old["archive"] == receipt["sha256"]:
        if not auto or len(old["models"]) == len(TITLES):
            return dict(unchanged=old["version"])
        shutil.copytree(previous, folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("installed.json"))
        return pipeline.parameters(old)
    emit("Нормализую новые протоколы и сверяю роли препаратов")
    day = date.fromisoformat(receipt["date"])
    studies = pl.read_parquet(raw / "studies.parquet")
    with gzip.open(modelpack.ROOT / "encoder.json.gz") as f:
        blob = json.load(f)
    quoted = unquoted_terms(blob, pl.read_parquet(raw / "arms.parquet", columns=["name"])["name"].unique())
    audit = {}
    if installed:
        # A recently acquired undated dictionary may only be used as of retrieval.
        acquired = max(s.get("date") or s["checked_at"][:10] for s in full_identity.dictionaries(store).values())
        if acquired > str(day):
            day = date.fromisoformat(acquired)
        links, audit = full_identity.normalize_registry(store, blob, raw, studies, day, emit, quoted)
        pending = pl.DataFrame(schema={"nct_id": pl.String, "name": pl.String})
        unresolved = 0
    elif extend:
        links, identity = pipeline.normalize(
            engine.paths(base), store.home / "mira-cache", raw, raw / "aliases.parquet", day, emit, quoted
        )
        if scoring.fingerprint(identity) != spec["identity"]:
            raise Problem("Словари локальной MIRA не соответствуют пакету V2.")
        pending = pl.DataFrame(schema={"nct_id": pl.String, "name": pl.String})
        unresolved = 0
    else:
        links, pending, unresolved = normalize_rows(blob, raw, studies, emit, quoted)
    chosen = molecular_programs(links)
    if not len(chosen):
        raise Problem("В реестре не найдены исследуемые молекулы V2.")
    if (
        compatible
        and len(chosen) < 0.90 * pl.scan_parquet(previous / "links.parquet").select(pl.len()).collect().item()
    ):
        raise Problem("Потеряно более 10% связей реестра. Активный рейтинг сохранён.")
    terms = set(blob["vocabulary"])
    categories = studies["conditions"].explode(empty_as_null=True).drop_nulls().unique()
    vocabulary = pl.DataFrame(
        {"category": sorted({v.strip().lower() for v in categories if token(v.strip().lower()) in terms})},
        schema={"category": pl.String},
    )
    if (old.get("data_series")==live_registry.SERIES and old.get("cohort")==spec["cohort"]
            and old.get("score_date","")<=str(day)):
        if not compatible:
            pipeline.verify_input(previous,old)
        maximum = pl.read_parquet(previous / "maximum.parquet")
        kinds = pl.read_parquet(previous / "categories.parquet")
    else:
        maximum = pl.DataFrame(
            blob["maximum"], orient="row", schema={ID: pl.String, "baseline_phase": pl.Float64}
        )
        kinds = pl.DataFrame(blob["categories"], orient="row", schema={ID: pl.String, "kind": pl.String})
    del blob
    joined = chosen.select(ID, "nct_id").join(studies, on="nct_id", validate="m:1")
    maximum = pl.concat([maximum, joined.group_by(ID).agg(phase_value().max().alias("baseline_phase"))])
    maximum = maximum.group_by(ID).agg(pl.col("baseline_phase").max()).sort(ID)
    _, known = scoring.classify(joined, vocabulary)
    kinds = pl.concat([kinds, *[f.with_columns(pl.lit(k).alias("kind")) for k, f in known.items()]]).unique()
    for name, frame in [
        ("maximum", maximum),
        ("links", chosen.sort(ID, "nct_id")),
        ("vocabulary", vocabulary),
        ("categories", kinds.sort(ID, "kind")),
    ]:
        frame.write_parquet(folder / (name + ".parquet"))
    shutil.copyfile(raw / "studies.parquet", folder / "studies.parquet")
    project(folder, raw, None, links, maximum, day, engine.paths(base), emit, pending=pending)
    overlay = {
        k: receipt[k]
        for k in (
            "series",
            "adapter_sha256",
            "source_timestamp",
            "previous",
            "date",
            "full_date",
            "records",
            "requested",
            "new",
            "removed",
            "silent_changes",
            "bytes",
        )
    }
    overlay.update(
        runtime=runtime, identity_audit=audit,
        references=full_identity.dictionaries(store) if installed else {},
        encoder=revision,
        encoder_date=spec["score_date"],
        extended=extend,
        presentation_corrections=len(quoted),
        pending=pending["name"].n_unique(),
        pending_studies=pending["nct_id"].n_unique(),
        pending_interventions=unresolved,
        warning="Прямой срез ClinicalTrials.gov. "
        + ("Полная локальная MIRA + V2. " if installed or extend else "Незнакомые MIRA написания ожидают проверки. ")
        + "Исправления без смены даты, статуса или спонсоров могут быть пропущены.",
    )
    return dict(
        models=[],
        features=spec["features"],
        pipeline=spec["pipeline"],
        cohort=spec["cohort"],
        identity=spec["identity"],
        archive=receipt["sha256"],
        score_date=str(day),
        ancestors=[*old.get("ancestors", []), old["version"]] if compatible else [],
        catalog_scope="all_roles",
        data_series=live_registry.SERIES,
        overlay=overlay,
    )

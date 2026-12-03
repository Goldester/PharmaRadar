"""Compile the inference encoder from a trusted local V2 run. Never export source rows."""

from datetime import date
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
import shutil
import sys

import polars as pl

from phase_rank.identity import Identities, normalize, segments, entity_kind
from pharmaradar import engine, pipeline, scoring, supplement
from pharmaradar.packages import digest
from pharmaradar.training import TITLES, load
from pharmaradar.portable import token


def compile_pack(home, out, direct=None):
    base = home / "engine"
    active = home / (home / "active").read_text().strip()
    meta = load(active / "installed.json")
    pipeline.verify_input(active, meta)
    p = engine.paths(base)
    day = date.fromisoformat(meta["score_date"])
    print("Reading validated identity generation", flush=True)
    ids = Identities(
        p["assets"] / "Mira/release-state",
        p["catalog"],
        p["historical"],
        assets=p["assets"],
        normalizer_version=2,
    )
    if scoring.fingerprint(ids.provenance) != meta["identity"]:
        raise ValueError("Identity generation changed")
    ids.prepare_registry_dates([day])
    ids.use_registry_date(day)
    raw = home / "ct-delta" / meta["overlay"]["cache_name"]
    from pharmaradar.ct_delta import verified

    source, _ = verified(raw, raw / "aliases.parquet", str(day))
    if source["sha256"] != meta["archive"]:
        raise ValueError("Wrong normalization source")
    labels = {
        name.lower()
        for f in ("arms", "aliases")
        for name in pl.read_parquet(raw / (f + ".parquet"), columns=["name"])["name"].unique()
        if name and name.strip()
    }
    new = labels - ids.typed.keys()
    extra = supplement.cached(home / "mira-cache", new, ids.provenance["receipt"]["engine"])
    if new != extra.keys():
        raise ValueError("Missing MIRA decisions")
    if direct:
        from pharmaradar import live_registry

        direct_meta = load(direct / (direct / "active").read_text().strip() / "installed.json")
        overlay = direct_meta["overlay"]
        stamp = source["source_timestamp"]
        if stamp != overlay["source_timestamp"]:
            raise ValueError("Registry timestamps differ")
        directory = (
            direct / "ct-live" / live_registry.ct.key([overlay["adapter_sha256"], stamp, overlay["previous"]])
        )
        if live_registry.verified(directory, overlay["adapter_sha256"])["sha256"] != direct_meta["archive"]:
            raise ValueError("Invalid direct registry snapshot")
        latest = {
            s.lower()
            for f in ("arms", "aliases")
            for s in pl.read_parquet(directory / (f + ".parquet"), columns=["name"])["name"].unique()
            if s and s.strip()
        }
        needed = latest - ids.typed.keys() - extra.keys()
        batch = supplement.cached(direct / "mira-cache", needed, ids.provenance["receipt"]["engine"])
        if batch.keys() != needed:
            raise ValueError("Missing direct-registry decisions")
        extra.update(batch)
    for name, parents in extra.items():
        ids.typed[name] = frozenset(ids.parent[c] for c in parents)
    ids.ambiguous.update(k for k, v in ids.typed.items() if len(v) > 1)
    ids.raw_labels.update({k: k for k in ids.typed})
    # Save V2's decisions, without registry strings, sponsor names, source
    # synonym lists, or any individual study. Registry references participate
    # in equality checks and UUID construction and must remain identifiers.
    used, bridge, rules, terms, classes = set(), {}, {}, {}, {}

    @lru_cache(None)
    def display(value):
        if not value:
            return None
        key = token(value.lower())
        classes[key] = entity_kind(value)
        return key

    def reference(ref):
        if ref and not re.fullmatch(r"[\w:.-]{1,90}", ref, re.ASCII):
            raise ValueError("Non-identifier reference")
        if ref in ids.bridge:
            bridge[ref] = ids.bridge[ref]
        return ref

    for i, label in enumerate(sorted(ids.typed)):
        if i % 25000 == 0:
            print("Encoding", i, "/", len(ids.typed), flush=True)
        typed = sorted(ids.typed[label])
        used.update(typed)
        ref = reference(ids.reference_at(label))
        norm = normalize(label)
        pieces = segments(norm)
        single = bool(pieces and ids.single_object(label, pieces))
        fallback = None
        if not typed:
            ident, name, method, scoped = ids.fallback_template(label)
            fallback = [ident, display(name), method, scoped]
        signature = token(label)
        if signature in terms:
            raise ValueError("Term hash collision")
        terms[signature] = [typed, ref, single, fallback]
        if ("", norm) in ids.registry_rules:
            target = ids.registry_rules["", norm]
            rule = None
            if target is not None:
                parent = ids.parent.get(target.ident) or ids.bridge.get(target.ref) or target.ident
                rule = [parent, display(ids.names.get(parent, target.display)), reference(target.ref)]
            rules[token(norm)] = rule
    names = {k: display(ids.names[k]) for k in sorted(used)}
    blob = dict(
        terms=terms,
        classes=classes,
        names=names,
        bridge=bridge,
        rules=rules,
        maximum=pl.read_parquet(active / "maximum.parquet").rows(),
        categories=pl.read_parquet(active / "categories.parquet").rows(),
        vocabulary=sorted(token(v) for v in pl.read_parquet(active / "vocabulary.parquet")["category"]),
    )
    print("Writing encoder", flush=True)
    out.mkdir(parents=True)
    raw_json = json.dumps(blob, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    (out / "encoder.json.gz").write_bytes(gzip.compress(raw_json, mtime=0))
    for key in TITLES:
        folder = base / "models" / key
        model, cbm = scoring.passport(folder, key, meta["cohort"])
        if digest(cbm) != model["model_sha256"] or model["features"] != meta["features"]:
            raise ValueError("Inconsistent model")
        dest = out / key
        dest.mkdir()
        for f in (cbm.name, "metrics.json", "model.json", "validated.json"):
            shutil.copyfile(folder / f, dest / f)
    shutil.copyfile(base / "results.json", out / "results.json")
    manifest = {
        k: meta[k] for k in ("identity", "cohort", "pipeline", "features", "score_date", "normalizer_version")
    }
    manifest.update(
        terms=len(terms),
        registry=source["source_timestamp"],
        files={p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob("*")) if p.is_file()},
    )
    (out / "manifest.json").write_bytes(json.dumps(manifest, ensure_ascii=False, indent=2).encode())
    print("Manifest", digest(out / "manifest.json"))


if __name__ == "__main__":
    compile_pack(*[Path(s).resolve() for s in sys.argv[1:]])

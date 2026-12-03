"""Derive dated therapeutic trial events using each quarter's own arm assignments."""
import argparse
from datetime import date
import json
import re
from pathlib import Path

from phase_rank.extract import DATE, NCT, RESULT, PACKAGE, sha, write_json
from phase_rank.features import AREAS, ID
from radar.evidence.stop_reasons import classify
from .targets import C, EVENT, HORIZONS, finish, horizon_end, save
import polars as pl

ACTIVE = ("NOT_YET_RECRUITING", "RECRUITING", "ACTIVE_NOT_RECRUITING", "ENROLLING_BY_INVITATION")
STOPPED = ("TERMINATED", "WITHDRAWN")
NEW = ("new_trial", "program_expansion", "new_lead_name", "new_therapy_area", "new_mesh_condition")
FOLLOWUP = ("trial_stopped", "stop_efficacy_text", "stop_safety_text", "results_posted")
THERAPY = ("TREATMENT", "PREVENTION")


_SAFETY = r"(?:safety|toxic(?:ity|ities)|adverse (?:events?|reactions?))"
_EFFICACY = r"(?:efficacy|effectiveness|futility)"
_NEGATED = r"(?:\bnon[- ]|\b(?:no|without|unrelated to|independent of|not (?:due|related|attributable|connected|linked|owing) to|not (?:a |the )?(?:result|consequence) of|not (?:involving|because of|in relation to))\s+(?:(?:any|a|the|new|known|identified|specific|observed|drug|product|study)[- ]+){0,4})"
_DENIALS = {k: re.compile(_NEGATED + v + r"\b", re.I)
            for k, v in (("safety", _SAFETY), ("efficacy", _EFFICACY))}


def clinical_reason_flags(reason):
    _, flags = classify(reason)
    return tuple(key in flags and not _DENIALS[key].search(reason or "") for key in ("efficacy", "safety"))


def norm_status():
    return C("overall_status").str.to_uppercase().str.replace_all(r"[, _-]+", "_").alias("status")


def categories(records, field, vocabulary=None):
    if field == "new_mesh_condition":
        return (records.select(ID, NCT, C("conditions").alias("category")).explode("category", empty_as_null=True)
                .with_columns(C("category").str.strip_chars().str.to_lowercase()).join(vocabulary, on="category", how="semi")
                .unique())
    if field == "new_lead_name":
        return (records.select(ID, NCT, C("leads").alias("category")).explode("category", empty_as_null=True)
                .with_columns(C("category").str.to_lowercase().str.replace_all(r"[^\p{L}\p{N}]+", " ")
                              .str.strip_chars()).filter(C("category").is_not_null() & (C("category") != ""))
                .unique())
    text = C("conditions").list.join(" | ").str.to_lowercase()
    return pl.concat([records.filter(text.str.contains(pattern)).select(ID, NCT, pl.lit(area).alias("category"))
                      for area, pattern in AREAS.items()])


def as_events(frame, date_col, day):
    return frame.select(ID, C(NCT).alias("event_nct"), C(date_col).alias("event_date"), pl.lit(day).alias("observed_on"))


def ledger(cache, dated, artifacts, vocabulary_dir):
    specs = json.loads((PACKAGE / "archives.json").read_bytes())
    receipt = json.loads((dated / "sources.json").read_bytes())
    if receipt["cohort_sha256"] != sha(artifacts / "cohort.json"):
        raise ValueError("Dated links and panel have different provenance")
    dates = [date.fromisoformat(spec["date"]) for spec in specs]
    voc_receipt = json.loads((vocabulary_dir / "condition_vocabulary.json").read_bytes())
    voc_file = vocabulary_dir / "condition_vocabulary.parquet"
    if voc_receipt["archive_sha256"] != specs[0]["sha256"] or sha(voc_file) != voc_receipt["terms_sha256"]:
        raise ValueError("Unexpected historical condition vocabulary")
    vocabulary = pl.read_parquet(voc_file)
    known = {kind: pl.DataFrame(schema={ID: pl.String, "category": pl.String}) for kind in NEW[2:]}
    baselines, statuses = {}, {}
    events = {kind: [] for kind in NEW if kind != "program_expansion"}
    ever_seen_nct = set()
    for i, (d, spec) in enumerate(zip(dates, specs)):
        stamp = d.strftime("%Y%m%d")
        path = dated / (stamp + ".parquet")
        raw = cache / "raw" / stamp
        spec_links = receipt["snapshots"][d.isoformat()]
        rec = json.loads((raw / "receipt.json").read_bytes())
        if (spec_links["archive_sha256"] != spec["sha256"] or sha(path) != spec_links["sha256"]
                or any(rec[k] != v for k, v in spec.items())
                or sha(raw / "studies.parquet") != rec["outputs"]["studies.parquet"]):
            raise ValueError(f"Corrupt event evidence on {d}")
        rawcols = [NCT, "overall_status", RESULT, "why_stopped", DATE]
        studies = (pl.read_parquet(raw / "studies.parquet", columns=rawcols)
                   .with_columns(norm_status(), C(RESULT).str.to_date(), C(DATE).str.to_date()))
        if studies.filter(C(DATE)>d).height:
            raise ValueError(f"Future registration on {d}")
        frame = (pl.read_parquet(path)
                 .filter(C("primary_purpose").str.to_uppercase().is_in(THERAPY))
                 .with_columns(norm_status(), C(DATE).str.to_date(), C(RESULT).str.to_date()))
        baseline = {"pairs": frame.select(ID, NCT, "status", RESULT)}
        if i:
            new = frame.filter((C(DATE) > dates[i-1]) & (C(DATE) <= d) & ~C(NCT).is_in(ever_seen_nct))
            events["new_trial"].append(as_events(new, DATE, d))
        for kind in NEW[2:]:
            data = categories(frame, kind, vocabulary)
            if i:
                new_witnesses = (new.filter(C("conditions").list.len() == 1) if kind == "new_mesh_condition" else new)
                fresh = (data.join(known[kind], on=[ID, "category"], how="anti")
                         .join(new_witnesses.select(ID, NCT, DATE), on=[ID, NCT]))
                events[kind].append(as_events(fresh, DATE, d))
            known[kind] = pl.concat([known[kind], data.select(ID, "category")]).unique()
            baseline[kind] = known[kind].select(ID).unique()
        baselines[d] = baseline
        stopped = studies.filter(C("status").is_in(STOPPED)).select("why_stopped").unique()
        reason_map = []
        for (reason,) in stopped.iter_rows():
            reason_map.append((reason, *clinical_reason_flags(reason)))
        reasons = pl.DataFrame(reason_map, schema={"why_stopped": pl.String, "efficacy": pl.Boolean,
                               "safety": pl.Boolean}, orient="row")
        statuses[d] = (studies.join(reasons, on="why_stopped", how="left", nulls_equal=True)
                       .select(NCT, "status", RESULT, "efficacy", "safety"))
        ever_seen_nct.update(studies[NCT])
    return dates, baselines, {k: pl.concat(v) for k, v in events.items()}, statuses


def followup(risk, statuses, day, dates):
    """Trace the exact baseline trials. Future additions have no effect on the risk set."""
    pack = {kind: {"hits": [], "missing": []} for kind in FOLLOWUP}
    stops = risk.filter(C("status").is_in(ACTIVE)).select(ID, NCT)
    pending = risk.filter(C(RESULT).is_null() | (C(RESULT) > day)).select(ID, NCT)
    seen_stop = pl.DataFrame(schema={ID: pl.String, NCT: pl.String})
    for d in dates:
        current = statuses[d]
        active = stops.join(seen_stop, on=[ID, NCT], how="anti")
        observed = active.join(current, on=NCT, how="left")
        lost = observed.filter(C("status").is_null()).select(ID)
        detected = observed.filter(C("status").is_in(STOPPED))
        seen_stop = pl.concat([seen_stop, detected.select(ID, NCT)]).unique()
        for kind in FOLLOWUP[:-1]:
            reason = {"stop_safety_text": "safety", "stop_efficacy_text": "efficacy"}.get(kind)
            hits = detected if reason is None else detected.filter(C(reason))
            missing = lost if reason is None else pl.concat([lost, detected.filter(~C(reason).fill_null(False)).select(ID)])
            pack[kind]["hits"].append(as_events(hits.with_columns(pl.lit(d).alias("first_seen")), "first_seen", d))
            pack[kind]["missing"].append(missing.with_columns(pl.lit(d).alias("observed_on")))
        obs = pending.join(current, on=NCT, how="left")
        result_hits = obs.filter((C(RESULT)>day) & (C(RESULT)<=d))
        result_unknown = obs.filter(C("status").is_null() | (C(RESULT)<=day))
        pack["results_posted"]["hits"].append(as_events(result_hits, RESULT, d))
        pack["results_posted"]["missing"].append(result_unknown.select(ID).with_columns(pl.lit(d).alias("observed_on")))
        pending = pending.join(result_hits.select(ID, NCT), on=[ID, NCT], how="anti")
    return {kind: {k: pl.concat(v) if v else pl.DataFrame(schema={ID: pl.String, **(
                EVENT if k == "hits" else {"observed_on": pl.Date})}) for k, v in s.items()} for kind, s in pack.items()}


def build(cache, dated, artifacts, out, months=HORIZONS):
    dates, baselines, events, statuses = ledger(cache, dated, artifacts, out)
    cohort = json.loads((artifacts / "cohort.json").read_bytes())
    if sha(artifacts / "panel.parquet") != cohort["panel_sha256"]:
        raise ValueError("Panel checksum mismatch")
    panel = pl.read_parquet(artifacts / "panel.parquet", columns=[ID, "as_of"])
    out.mkdir(parents=True, exist_ok=True)
    pieces = {(name, m): [] for name in (*NEW, *FOLLOWUP) for m in months}
    empty = pl.DataFrame(schema={ID: pl.String})
    for d in dates:
        block = panel.filter(C("as_of") == d)
        baseline = baselines[d]
        risk = baseline["pairs"]
        future = [date_ for date_ in dates if d < date_ <= horizon_end(d, max(months))]
        outcomes = followup(risk, statuses, d, future)
        for name in (*NEW, *FOLLOWUP):
            if name in NEW[2:]:
                ids = baseline[name]
            elif name == "results_posted":
                ids = risk.filter(C(RESULT).is_null() | (C(RESULT) > d)).select(ID)
            elif name in FOLLOWUP:
                ids = risk.filter(C("status").is_in(ACTIVE)).select(ID)
            else:
                ids = risk.select(ID)
            selected = block.join(ids.unique().with_columns(pl.lit(True).alias("risk")), on=ID, how="left")
            for m in months:
                end = horizon_end(d, m)
                if name in NEW:
                    ledger_ = events["new_trial" if name == "program_expansion" else name]
                    hits = ledger_.filter((C("event_date") > d) & (C("observed_on") <= end))
                    missing = empty
                else:
                    hits = outcomes[name]["hits"].filter(C("observed_on") <= end)
                    missing = outcomes[name]["missing"].filter(C("observed_on") <= end)
                pieces[name, m].append(finish(selected, C("risk").fill_null(False), hits, missing,
                                              end, dates, 2 if name == "program_expansion" else 1))
        print("Registry landmark", d, flush=True)
    report = []
    for (name, m), blocks in pieces.items():
        report.append(save(pl.concat(blocks).sort("as_of", ID), name, m, out))
    write_json(out / "registry_counts.json", report)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("cache", "dated", "out"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--artifacts", type=Path, default=PACKAGE / "artifacts")
    build(**vars(p.parse_args()))

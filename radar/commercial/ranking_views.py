"""Read-only dated ranking views and exact-ID rank movements for the Desktop.

Published snapshots and historical walk-forward validation are different series.
No implicit rescoring, model fitting, or interpolation of missing dates.
"""
import csv
from datetime import date
import hashlib
import io
import json
import math
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "phase_rank" / "artifacts"
INDEX_SCHEMA = "pharmaradar.ranking_index.v1"
FIELDS = {"rank", "as_of", "molecule_id", "display", "baseline_phase",
          "trials", "days_since_last_post", "score"}


def _day(value):
    if not isinstance(value, str):
        raise ValueError("Expected ISO date YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected ISO date YYYY-MM-DD")
    return parsed


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _limit(limit):
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("Top size must be a positive integer")
    return limit


def _snapshot(path, receipt):
    raw = Path(path).read_bytes()
    if receipt.get("sha256") != _sha(raw):
        raise ValueError(f"Ranking checksum mismatch: {path}")
    declared_date = _day(receipt.get("as_of"))
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    if not reader.fieldnames or not FIELDS.issubset(reader.fieldnames):
        raise ValueError("Unsupported ranking CSV schema")
    rows, seen = [], set()
    previous_score = math.inf
    for number, row in enumerate(reader, 1):
        molecule_id = row["molecule_id"]
        name = row["display"]
        if int(row["rank"]) != number or not molecule_id.strip() or molecule_id in seen or not name.strip():
            raise ValueError("Ranking requires consecutive ranks, unique molecule IDs and names")
        if _day(row["as_of"]) != declared_date:
            raise ValueError("Mixed dates or receipt date mismatch")
        score = float(row["score"])
        phase = float(row["baseline_phase"])
        trials, days = int(row["trials"]), int(row["days_since_last_post"])
        if (not math.isfinite(score) or not 0 <= score <= 1 or score > previous_score
                or not math.isfinite(phase) or not 0 <= phase <= 4 or min(trials, days) < 0):
            raise ValueError("Invalid ranking score, phase, counts or score order")
        rows.append({"rank": number, "molecule_id": molecule_id, "display": name,
                     "score": score, "baseline_phase": phase, "trials": trials,
                     "days_since_last_post": days})
        seen.add(molecule_id)
        previous_score = score
    if not rows:
        raise ValueError("Empty ranking snapshot")
    return {"as_of": declared_date.isoformat(), "sha256": receipt["sha256"],
            "source": str(path), "model_sha256": receipt.get("model_sha256"),
            "rows": rows, "by_id": {row["molecule_id"]: row for row in rows}}


def published_index(artifacts=ARTIFACTS):
    """The checked-in published ranking, not a live ranking."""
    artifacts = Path(artifacts)
    info = json.loads((artifacts / "model.json").read_text(encoding="utf-8"))
    verification = json.loads((artifacts / "verification.json").read_text(encoding="utf-8"))
    if _file_digest(artifacts / "molecule_phase_24m.cbm") != info["model_sha256"]:
        raise ValueError("Published model checksum mismatch")
    receipt = {"as_of": info["score_date"], "sha256": verification["ranking_replay_sha256"],
               "model_sha256": info["model_sha256"], "file": "latest_ranking.csv"}
    return {"schema": INDEX_SCHEMA, "series_kind": "published",
            "series_id": "catboost-phase-transition-v1",
            "identity_namespace": "published-phase-rank-catalog",
            "snapshots": [receipt]}, artifacts


def load_series(index_path=None, *, artifacts=ARTIFACTS):
    if index_path is None:
        index, directory = published_index(artifacts)
    else:
        path = Path(index_path)
        index = json.loads(path.read_text(encoding="utf-8"))
        directory = path.parent
    if (index.get("schema") != INDEX_SCHEMA or index.get("series_kind") not in
            {"published", "walk_forward_validation"} or
            not isinstance(index.get("series_id"), str) or not index["series_id"].strip() or
            not isinstance(index.get("identity_namespace"), str) or not index["identity_namespace"].strip()):
        raise ValueError("Invalid dated ranking index")
    receipts = index.get("snapshots")
    if not isinstance(receipts, list) or not receipts:
        raise ValueError("No dated ranking snapshots")
    snapshots, seen = [], set()
    for item in receipts:
        if not isinstance(item, dict):
            raise ValueError("Invalid ranking receipt")
        name = item.get("file")
        if not isinstance(name, str) or Path(name).name != name or not name.endswith(".csv"):
            raise ValueError("Ranking file must be a local CSV basename")
        if not re.fullmatch(r"[0-9a-f]{64}", str(item.get("sha256", ""))):
            raise ValueError("Ranking receipt requires a SHA-256")
        if index["series_kind"] == "published" and not re.fullmatch(
                r"[0-9a-f]{64}", str(item.get("model_sha256", ""))):
            raise ValueError("Published snapshot requires a model SHA-256")
        snapshot = _snapshot(directory / name, item)
        if snapshot["as_of"] in seen:
            raise ValueError("Duplicate ranking snapshot date")
        seen.add(snapshot["as_of"])
        snapshots.append(snapshot)
    return {"series_kind": index["series_kind"], "series_id": index["series_id"],
            "identity_namespace": index["identity_namespace"],
            "index_provenance": index.get("provenance"),
            "snapshots": sorted(snapshots, key=lambda x: x["as_of"])}


def _meta(series):
    return {k: series[k] for k in ("series_kind", "series_id", "identity_namespace", "index_provenance")}


def _receipt(snapshot):
    return {k: snapshot[k] for k in ("as_of", "sha256", "source", "model_sha256")}


def ranking_view(series, limit=10, *, requested_date=None):
    """Select the last available observation at/before the requested date."""
    limit = _limit(limit)
    requested = _day(requested_date) if requested_date else date.today()
    snapshots = series["snapshots"]
    candidates = [s for s in snapshots if _day(s["as_of"]) <= requested]
    snapshot = candidates[-1] if candidates else None
    result = {"schema": "pharmaradar.ranking_view.v1", **_meta(series),
              "requested_date": requested.isoformat(),
              "available_dates": [s["as_of"] for s in snapshots], "requested_top": limit,
              "score_interpretation": "Clinical phase-transition ranking score, not calibrated probability.",
              "live_refresh_performed": False}
    if snapshot is None:
        return {**result, "status": "no_snapshot_at_or_before_date", "snapshot": None,
                "age_days": None, "total_ranked": None, "rows": []}
    age = (requested - _day(snapshot["as_of"])).days
    return {**result, "status": "exact_date" if age == 0 else "earlier_snapshot",
            "snapshot": _receipt(snapshot), "age_days": age,
            "total_ranked": len(snapshot["rows"]), "rows": snapshot["rows"][:limit],
            "requested_top_exceeds_population": limit > len(snapshot["rows"])}


def rank_history(series, start_date, end_date, limit=10):
    """Compare exact IDs on observed dates; never invent missing ranks.

    Select the union of top-N at every available date in the requested period.
    Endpoint rank differences are positive for improvement, negative for decline.
    """
    limit = _limit(limit)
    start, end = _day(start_date), _day(end_date)
    if end < start:
        raise ValueError("End date precedes start date")
    snapshots = [s for s in series["snapshots"] if start <= _day(s["as_of"]) <= end]
    result = {"schema": "pharmaradar.rank_history.v1", **_meta(series),
              "requested_start": start.isoformat(), "requested_end": end.isoformat(),
              "requested_top": limit, "available_dates": [s["as_of"] for s in series["snapshots"]],
              "observed_dates": [_receipt(s) for s in snapshots],
              "comparison_basis": "Exact molecule_id only; no guessed cross-version identity merges.",
              "warning": ("Walk-forward validation folds use different fitted models; movements mix score/model/population changes."
                          if series["series_kind"] == "walk_forward_validation"
                          else "Published scores may reflect population, model or identity changes; no causal inference.")}
    if len(snapshots) < 2:
        return {**result, "status": "insufficient_observed_dates", "movements": [],
                "model_changed": None}
    first, last = snapshots[0], snapshots[-1]
    ids = {row["molecule_id"] for s in snapshots for row in s["rows"][:limit]}
    movements = []
    for molecule_id in ids:
        trajectory = []
        for s in snapshots:
            row = s["by_id"].get(molecule_id)
            trajectory.append({"as_of": s["as_of"], "rank": row["rank"] if row else None,
                               "score": row["score"] if row else None,
                               "in_top": row["rank"] <= limit if row else None,
                               "display": row["display"] if row else None})
        a, b = first["by_id"].get(molecule_id), last["by_id"].get(molecule_id)
        old, new = a["rank"] if a else None, b["rank"] if b else None
        delta = old - new if old is not None and new is not None else None
        if old is None or new is None:
            movement = "not_observed_at_endpoint"
        elif old > limit and new <= limit:
            movement = "entered_top"
        elif old <= limit and new > limit:
            movement = "exited_top"
        else:
            movement = "up" if delta > 0 else "down" if delta < 0 else "unchanged"
        display = next(p["display"] for p in reversed(trajectory) if p["display"] is not None)
        movements.append({"molecule_id": molecule_id, "display": display,
                          "start_rank": old, "end_rank": new, "rank_delta": delta,
                          "movement": movement, "trajectory": trajectory})
    movements.sort(key=lambda r: (r["end_rank"] is None, r["end_rank"] or 0,
                                  r["start_rank"] is None, r["start_rank"] or 0, r["molecule_id"]))
    hashes = [s["model_sha256"] for s in snapshots]
    return {**result, "status": "observed_comparison", "movements": movements,
            "model_changed": len(set(hashes)) > 1 if all(hashes) else None,
            "actual_start": first["as_of"], "actual_end": last["as_of"]}

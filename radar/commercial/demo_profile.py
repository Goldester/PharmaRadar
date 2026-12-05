"""Explicitly isolated synthetic demo profile import."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from .cohort_evidence import SCHEMA


def import_demo_profile(home, fixture_path=None, *, live_home=None):
    """Create a fresh, separate demo home and import synthetic evidence once."""
    home = Path(home).expanduser().resolve()
    live = live_home if live_home is not None else os.environ.get("PHARMARADAR_HOME")
    if "demo" not in home.name.casefold():
        raise ValueError("Demo profile directory name must contain 'demo'.")
    if live and home == Path(live).expanduser().resolve():
        raise ValueError("Refusing to write demo data into PHARMARADAR_HOME.")
    marker = home / ".pharmaradar-demo-profile"
    target = home / "cache" / "cohort_evidence.json"
    if marker.exists() or target.exists() or (home.exists() and any(home.iterdir())):
        raise FileExistsError("Demo home must be new and empty; existing profiles are never overwritten.")
    fixture = Path(fixture_path) if fixture_path else (
        Path(__file__).resolve().parents[2] / "examples" / "demo_cohort_evidence.json"
    )
    data = json.loads(fixture.read_text(encoding="utf-8"))
    records = data.get("records")
    if data.get("schema") != SCHEMA or data.get("demo_only") is not True or not isinstance(records, list) or not records:
        raise ValueError("Fixture must be a nonempty demo-only cohort evidence bundle.")
    if any(not isinstance(row, dict) or row.get("provenance") != "synthetic_demo"
           or row.get("test_fixture") is not True for row in records):
        raise ValueError("Every demo record must be explicitly marked synthetic_demo and test_fixture.")
    home.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({
        "schema": "pharmaradar.demo_profile.v1",
        "demo_only": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({
        "schema": SCHEMA, "demo_only": True, "records": records,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "imported", "profile": str(home), "marker": str(marker),
            "cohort_evidence": str(target), "records": len(records),
            "warning": "Synthetic values are visible only when the app is launched with this demo home."}

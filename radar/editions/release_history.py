"""Select and import publicly displayed ClinicalTrials.gov Record History versions for an issue."""

import argparse
from collections import Counter
import gzip
import hashlib
from html import unescape
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
MONTH = ROOT / "data/monthly/2026-10-26_2026-11-26"
SOURCE = ROOT / "data/evidence/ctgov_history_2026-11-10"
START, END = "2026-10-26", "2026-11-10"
FULL_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
SALT = "pharmaradar-20261110-unseen-updates-v1|"
HISTORICAL_MODULES = {
    "identificationModule", "statusModule", "armsInterventionsModule", "conditionsModule",
    "sponsorCollaboratorsModule", "designModule", "outcomesModule", "eligibilityModule", "descriptionModule",
}


def load_json(path):
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            return json.load(stream)
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())


def posted_date(status, field):
    return status.get(field + "DateStruct", {}).get("date") or ""


def version_available(study, cutoff):
    status = study["protocolSection"]["statusModule"]
    last = posted_date(status, "lastUpdatePost")
    dates = [posted_date(status, x) for x in ("studyFirstPost", "resultsFirstPost", "lastUpdatePost")]
    return bool(last and all(FULL_DATE.fullmatch(d) and d <= cutoff for d in dates if d))


def needed_version(protocol, versions, cutoff):
    """An archive fills a missing dated record; a usable native copy takes precedence."""
    nct = protocol['identificationModule']['nctId']
    if nct in versions and not version_available({'protocolSection': protocol}, cutoff):
        return versions[nct]
    return None


def archive_overrides(studies, versions, cutoff):
    return {nct: entry for nct, (protocol, _, _) in studies.items()
            if (entry := needed_version(protocol, versions, cutoff)) is not None}


def matches_monthly_scope(protocol):
    design = protocol.get("designModule", {})
    phases = set(design.get("phases", []))
    kinds = {i.get("type") for i in protocol.get("armsInterventionsModule", {}).get("interventions", [])}
    return (design.get("studyType") == "INTERVENTIONAL" and
            ((bool({"PHASE1", "PHASE2"} & phases) and bool({"DRUG", "BIOLOGICAL", "GENETIC"} & kinds)) or
             ("EARLY_PHASE1" in phases and bool({"DRUG", "BIOLOGICAL"} & kinds))))


def valid_for_issue(record, archive_cutoff, cutoff):
    if not (record.get("status") == "available" and record["posted"] <= cutoff):
        return False
    if cutoff <= archive_cutoff:
        return True
    later = [version for version in record.get("checked_versions", []) if version["version"] > record["version"]]
    return (any(version["version"] == record["version"] + 1 and version["posted"] > cutoff for version in later)
            and all(version["posted"] > cutoff for version in later))


def confirmed_archive(directory, metadata, cutoff):
    archive_cutoff = metadata["cutoff"]
    if directory.name != "ctgov_history_" + archive_cutoff:
        raise ValueError("Incorrect clinical history manifest date")
    audit = {r["nct"]: r for r in metadata["records"] if r["status"] == "available"}
    chosen = {nct for nct, row in audit.items() if valid_for_issue(row, archive_cutoff, cutoff)}
    if not chosen and cutoff != archive_cutoff:
        return {}
    version_file = metadata.get("version_file", "versions.json.gz")
    raw = gzip.decompress((directory / version_file).read_bytes())
    if hashlib.sha256(raw).hexdigest() != metadata["extract_sha256"]:
        raise ValueError("ClinicalTrials.gov version archive failed integrity check")
    results = {}
    for row in json.loads(raw):
        nct = row["nct"]
        info = audit[nct]
        study = row["study"]
        if (nct in results or nct != study["protocolSection"]["identificationModule"]["nctId"] or
                row["version"] != info["version"] or not version_available(study, archive_cutoff) or
                info["posted"] != posted_date(study["protocolSection"]["statusModule"], "lastUpdatePost")):
            raise ValueError("Inconsistent archived study version: " + nct)
        results[nct] = {**info, "study": study, "file": f"{directory.name}/{version_file}"}
    if results.keys() != audit.keys():
        raise ValueError("Missing clinical study in version archive")
    return {nct: results[nct] for nct in chosen if version_available(results[nct]["study"], cutoff)}


def load_issue_versions(snapshot, cutoff):
    evidence = snapshot.parent.parent / "evidence"
    exact = evidence / ("ctgov_history_" + cutoff)
    if (exact / "manifest.json").is_file():
        return confirmed_archive(exact, load_json(exact / "manifest.json"), cutoff)
    archives = sorted(evidence.glob("ctgov_history_*/manifest.json"))
    if not archives:
        return {}
    span = load_json(snapshot / "manifest.json")["window"]
    if not span["from"] <= cutoff <= span["through"]:
        return {}
    result = {}
    for manifest in archives:
        anchor = manifest.parent.name.removeprefix("ctgov_history_")
        if not span["from"] <= anchor <= span["through"]:
            continue
        entries = confirmed_archive(manifest.parent, load_json(manifest), cutoff)
        for nct, entry in entries.items():
            if nct in result and entry["version"] != result[nct]["version"]:
                raise ValueError("Conflicting historical versions at cutoff: " + nct)
            result[nct] = entry
    return result


def requests_for_release(snapshot=MONTH, *, full=False, start=START, cutoff=END):
    from datetime import date
    left, right = date.fromisoformat(start), date.fromisoformat(cutoff)
    if left.isoformat() != start or right.isoformat() != cutoff or left > right:
        raise ValueError("Invalid version acquisition dates")
    scope = load_json(snapshot / "manifest.json")["window"]
    if not scope["from"] <= start <= cutoff <= scope["through"]:
        raise ValueError("Version acquisition interval is outside the source query")
    observed, invisible, seen = [], [], set()
    for filename in ("clinicaltrials.json.gz", "clinicaltrials_additional.json.gz"):
        if filename == "clinicaltrials_additional.json.gz" and not (snapshot / filename).is_file():
            continue
        for study in load_json(snapshot / filename)["studies"]:
            p = study["protocolSection"]
            nct = p["identificationModule"]["nctId"]
            if nct in seen:
                continue
            seen.add(nct)
            status = p["statusModule"]
            first, results, last = (posted_date(status, field) for field in
                                    ("studyFirstPost", "resultsFirstPost", "lastUpdatePost"))
            if not first or first > cutoff or not last or last <= cutoff:
                continue
            if any(start <= x <= cutoff for x in (first, results)):
                observed.append(nct)
            else:
                invisible.append(nct)
    invisible.sort(key=lambda x: hashlib.sha256((SALT + x).encode()).digest())
    return {"start": start, "cutoff": cutoff, "observed_event": sorted(observed),
            "late_updated_pool": len(invisible), "sampling_salt": SALT,
            "late_updated_audit": invisible[:80],
            **({"late_updated_remaining": invisible[80:]} if full else {})}


def study_for_analysis(study):
    # The browser serves HTML entities in strings. Decode for the same input representation as API v2.
    def decode(node):
        if isinstance(node, str):
            return unescape(node)
        if isinstance(node, list):
            return [decode(v) for v in node]
        if isinstance(node, dict):
            return {k: decode(v) for k, v in node.items()}
        return node

    protocol = study["protocolSection"]
    p = {k: v for k, v in protocol.items() if k in HISTORICAL_MODULES}
    # Preserve site geography without redistributing site contacts.
    if "contactsLocationsModule" in protocol:
        p["contactsLocationsModule"] = {"locations": [
            {key: site[key] for key in ("country", "status") if key in site}
            for site in protocol["contactsLocationsModule"].get("locations", [])
        ]}
    return decode({"protocolSection": p, **{k: study[k] for k in ("resultsSection", "hasResults") if k in study}})


def import_archive(captures, requests, destination=SOURCE):
    records, audit = [], []
    for group in ("observed_event", "late_updated_audit", "late_updated_remaining"):
        for nct in requests.get(group, []):
            path = captures / (nct + ".json")
            if not path.is_file():
                raise ValueError(f"Incomplete {group} acquisition: {nct}")
            raw = load_json(path)
            if raw["nct"] != nct or raw["cutoff"] != requests["cutoff"]:
                raise ValueError(f"Capture identity mismatch for {nct}")
            meta = {k: v for k, v in raw.items() if k != "version_payload"}
            meta["sampling_group"] = group
            if meta["status"] == "available":
                source_text = raw["version_payload"]
                meta["response_sha256"] = hashlib.sha256(source_text.encode("utf-8")).hexdigest()
                version = json.loads(source_text)
                study = study_for_analysis(version["study"])
                proto = study["protocolSection"]
                posted = posted_date(proto["statusModule"], "lastUpdatePost")
                if (version["studyVersion"] + 1 != meta["version"] or proto["identificationModule"]["nctId"] != nct
                        or not FULL_DATE.fullmatch(posted) or posted != meta["posted"] or posted > requests["cutoff"]):
                    raise ValueError(f"Unconfirmed public version for {nct}")
                if posted < posted_date(proto["statusModule"], "studyFirstPost"):
                    raise ValueError(f"Conflicting public dates in {nct}")
                records.append({"nct": nct, "version": meta["version"], "study": study})
            audit.append(meta)
    payload = (json.dumps(records, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    destination.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(payload).hexdigest()
    version_file = "versions-" + digest[:16] + ".json.gz" if "late_updated_remaining" in requests else "versions.json.gz"
    (destination / version_file).write_bytes(gzip.compress(payload, mtime=0))
    manifest = {"start": requests["start"], "cutoff": requests["cutoff"],
                "selection": requests, "count_by_status": dict(Counter(row["status"] for row in audit)),
                "version_file": version_file, "extract_sha256": digest, "records": audit}
    active = destination / "manifest.json"
    if "late_updated_remaining" in requests and active.is_file():
        previous = load_json(active)
        if "late_updated_remaining" not in previous["selection"]:
            pilot = destination / "manifest-pilot.json"
            if pilot.exists() and load_json(pilot) != previous:
                raise ValueError("The initial pilot manifest has already been archived with different records")
            if not pilot.exists():
                pilot.write_bytes(active.read_bytes())
    save_json(destination / "manifest.pending.json", manifest)
    (destination / "manifest.pending.json").replace(active)
    return manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot", type=Path, default=MONTH)
    ap.add_argument("--start")
    ap.add_argument("--cutoff")
    ap.add_argument("--requests", type=Path, help="Write the frozen candidate list for browser acquisition")
    ap.add_argument("--import-captures", type=Path, help="Directory produced by capture_history.cjs")
    ap.add_argument("--full", action="store_true", help="Include all potentially overwritten updates in the monthly NCT universe")
    args = ap.parse_args()
    span = load_json(args.snapshot / "manifest.json")["window"]
    cutoff = args.cutoff or (END if args.snapshot.resolve() == MONTH else span["through"])
    items = requests_for_release(args.snapshot, full=args.full, start=args.start or span["from"], cutoff=cutoff)
    if args.requests:
        save_json(args.requests, items)
    if args.import_captures:
        target = args.snapshot.parent.parent / "evidence" / ("ctgov_history_" + cutoff)
        print(import_archive(args.import_captures, items, target)["count_by_status"])
    if not (args.requests or args.import_captures):
        ap.error("Choose --requests or --import-captures")


if __name__ == "__main__":
    main()

"""Build a branch-derived data-free ZIP, unpack, launch through README, test shipped UI.

Linux/macOS acceptance runner. Run npm ci && npm run build in web first.
No fixture or test profile is included in the ZIP; synthetic data is generated
only after extraction in a separate temporary profile.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
from urllib.request import urlopen

from export_workspace import stage

ROOT = Path(__file__).resolve().parents[1]


def hashes(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def run(out, tracked=False, live=False, names=(), full=False):
    if sys.version_info[:2] != (3, 12) or os.name != "posix":
        raise RuntimeError("Use Python 3.12 on Linux/macOS for this ZIP acceptance runner.")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    built = hashes(ROOT / "web" / "dist")
    if not built:
        raise RuntimeError("Missing fresh client build.")
    if tracked:
        if hashes(ROOT / "pharmaradar" / "static") != built:
            raise RuntimeError("Tracked static assets differ from the fresh build.")
        archive = out / "PharmaRadar-B.zip"
        subprocess.run(["git","archive","--format=zip","--output="+str(archive),"HEAD"],
                       cwd=ROOT,check=True)
    else:
        candidate = out / "candidate"
        stage(candidate)
        if built != hashes(candidate / "pharmaradar" / "static"):
            raise RuntimeError("Packaged assets differ from the fresh build.")
        archive = Path(shutil.make_archive(str(out / "PharmaRadar-B"), "zip", candidate))
    extracted = out / "unpacked"
    shutil.unpack_archive(archive, extracted)
    if hashes(extracted / "pharmaradar" / "static") != built or (extracted / "web" / "dist").exists():
        raise RuntimeError("ZIP static payload mismatch or unexpected fallback client.")
    print("ZIP:", archive, flush=True)
    print("ZIP SHA256:", hashlib.sha256(archive.read_bytes()).hexdigest(), flush=True)
    tracked_assets = hashes(ROOT / "pharmaradar" / "static")
    receipt = {"zip_sha256":hashlib.sha256(archive.read_bytes()).hexdigest(),
               "assets":built, "tracked_static_matches_build":tracked_assets == built,
               "archive_mode":"tracked_git_archive" if tracked else "data_free_export",
               "readme_launch":"not_run","python_tests":"not_run","browser":"not_run","live":"not_run"}
    report = out / "receipt.json"

    def save():
        report.write_text(json.dumps(receipt, indent=2), encoding="utf8")

    save()
    env = os.environ.copy()
    for key in ("PHARMARADAR_ENGINE","PHARMARADAR_PACKAGES","OPENFDA_API_KEY","PYTHONPATH","PHARMARADAR_HOME"):
        env.pop(key,None)
    env["PHARMARADAR_HOME"] = str(out / "clean-profile")
    env["PYTHONUTF8"] = "1"
    log = out / "launch.log"
    with log.open("wb") as stream:
        proc = subprocess.Popen(["sh","start.sh","--no-browser"], cwd=extracted, env=env,
                                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            deadline = time.monotonic()+900
            site = None
            while time.monotonic()<deadline and proc.poll() is None:
                text = log.read_text(encoding="utf8",errors="replace")
                match = re.search(r"^PharmaRadar (http://127\.0\.0\.1:\d+)",text,re.M)
                if match:
                    try:
                        with urlopen(match.group(1)+"/api/v1/status",timeout=2) as response:
                            status=json.load(response)
                        site=match.group(1)
                        break
                    except OSError:
                        pass
                time.sleep(.5)
            if not site:
                raise RuntimeError("README launch failed; inspect launch.log")
            if status["active"] is not None or status["molecules"] or status["studies"]:
                raise RuntimeError("Expected an empty profile before any fixtures.")
            with urlopen(site,timeout=10) as response:
                if response.read() != (extracted/"pharmaradar/static/index.html").read_bytes():
                    raise RuntimeError("Ordinary launch did not serve packaged index.")
            receipt["readme_launch"]="passed"
            save()
            print("README clean-profile launch passed:",site,flush=True)
            env.update(PHARMARADAR_RELEASE_ROOT=str(extracted),
                       PHARMARADAR_ZIP_URL=site,
                       PHARMARADAR_PYTHON=str(extracted/".venv/bin/python"))
            python_result=subprocess.run([env["PHARMARADAR_PYTHON"],"-m","unittest","discover","-s","workspace_tests","-p","test_b_*.py","-v"],cwd=extracted,env=env)
            receipt["python_tests"]="passed" if python_result.returncode==0 else "failed"
            save()
            if python_result.returncode:
                raise SystemExit(python_result.returncode)
            if full:
                suite=subprocess.run([env["PHARMARADAR_PYTHON"],"-m","unittest","discover","-s","workspace_tests","-v"],cwd=extracted,env=env)
                receipt["full_workspace"]="passed" if suite.returncode==0 else "failed"
                save()
                if suite.returncode: raise SystemExit(suite.returncode)
            # Browser runner stays outside ZIP; application never invokes Node.
            result=subprocess.run(["npm","run","e2e","--","tests/b-card-e2e.spec.ts"],
                                  cwd=ROOT/"web",env=env)
            receipt["browser"]="passed" if result.returncode==0 else "failed"
            save()
            if result.returncode:
                raise SystemExit(result.returncode)
            if live:
                # Separate opt-in phase on the actual clean README process.
                # Raw dossier files stay on the ephemeral runner, not in artifacts.
                live_out=out/"live-local"
                subprocess.run([str(extracted/".venv/bin/python"),str(ROOT/"tools/b_live_acceptance.py"),
                                site,str(live_out),"--live","--timeout","420",*[arg for name in names for arg in ("--name",name)]],cwd=extracted,env=env,check=True)
                report_data=json.loads((live_out/"report.json").read_text(encoding="utf8"))
                items=report_data["items"]
                receipt["live"]="xlsx_parity_passed" if len(items)==(len(names) if names else 2) and all(i.get("status")=="done" and i.get("xlsx_rows",0)>0 and not i.get("error") for i in items) else "incomplete"
                receipt["live_summary"]=[{k:i.get(k) for k in ("query","job_id","status","identity_status","xlsx_rows","first_blocker","error")} for i in items]
                save()
                for item in report_data["items"]:
                    summary={k:item.get(k) for k in ("query","job_id","status","dossier_status","identity_status","clinical_search_terms","first_blocker","indications","access_status","cohort_index","xlsx_rows","error")}
                    print("LIVE_ACCEPTANCE "+json.dumps(summary,ensure_ascii=False,allow_nan=False),flush=True)
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid,signal.SIGTERM)
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGKILL)
                    proc.wait()


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    parser.add_argument("--tracked",action="store_true",help="Verify git archive HEAD, not a rebuilt export")
    parser.add_argument("--live",action="store_true",help="After synthetic checks, opt in to live public source queries")
    parser.add_argument("--name",action="append",default=[])
    parser.add_argument("--full",action="store_true")
    args=parser.parse_args()
    run(args.out,args.tracked,args.live,args.name,args.full)

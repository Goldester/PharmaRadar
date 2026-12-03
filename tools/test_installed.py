"""Run outside the private checkout against a wheel installation. No remote requests."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import hashlib


def exercise(python, home, backup):
    env = os.environ.copy()
    for k in ["PHARMARADAR_ENGINE", "PHARMARADAR_PACKAGES", "OPENFDA_API_KEY", "PYTHONPATH"]:
        env.pop(k, None)
    env["PHARMARADAR_HOME"] = str(home)
    env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen(
        [str(python), "-I", "-m", "pharmaradar", "--no-browser"],
        cwd=home,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf8",
    )
    try:
        line = proc.stdout.readline().strip()
        assert line.startswith("PharmaRadar http://127.0.0.1:")
        site = line.split()[-1]

        def call(path, data=None):
            headers = {}
            if data is not None:
                headers["X-PharmaRadar"] = "1"
                if isinstance(data, dict):
                    data = json.dumps(data).encode()
                    headers["Content-Type"] = "application/json"
            with urlopen(Request(site + "/api/v1/" + path, data=data, headers=headers), timeout=300) as r:
                return json.load(r)

        def finish(result):
            for _ in range(900):
                if result["status"] == "done":
                    return result["result"]
                assert result["status"] in ("running", "queued"), result.get("error")
                time.sleep(1)
                result = call("jobs/" + result["id"])
            raise TimeoutError

        with urlopen(site, timeout=60) as r:
            assert b"/assets/" in r.read()
        assert not call("status")["active"]
        assert not call("status")["reviewed_index"]
        assert not call("models")
        assert len(call("engine")["available"]) == 11
        assert len(call("sources")) >= 35
        print("Isolated application and UI ready", flush=True)
        if backup:
            with backup.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            finish(call("restore?sha256=" + digest, backup.read_bytes()))
            assert len(call("models")) == 11
            print("Restored 11 local models", flush=True)
            finish(call("jobs", {"kind": "score", "targets": ["phase_2_12m"]}))
            models = call("models")
            assert len(models) == 11
            model = next(m for m in models if m["artifact"] == "phase_2_12m")
            row = call("ranking?" + urlencode(dict(model_id=model["model_id"], limit=1)))["items"][0]
            args = urlencode(dict(model_id=model["model_id"], id=row["molecule_id"]))
            report = call("inspector/report?" + args)
            assert len(report["features"]) == 101 and report["source_rows"]
            assert abs(report["score"] - row["score"]) < 1e-12
            print("Rescored one model, retained ten, replayed source features and all trees", flush=True)
    finally:
        proc.terminate()
        proc.wait(timeout=15)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("python", type=Path)
    p.add_argument("--backup", type=Path)
    args = p.parse_args()
    with TemporaryDirectory(prefix="pharmaradar-installed-") as profile:
        exercise(args.python.absolute(), Path(profile), args.backup)

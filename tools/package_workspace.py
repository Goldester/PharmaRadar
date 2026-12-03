"""Build and exercise an OS-specific, data-free desktop candidate. Run in a clean venv."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

from python_notices import build as notices

ROOT = Path(__file__).resolve().parents[1]


def smoke(binary):
    """Use a fresh home and a neutral cwd. Do not read or change a user's workspace."""
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, PHARMARADAR_HOME=home)
        env.pop("OPENFDA_API_KEY", None)
        env.pop("PYTHONPATH", None)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        client = build_opener(ProxyHandler({}))
        base = f"http://127.0.0.1:{port}"

        def get(path):
            with client.open(base + path, timeout=3) as response:
                return response.read()

        proc = subprocess.Popen([str(binary), "--port", str(port), "--no-browser"],
                                cwd=home, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError(f"Launcher exited early ({proc.returncode})")
                try:
                    json.loads(get("/api/v1/status"))
                    break
                except OSError:
                    time.sleep(0.4)
            else:
                raise TimeoutError("Launcher did not start")
            if json.loads(get("/api/v1/models")) != []:
                raise RuntimeError("Unexpected data in clean build")
            if not json.loads(get("/api/v1/sources")):
                raise RuntimeError("Missing source registry")
            if "/api/v1/status" not in json.loads(get("/openapi.json"))["paths"]:
                raise RuntimeError("Missing API schema")
            if b"/assets/" not in get("/"):
                raise RuntimeError("Missing static application")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


def package(out):
    if sys.prefix == sys.base_prefix:
        raise ValueError("Use a fresh virtual environment")
    if any((ROOT / marker).exists() for marker in
           ("data", "Mira", ".radar", "phase_rank/artifacts", "reports", "tools/build_workspace.py")):
        raise ValueError("Run only from a clean export")
    if not (ROOT / "pharmaradar/static/THIRD_PARTY_NOTICES.txt").is_file():
        raise ValueError("Missing frontend build or notices")
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    from importlib.metadata import version
    slug = f"PharmaRadar-{version('pharmaradar')}-{sys.platform}-{platform.machine().lower()}"
    if list(out.glob(slug + ".*")):
        raise FileExistsError(slug)
    with tempfile.TemporaryDirectory(dir=out) as d:
        tmp = Path(d)
        entry = tmp / "launch.py"
        entry.write_text('import runpy\nrunpy.run_module("pharmaradar", run_name="__main__")\n',
                         encoding="utf-8")
        notices(tmp / "PYTHON_NOTICES.txt")
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--onedir", "--noupx",
            "--name", "PharmaRadar", "--distpath", str(tmp / "dist"),
            "--workpath", str(tmp / "work"), "--specpath", str(tmp),
            "--paths", str(ROOT), "--hidden-import", "pharmaradar.__main__",
            "--collect-data", "pharmaradar", "--collect-data", "radar",
            "--collect-data", "phase_rank",
            "--add-data", str(ROOT/"pharmaradar/mira_worker.py")+":pharmaradar",
            "--collect-submodules", "uvicorn", str(entry)
        ], cwd=ROOT, check=True)
        app = tmp / "dist/PharmaRadar"
        shutil.copy2(tmp / "PYTHON_NOTICES.txt", app)
        for file in ("README.md", "DATA_LICENSES.md", "THIRD_PARTY_NOTICES"):
            shutil.copy2(ROOT / file, app)
        if (ROOT / "LICENSE").is_file():
            shutil.copy2(ROOT / "LICENSE", app)
        binary = app / ("PharmaRadar.exe" if sys.platform == "win32" else "PharmaRadar")
        smoke(binary)
        # tar preserves symlinks used by PyInstaller on POSIX.
        archive = Path(shutil.make_archive(str(out / slug), "zip" if os.name == "nt" else "gztar",
                                           root_dir=app.parent, base_dir=app.name))
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (out / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"Smoke passed. Local candidate: {archive.name} ({digest})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    package(parser.parse_args().out)

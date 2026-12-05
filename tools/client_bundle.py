"""Prepare offline frontend + Python wheel launchers. Never bundle a user profile."""

import hashlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import sys

INSTALLER = """from hashlib import file_digest
from pathlib import Path
import os
import sys
import subprocess
import venv

if sys.version_info[:2] != (3,12):
    raise SystemExit("Install Python 3.12, then run this file with Python 3.12.")
root=Path(__file__).resolve().parent
whl=root/"@WHEEL@"
expected="@DIGEST@"
with whl.open("rb") as f:
    if file_digest(f,"sha256").hexdigest()!=expected:
        raise SystemExit("Damaged PharmaRadar distribution. Verify the download.")
env=root/(".pharmaradar-"+expected[:12])
exe=env/("Scripts/python.exe" if os.name=="nt" else "bin/python")
receipt=env/"installed.txt"
if not (exe.exists() and receipt.exists() and receipt.read_text()==expected):
    print("Installing PharmaRadar and CatBoost. Internet access is required once.",flush=True)
    venv.EnvBuilder(with_pip=True).create(env)
    if subprocess.call([str(exe),"-m","pip","install",str(whl)+"[explain]"]):
        raise SystemExit("Installation failed. Check network, permissions and disk space, then retry.")
    if subprocess.call([str(exe),"-m","pip","check"]):
        raise SystemExit("Dependency check failed.")
    receipt.write_text(expected)
raise SystemExit(subprocess.call([str(exe),"-I","-m","pharmaradar",*sys.argv[1:]]))
"""

WINDOWS = """@echo off
setlocal
where py.exe >nul 2>&1
if errorlevel 1 (
  python "%~dp0launch.py" %*
) else (
  py -3.12 "%~dp0launch.py" %*
)
if errorlevel 1 pause
"""

UNIX = """#!/bin/sh
cd "$(dirname "$0")" || exit 1
if command -v python3.12 >/dev/null 2>&1; then
  exec python3.12 launch.py "$@"
fi
exec python3 launch.py "$@"
"""


def pack(wheel, out):
    suffix = hashlib.sha256(wheel.read_bytes()).hexdigest()
    with ZipFile(out, "x", compression=ZIP_DEFLATED) as z:
        z.write(wheel, wheel.name)
        z.writestr("launch.py", INSTALLER.replace("@WHEEL@", wheel.name).replace("@DIGEST@", suffix))
        z.writestr("Windows.cmd", WINDOWS.replace("\n", "\r\n"))
        z.writestr("start.sh", UNIX)
        z.writestr(
            "START.txt",
            "Распакуй архив в собственную папку. Нужны Python 3.12 и интернет для первой установки.\n"
            "В Windows открой Windows.cmd, в Linux и macOS выполни sh start.sh.\n"
            "Личные базы и ключи в этот архив не входят.\n",
        )
        for name in ["DATA_LICENSES.md", "THIRD_PARTY_NOTICES", "docs/engine-setup.md", "docs/workspace.md", "docs/finance-demo.md"]:
            z.write(name, name)


if __name__ == "__main__":
    pack(*map(Path, sys.argv[1:]))

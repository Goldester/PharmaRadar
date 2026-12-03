"""Never build a wheel from the private research tree."""
from pathlib import Path
from setuptools import setup

root = Path(__file__).parent
if (root/"radar_server.py").exists() or not (root/"pharmaradar/static/index.html").is_file():
    raise RuntimeError("Build web assets and run tools/export_workspace.py into a fresh directory first.")
setup()

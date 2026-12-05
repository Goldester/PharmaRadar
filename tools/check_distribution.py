"""Check physical wheel membership against the data-free source export."""

from hashlib import sha256
from pathlib import Path
import json
import sys
from zipfile import ZipFile

BACKEND = {"radar", "pharmaradar", "phase_rank"}
FORBIDDEN = {
    ".git",
    ".env",
    "node_modules",
    "__pycache__",
    "Mira",
    ".radar",
    "data",
    "reports",
    "experiments",
}
SUFFIXES = {
    ".sqlite",
    ".db",
    ".zip",
    ".gz",
    ".csv",
    ".pdf",
    ".parquet",
    ".cbm",
    ".xlsx",
    ".key",
    ".pem",
    ".pyc",
    ".safetensors",
}
JSON = {
    "pharmaradar/mira-files.json",
    "pharmaradar/sources.json",
    "pharmaradar/packages.json",
    "phase_rank/archives.json",
    "web/package.json",
    "web/package-lock.json",
    "web/tsconfig.json",
    *(
        "radar/commercial/templates/" + k + ".template.json"
        for k in ("patient_forecast", "commercial_dossier", "cashflow_model")
    ),
}


def check(source, wheel):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pharmaradar import modelpack

    spec = modelpack.manifest(source / "pharmaradar/v2", verify=True)
    release = {"pharmaradar/v2/" + k for k in ["manifest.json", *spec["files"]]}
    demo_root = source / "pharmaradar/demo"
    demo_manifest_path = demo_root / "manifest.json"
    demo_manifest = json.loads(demo_manifest_path.read_bytes())
    if (
        demo_manifest.get("schema") != "pharmaradar.demo-distribution.v1"
        or demo_manifest.get("demo_only") is not True
    ):
        raise ValueError("Invalid synthetic demo distribution manifest")
    demo_files = {"pharmaradar/demo/manifest.json"}
    for relative, expected_file in demo_manifest.get("files", {}).items():
        item = (demo_root / relative).resolve()
        if (
            not item.is_relative_to(demo_root.resolve())
            or not item.is_file()
            or item.stat().st_size != expected_file.get("bytes")
            or sha256(item.read_bytes()).hexdigest() != expected_file.get("sha256")
        ):
            raise ValueError("Synthetic demo asset hash mismatch: " + relative)
        demo_files.add("pharmaradar/demo/" + relative)
    actual_demo_files = {
        item.relative_to(source).as_posix()
        for item in demo_root.rglob("*")
        if item.is_file()
    }
    if actual_demo_files != demo_files:
        raise ValueError("Synthetic demo directory contains unmanifested or missing files")
    expected = set()
    files = 0
    for file in source.rglob("*"):
        if not file.is_file():
            continue
        rel = file.relative_to(source)
        name = rel.as_posix()
        if (
            file.is_symlink()
            or FORBIDDEN.intersection(rel.parts)
            or (name.startswith("pharmaradar/v2/") and name not in release)
            or (file.suffix in SUFFIXES and name not in release and name not in demo_files)
            or (file.suffix == ".json" and name not in JSON and name not in release and name not in demo_files)
            or (file.suffix == ".html" and name not in {"web/index.html", "pharmaradar/static/index.html"})
        ):
            raise ValueError("Unexpected data or file in source: " + name)
        if rel.parts[0] in BACKEND:
            expected.add(name)
        files += 1
    pins = json.loads((source / "pharmaradar/packages.json").read_bytes())
    package = demo_manifest.get("package", {})
    if (
        len(pins) != 1
        or pins[0].get("distribution") != "synthetic_demo"
        or pins[0].get("demo_only") is not True
        or pins[0].get("version") != package.get("version")
        or pins[0].get("sha256") != package.get("sha256")
        or pins[0].get("bytes") != package.get("bytes")
        or package.get("model_id") not in pins[0].get("models", [])
    ):
        raise ValueError("Only the checksum-pinned synthetic demo package may be distributed")
    with ZipFile(wheel) as z:
        actual = set()
        if len(set(z.namelist())) != len(z.namelist()):
            raise ValueError("Duplicate wheel members")
        for name in z.namelist():
            if ".dist-info/" in name:
                item = name.split(".dist-info/", 1)[-1]
                if item not in {
                    "METADATA",
                    "WHEEL",
                    "RECORD",
                    "entry_points.txt",
                    "top_level.txt",
                    "licenses/DATA_LICENSES.md",
                    "licenses/THIRD_PARTY_NOTICES",
                }:
                    raise ValueError("Unexpected metadata")
                continue
            if name not in expected or z.read(name) != (source / name).read_bytes():
                raise ValueError("Wheel contains an unapproved or changed file: " + name)
            actual.add(name)
        if actual != expected:
            raise ValueError("Wheel missing files: " + str(expected - actual))
    print("Validated source files", files, "and exact wheel payload", len(actual))
    print("Wheel SHA256", sha256(wheel.read_bytes()).hexdigest())


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))

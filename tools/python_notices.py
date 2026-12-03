"""Collect verbatim license files from a fresh Python packaging environment."""
import argparse
from importlib.metadata import distributions
from pathlib import Path
import sys
import sysconfig


def build(out):
    version = sys.version.split()[0]
    locations = [Path(sys.base_prefix), Path(sysconfig.get_path("stdlib"))]
    python_license = next((p / f for p in locations for f in ("LICENSE.txt", "LICENSE")
                           if (p / f).is_file()), None)
    if python_license is None:
        raise RuntimeError("Missing license from this CPython installation")
    sections = [f"CPython {version}", python_license.read_text(encoding="utf-8")]
    missing = []
    for dist in sorted(distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        if name.lower() == "pharmaradar":
            continue
        sections.append(f"{name} {dist.version}")
        found = False
        for path in sorted(dist.files or []):
            if ".." in path.parts or path.is_absolute():
                continue
            if ("licenses" not in path.parts and
                    not path.name.lower().startswith(("license", "licence", "copying",
                                                      "authors", "notice", "copyright", "patents"))):
                continue
            if path.suffix.lower() in {".py", ".pyc", ".so", ".dll"}:
                continue
            body = path.locate().read_text(encoding="utf-8-sig")
            if body.strip():
                sections.extend([str(path), body])
                if "licenses" in path.parts or path.name.lower().startswith(("licen", "copying")):
                    found = True
        if not found:
            # A license identifier is useful but cannot replace a copyright notice.
            missing.append(name)
    if missing:
        raise RuntimeError("Missing license files for: " + ", ".join(missing))
    out.write_text("\n\n".join(sections) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    build(parser.parse_args().out)

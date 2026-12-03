"""Install into a local venv once, then run the current checkout."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv


def main():
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("PharmaRadar requires Python 3.12.")
    import tomllib

    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))["project"]
    deps = project["dependencies"] + project["optional-dependencies"]["explain"]
    receipt = hashlib.sha256("\n".join(deps).encode()).hexdigest()
    folder = root / ".venv"
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    marker = folder / "pharmaradar-installed"
    if not python.exists() or not marker.is_file() or marker.read_text() != receipt:
        print("Устанавливаю зависимости PharmaRadar. Для этого нужен интернет.", flush=True)
        marker.unlink(missing_ok=True)
        venv.EnvBuilder(with_pip=True).create(folder)
        for args in (["install", "--only-binary=:all:", *deps], ["check"]):
            if subprocess.call([str(python), "-I", "-m", "pip", *args]):
                raise SystemExit("Установка не завершена. Проверь подключение и запусти снова.")
        marker.write_text(receipt)
    return subprocess.call(
        [str(python), "-Es", "-B", "-X", "utf8", "-m", "pharmaradar", *sys.argv[1:]], cwd=root
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass

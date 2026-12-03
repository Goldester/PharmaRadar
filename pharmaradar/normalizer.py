"""Provision the original, isolated CPU mapper in the local profile. No AACT or LLM."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZipFile

from .ingest import TARGETS
from .packages import Problem, digest
from radar.registries.regulatory_refresh import atomic

HERE = Path(__file__).parent
ASSETS = json.loads((HERE / "mira-files.json").read_bytes())
WORKER = HERE / "mira_worker.py"
DEPS = (
    "polars==1.43.2 pyspark==3.5.7 jdk4py==17.0.9.2 spark-nlp==6.1.5 "
    "torch==2.8.0 transformers==4.57.1 pandas==2.3.3 pyarrow==25.0.1 numpy==2.5.5 "
    "sentencepiece==0.2.3 setuptools==80.9.0 rapidfuzz==3.14.6 loguru==0.8.0"
).split()
REV = hashlib.sha256(json.dumps([ASSETS, TARGETS, DEPS, digest(WORKER)], sort_keys=True).encode()).hexdigest()[
    :16
]
REQUIRED = 9 * 1024**3


def location(home):
    return home / "normalizer" / REV


def dictionary(home):
    return home / "dictionaries" / "open-targets-26.09"


def python(root):
    return root / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def state(store):
    root = location(store.home)
    ready = (root / "checked.json").is_file() and python(root).is_file()
    return dict(
        ready=ready,
        version=REV,
        assets=sum(r["size"] for r in ASSETS) + 94127965,
        required=REQUIRED,
        files=ASSETS,
        dependencies=DEPS,
        receipt=json.loads((root / "checked.json").read_bytes()) if ready else None,
    )


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        if (
            url.scheme != "https"
            or url.username
            or url.port not in (443, None)
            or not (
                url.netloc == urlsplit(req.full_url).netloc
                or url.netloc.endswith((".hf.co", ".huggingface.co"))
            )
        ):
            raise Problem("Неожиданное перенаправление файла MIRA.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(root, asset, emit):
    """All bytes verified against the embedded digest, including resumed downloads."""
    file = root / asset["path"]
    file.parent.mkdir(parents=True, exist_ok=True)
    name = asset["path"]
    sha, size = asset["sha256"], asset["size"]
    if file.is_file() and digest(file) == sha:
        return
    partial = file.with_name(file.name + ".part")
    for attempt in range(3):
        emit("Получаю " + name)
        offset = partial.stat().st_size if partial.exists() else 0
        if size and offset >= size:
            if digest(partial) == sha:
                partial.replace(file)
                return
            offset = 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            with build_opener(Redirect()).open(Request(asset["url"], headers=headers), timeout=35) as src:
                if src.status == 200:
                    offset = 0
                elif src.status != 206 or not re.fullmatch(
                    rf"bytes {offset}-\d+/\d+", src.headers.get("Content-Range", "")
                ):
                    raise Problem("Неожиданный диапазон при загрузке " + name)
                with partial.open("ab" if offset else "wb") as dst:
                    while block := src.read(1024**2):
                        offset += len(block)
                        if offset > (size or 100 * 1024**2):
                            raise Problem("Размер не соответствует выпуску " + name)
                        dst.write(block)
                        emit(f"{name} · {offset / 1e6:.1f} / {(size or offset) / 1e6:.1f} МБ")
            if digest(partial) == sha:
                partial.replace(file)
                return
            if not size or offset >= size:
                partial.unlink()
            why = "не совпала SHA-256"
        except HTTPError as exc:
            why = f"HTTP {exc.code}"
            if exc.code == 416:
                partial.unlink(missing_ok=True)
            elif exc.code not in (408, 429, 500, 502, 503, 504):
                break
        except (URLError, TimeoutError, OSError) as exc:
            why = type(exc).__name__
        time.sleep(attempt + 1)
    raise Problem(f"{name} · {why}. Повтори загрузку. Проверенные файлы сохранены.")


def execute(root, argv, stage, emit):
    # Never pass source credentials or Python module overrides to a child.
    keys = {
        "PATH",
        "TEMP",
        "TMP",
        "SYSTEMROOT",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PROGRAMFILES",
        "LD_LIBRARY_PATH",
        "LANG",
        "LC_ALL",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keys}
    env.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
        PYTHONUTF8="1",
        OMP_NUM_THREADS="2",
        POLARS_MAX_THREADS="2",
        PIP_CONFIG_FILE=os.devnull,
    )
    start = time.monotonic()
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            [str(x) for x in argv],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt",
        )
        try:
            while proc.poll() is None:
                emit(f"{stage} · {int(time.monotonic() - start)} с")
                time.sleep(0.5)
        finally:
            if proc.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        capture_output=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    import signal

                    os.killpg(proc.pid, signal.SIGTERM)
                proc.wait(timeout=15)
        if proc.returncode:
            log.seek(0)
            msg = log.read().decode("utf-8", "replace")
            # Report exception classes, not raw logs with signed URLs or user data.
            reason = re.findall(
                r"\b[A-Za-z]+(?:Error|Exception)\b|No module named '[a-z._]+'|HTTP [45]\d\d", msg
            )
            raise Problem(
                f"{stage} · {', '.join(dict.fromkeys(reason)) or 'нет ответа'} (код {proc.returncode}). Проверь память и сетевое подключение."
            )


def invoke(home, labels, emit, probe=False):
    root = location(home)
    emit("Проверяю исходный код и веса MIRA, OnToma и Spark")
    for item in ASSETS:
        file = root / item["path"]
        if not file.is_file() or digest(file) != item["sha256"]:
            raise Problem("Повреждён ресурс " + item["path"] + ". Восстанови установку MIRA.")
        if file.suffix == ".zip":
            with ZipFile(file) as z:
                for key in z.namelist():
                    if "/src/" in key and not key.endswith("/") and (root / key).read_bytes() != z.read(key):
                        raise Problem("Изменён исходный код нормализатора.")
    for dataset in ("drug_molecule", "disease"):
        if digest(dictionary(home) / dataset / "00000000.parquet") != TARGETS[dataset]:
            raise Problem("Изменён словарь Open Targets.")
    with tempfile.TemporaryDirectory(dir=root, ignore_cleanup_errors=True) as tmp:
        path = Path(tmp) / "names.json"
        atomic(path, dict(labels=labels, probe=probe))
        execute(
            root,
            [python(root), "-I", "-X", "utf8", WORKER, root, dictionary(home), path],
            f"MIRA · {'проверка двух моделей NER' if probe else str(len(labels)) + ' новых написаний'}",
            emit,
        )
        response = json.loads(path.with_suffix(".out").read_bytes())
        if set(labels) != set(response["rows"]):
            raise Problem("MIRA вернула неполный результат.")
        return response


def install(store, job):
    from .analysis import shap_available

    if not shap_available():
        raise Problem(
            "Для MIRA и V2 нужен комплект численных библиотек. Запусти Windows.cmd или start.sh из проекта."
        )
    root = location(store.home)
    if not state(store)["ready"]:
        store.space(REQUIRED)
    root.mkdir(parents=True, exist_ok=True)
    for i, asset in enumerate(ASSETS, 1):
        fetch(root, asset, lambda msg: job.progress(f"{i}/{len(ASSETS)} · {msg}"))
        if asset["path"].endswith(".zip"):
            with ZipFile(root / asset["path"]) as z:
                for key in z.namelist():
                    if "/src/" in key and not key.endswith("/"):
                        target = root / key
                        if not target.resolve().is_relative_to(root.resolve()):
                            raise Problem("Недопустимый путь в исходном архиве.")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        data = z.read(key)
                        if not target.is_file() or target.read_bytes() != data:
                            target.write_bytes(data)
    for key, sha in TARGETS.items():
        name = key + "/00000000.parquet"
        fetch(
            dictionary(store.home),
            dict(
                path=name,
                size=0,
                sha256=sha,
                url="https://open-targets-public-data-releases.s3.amazonaws.com/platform/26.09/output/" + name,
            ),
            job.progress,
        )
    if not python(root).is_file():
        creator = [sys.executable]
        if getattr(sys, "frozen", False):
            if os.name == "nt" and shutil.which("py"):
                creator = [shutil.which("py"), "-3.12"]
            elif shutil.which("python3.12"):
                creator = [shutil.which("python3.12")]
            else:
                raise Problem("Для отдельного окружения MIRA установи Python 3.12.")
        execute(root, [*creator, "-I", "-m", "venv", root / "env"], "Отдельная среда Python", job.progress)
    if not state(store)["ready"]:
        uv = shutil.which("uv")
        if uv:
            args = [
                uv,
                "--no-config",
                "pip",
                "install",
                "--python",
                python(root),
                "--torch-backend",
                "cpu",
                *DEPS,
            ]
        else:
            args = [python(root), "-I", "-m", "pip", "--isolated", "install", "--disable-pip-version-check"]
            if sys.platform != "darwin":
                execute(
                    root,
                    [*args, "--index-url", "https://download.pytorch.org/whl/cpu", "torch==2.8.0"],
                    "Загрузка PyTorch CPU",
                    job.progress,
                )
            args += DEPS
        execute(root, args, "Установка Java, Spark и Python-библиотек", job.progress)
    from .full_identity import references

    references(store, job.progress, download=True)
    response = invoke(store.home, ["aspirin", "aspirin tablet"], job.progress, probe=True)
    if not response["rows"]["aspirin"]["ids"] or len(response["inference"]["models"]) != 2:
        raise Problem("Проверка MIRA не пройдена. Рабочий рейтинг сохранён.")
    from .ingest import now

    receipt = dict(version=REV, checked=now(), inference=response["inference"], test=response["rows"])
    job.progress("Активация проверенной MIRA")
    atomic(root / "checked.json", receipt)
    return receipt


def decisions(home, labels, emit):
    root = location(home)
    if not (root / "checked.json").exists():
        raise Problem("Сначала установи полный нормализатор.")
    wanted = set(labels)
    output = {}
    cache = root / "decisions"
    cache.mkdir(exist_ok=True)
    for path in cache.glob("*.json"):
        if digest(path) != path.stem:
            raise Problem("Повреждён кеш решений MIRA.")
        rows = json.loads(path.read_bytes())["rows"]
        output.update({k: rows[k] for k in wanted & rows.keys()})
    missing = sorted(wanted - output.keys())
    for i in range(0, len(missing), 4000):
        batch = invoke(home, missing[i : i + 4000], emit)
        raw = json.dumps(batch, sort_keys=True).encode()
        temp = cache / "write.part"
        temp.write_bytes(raw)
        temp.replace(cache / (hashlib.sha256(raw).hexdigest() + ".json"))
        output.update(batch["rows"])
    return output

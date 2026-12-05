"""Build and exercise an OS-specific, data-free desktop candidate. Run in a clean venv."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
import time
from urllib.request import build_opener, ProxyHandler, Request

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




class _CountingProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        with self.server.lock:
            self.server.hits += 1
        try:
            self.request.settimeout(1)
            self.request.recv(8192)
            self.request.sendall(
                b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
        except OSError:
            pass


class _CountingProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address):
        self.hits = 0
        self.lock = threading.Lock()
        super().__init__(address, _CountingProxyHandler)


def smoke_demo(binary):
    """Exercise the packaged --demo profile and offline data path in a fresh process."""
    with tempfile.TemporaryDirectory(prefix="pharmaradar-demo-smoke-") as temporary:
        root = Path(temporary)
        ordinary = root / "ordinary-profile"
        ordinary.mkdir()
        sentinel = ordinary / "must-remain-untouched.txt"
        sentinel.write_text("ordinary-profile-sentinel", encoding="utf-8")
        demo_home = root / "PharmaRadar-Demo"

        warm_env = dict(os.environ)
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            warm_env.pop(key, None)
        warm_env["PHARMARADAR_HOME"] = str(ordinary)
        warm_env["PHARMARADAR_NORMAL_HOME"] = str(ordinary)
        warm_env["PHARMARADAR_DEMO_HOME"] = str(demo_home)
        warm_env.pop("PHARMARADAR_PACKAGES", None)
        warm_env.pop("OPENFDA_API_KEY", None)
        warm_env.pop("PYTHONPATH", None)
        warm_client = build_opener(ProxyHandler({}))

        def warm_port():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        def warm_json(base_url, path):
            with warm_client.open(base_url + path, timeout=15) as response:
                return json.loads(response.read())

        def warm_submit(base_url, payload):
            request = Request(
                base_url + "/api/v1/jobs",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"X-PharmaRadar": "1", "Content-Type": "application/json"},
            )
            with warm_client.open(request, timeout=20) as response:
                return json.loads(response.read())

        warm_listen = warm_port()
        warm_base = f"http://127.0.0.1:{warm_listen}"
        warm_proc = subprocess.Popen(
            [str(binary), "--demo", "--port", str(warm_listen), "--no-browser"],
            cwd=root,
            env=warm_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            for _ in range(150):
                if warm_proc.poll() is not None:
                    raise RuntimeError("Packaged demo exited during network warm-up")
                try:
                    warm_json(warm_base, "/api/v1/status")
                    break
                except Exception:
                    time.sleep(0.4)
            else:
                raise RuntimeError("Packaged demo did not start for network warm-up")

            for molecule, indication in (
                ("ретатрутид", "ожирение"),
                ("семаглутид", "болезнь Альцгеймера"),
            ):
                started = warm_submit(warm_base, {
                    "kind": "commercial", "operation": "auto-dossier",
                    "query": molecule, "indication": indication, "live": False,
                })
                for _ in range(360):
                    state = warm_json(warm_base, "/api/v1/jobs/" + started["id"])
                    if state.get("status") in {"done", "failed"}:
                        break
                    time.sleep(0.25)
                if state.get("status") != "done":
                    raise RuntimeError("Could not warm source cache for " + molecule + ": " + str(state.get("error")))
        finally:
            if warm_proc.poll() is None:
                warm_proc.terminate()
                try:
                    warm_proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    warm_proc.kill()
                    warm_proc.wait()

        with _CountingProxy(("127.0.0.1", 0)) as proxy:
            proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            proxy_thread.start()
            proxy_url = "http://127.0.0.1:" + str(proxy.server_address[1])
            base_env = dict(os.environ)
            base_env["HTTP_PROXY"] = proxy_url
            base_env["HTTPS_PROXY"] = proxy_url
            base_env["ALL_PROXY"] = proxy_url
            base_env["http_proxy"] = proxy_url
            base_env["https_proxy"] = proxy_url
            base_env["all_proxy"] = proxy_url
            base_env["NO_PROXY"] = "127.0.0.1,localhost"
            base_env["no_proxy"] = "127.0.0.1,localhost"
            base_env.pop("PHARMARADAR_PACKAGES", None)
            base_env.pop("PHARMARADAR_NORMAL_HOME", None)
            base_env.pop("OPENFDA_API_KEY", None)
            base_env.pop("PYTHONPATH", None)
            client = build_opener(ProxyHandler({}))

            def port():
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1", 0))
                    return sock.getsockname()[1]

            def get_json(base, path):
                with client.open(base + path, timeout=10) as response:
                    return json.loads(response.read())

            def get_bytes(base, path):
                with client.open(base + path, timeout=10) as response:
                    return response.read()

            def submit(base, payload):
                request = Request(
                    base + "/api/v1/jobs",
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers={"X-PharmaRadar": "1", "Content-Type": "application/json"},
                )
                with client.open(request, timeout=15) as response:
                    return json.loads(response.read())

            def poll_job(base, started, attempts=300):
                job_id = started["id"]
                for _ in range(attempts):
                    state = get_json(base, "/api/v1/jobs/" + job_id)
                    if state.get("status") in {"done", "failed"}:
                        return state
                    time.sleep(0.25)
                raise RuntimeError("Timed out waiting for packaged job " + job_id)

            def wait_job(base, started):
                state = poll_job(base, started)
                if state.get("status") != "done":
                    raise RuntimeError("Packaged demo job failed: " + str(state.get("error")))
                return state.get("result")

            def launch(extra_args, env):
                listen = port()
                base = f"http://127.0.0.1:{listen}"
                proc = subprocess.Popen(
                    [str(binary), *extra_args, "--port", str(listen), "--no-browser"],
                    cwd=root,
                    env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                for _ in range(150):
                    if proc.poll() is not None:
                        raise RuntimeError("Packaged application exited during startup")
                    try:
                        get_json(base, "/api/v1/status")
                        return proc, base
                    except Exception:
                        time.sleep(0.4)
                proc.terminate()
                raise RuntimeError("Packaged application did not become ready")

            demo_env = dict(base_env)
            demo_env["PHARMARADAR_HOME"] = str(ordinary)
            demo_env["PHARMARADAR_DEMO_HOME"] = str(demo_home)
            demo_proc = None
            normal_proc = None
            try:
                demo_proc, demo_base = launch(["--demo"], demo_env)
                status = get_json(demo_base, "/api/v1/status")
                if status.get("demo_profile") is not True:
                    raise RuntimeError("Installed --demo did not activate a marked demo profile")
                if status.get("active") != "demo-snapshot-20261205":
                    raise RuntimeError("Installed --demo did not activate the dated ranking package")
                if Path(status.get("path", "")).resolve() != demo_home.resolve():
                    raise RuntimeError("Demo launcher did not select the separate demo home")
                if status.get("molecules") != 3 or status.get("studies") != 1:
                    raise RuntimeError("The installed dated ranking package is incomplete")

                models = get_json(demo_base, "/api/v1/models")
                model = next((row for row in models if row.get("model_id") == "demo_snapshot_20261205"), None)
                if not model or model.get("score_date") != "2026-12-05":
                    raise RuntimeError("The installed demo ranking snapshot date is missing")
                ranking = get_json(
                    demo_base,
                    "/api/v1/ranking?model_id=demo_snapshot_20261205&limit=10",
                )
                if "Retatrutide" not in json.dumps(ranking, ensure_ascii=False):
                    raise RuntimeError("The installed demo radar does not contain Retatrutide")

                therapy = wait_job(
                    demo_base,
                    submit(demo_base, {"kind": "therapy", "query": "L20", "live": False}),
                )
                us = next((row for row in therapy.get("countries", []) if row.get("country") == "US"), None)
                if not us or "L20" not in json.dumps(us, ensure_ascii=False):
                    raise RuntimeError("The imported US L20 therapy-map row is missing")
                demo_rows = [
                    row for row in us.get("recommendations", [])
                    if "DEMO ONLY" in str(row.get("statement", ""))
                ]
                if not demo_rows or any(row.get("review_status") != "needs_manual_review" for row in demo_rows):
                    raise RuntimeError("The synthetic L20 locator was incorrectly promoted to a reviewed recommendation")

                dossier_started = submit(
                    demo_base,
                    {
                        "kind": "commercial",
                        "operation": "auto-dossier",
                        "query": "Retatrutide",
                        "indication": "ожирение",
                        "live": False,
                    },
                )
                dossier = wait_job(demo_base, dossier_started)
                with client.open(
                    demo_base + f"/api/v1/jobs/{dossier_started['id']}/result.xlsx", timeout=15
                ) as response:
                    dossier_workbook = response.read()
                    if not dossier_workbook.startswith(b"PK") or len(dossier_workbook) < 1000:
                        raise RuntimeError("The installed demo did not export a valid dossier XLSX")
                dossier_text = json.dumps(dossier, ensure_ascii=False)
                if not all(token in dossier_text for token in ("Retatrutide", "ожирение", "NCT99999999")):
                    raise RuntimeError("The offline Retatrutide/obesity dossier is incomplete")
                dossier_rows = dossier.get("indication_dossiers", [])
                obesity = next(
                    (row for row in dossier_rows if str(row.get("indication", "")).casefold() == "ожирение"),
                    None,
                )
                if not obesity or obesity.get("anchor_nct") != "NCT99999999":
                    raise RuntimeError("The synthetic Retatrutide/obesity indication was not selected")
                preliminary = obesity.get("preliminary_potential") or {}
                contract = preliminary.get("revenue_contract") or (preliminary.get("funnel") or {}).get("revenue_contract")
                if not contract or len(contract.get("revenue_scenarios", [])) != 3:
                    raise RuntimeError("The cohort dossier did not produce its three separate revenue scenarios")
                if contract.get("usable_in_financial_model") is not False:
                    raise RuntimeError("Dossier revenue scenarios were incorrectly approved as financial-model inputs")

                partial = wait_job(
                    demo_base,
                    submit(
                        demo_base,
                        {
                            "kind": "commercial",
                            "operation": "auto-dossier",
                            "query": "Semaglutide",
                            "indication": "болезнь Альцгеймера",
                            "live": False,
                        },
                    ),
                )
                partial_text = json.dumps(partial, ensure_ascii=False)
                if "Semaglutide" not in partial_text or "limitations" not in partial_text:
                    raise RuntimeError("A different INN and indication did not return a structured partial dossier")

                finance_packet = wait_job(
                    demo_base,
                    submit(
                        demo_base,
                        {
                            "kind": "finance",
                            "operation": "demo-package",
                            "demo_profile": True,
                            "live": False,
                        },
                    ),
                )
                if finance_packet.get("demo_profile") is not True:
                    raise RuntimeError("The installed demo finance package did not carry its profile gate")
                candidate = finance_packet["routes"]["localization"]["cases"]["base"]["candidate"]
                if candidate.get("nct") != "NCT99999999" or "Retatrutide" not in candidate.get("label", ""):
                    raise RuntimeError("The financial demo package does not match the Retatrutide/obesity dossier")

                finance_started = submit(
                    demo_base,
                    {
                        "kind": "finance",
                        "operation": "route-comparison",
                        "payload": finance_packet,
                        "demo_profile": True,
                        "live": False,
                    },
                )
                finance_result = wait_job(demo_base, finance_started)
                expected_routes = {"development", "licensing", "localization", "rights_acquisition"}
                if set(finance_result.get("routes", {})) != expected_routes:
                    raise RuntimeError("The existing financial engine did not calculate all four demo routes")
                for route in expected_routes:
                    row = finance_result["routes"][route]
                    if set(row.get("scenarios", {})) != {"pessimistic", "base", "optimistic"}:
                        raise RuntimeError("A three-scenario route comparison is missing for " + route)
                    case = finance_result["calculations"][route]["cases"]["base"]
                    revenue = case["patient_forecast"]["annual_schedule"][1]["gross_net_price_revenue"]
                    npv = row["scenarios"]["base"]["perspectives"]["izvarino"]["expected_npv"]
                    if revenue <= 0 or abs(revenue - npv) < 0.01:
                        raise RuntimeError("Scenario revenue was confused with NPV for route " + route)

                with client.open(
                    demo_base + f"/api/v1/jobs/{finance_started['id']}/result.xlsx", timeout=15
                ) as response:
                    workbook = response.read()
                    if not workbook.startswith(b"PK") or len(workbook) < 1000:
                        raise RuntimeError("The installed demo did not export a valid XLSX")

                tampered = json.loads(json.dumps(finance_packet))
                tampered["routes"]["development"]["cases"]["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"] += 1
                bad_state = poll_job(
                    demo_base,
                    submit(
                        demo_base,
                        {
                            "kind": "finance",
                            "operation": "route-comparison",
                            "payload": tampered,
                            "demo_profile": True,
                            "live": False,
                        },
                    ),
                )
                error = str(bad_state.get("error", "")).casefold()
                if bad_state.get("status") != "failed" or not any(
                    term in error for term in ("approval", "approved_input_sha256", "digest", "both current approvals")
                ):
                    raise RuntimeError("A changed confirmed finance package was not rejected by the approval digest gate")

                if sentinel.read_text(encoding="utf-8") != "ordinary-profile-sentinel":
                    raise RuntimeError("Demo actions modified the ordinary profile")
                if proxy.hits:
                    raise RuntimeError("The warmed demo attempted outbound network access")

                normal_env = dict(base_env)
                normal_env["PHARMARADAR_HOME"] = str(ordinary)
                normal_env.pop("PHARMARADAR_DEMO_HOME", None)
                normal_env.pop("PHARMARADAR_NORMAL_HOME", None)
                normal_proc, normal_base = launch([], normal_env)
                normal_status = get_json(normal_base, "/api/v1/status")
                if normal_status.get("demo_profile") is not False:
                    raise RuntimeError("The ordinary profile was incorrectly marked as a demo profile")
                if any(
                    row.get("version") == "demo-snapshot-20261205"
                    for row in normal_status.get("packages", [])
                ):
                    raise RuntimeError("The synthetic demo package leaked into the ordinary package list")
                if get_json(normal_base, "/api/v1/models") != []:
                    raise RuntimeError("Demo ranking data leaked into the ordinary profile")

                rejected = poll_job(
                    normal_base,
                    submit(
                        normal_base,
                        {
                            "kind": "finance",
                            "operation": "demo-package",
                            "demo_profile": True,
                            "live": False,
                        },
                    ),
                )
                if rejected.get("status") != "failed":
                    raise RuntimeError("The ordinary profile was allowed to load the demo finance package")
                if sentinel.read_text(encoding="utf-8") != "ordinary-profile-sentinel":
                    raise RuntimeError("The ordinary profile changed during demo acceptance")

                ordinary_partial_started = submit(
                    normal_base,
                    {
                        "kind": "commercial",
                        "operation": "auto-dossier",
                        "query": "Semaglutide",
                        "indication": "болезнь Альцгеймера",
                        "live": False,
                    },
                )
                ordinary_partial = wait_job(normal_base, ordinary_partial_started)
                ordinary_partial_text = json.dumps(ordinary_partial, ensure_ascii=False)
                if not all(token in ordinary_partial_text for token in ("Semaglutide", "limitations")) or not any(
                    token in ordinary_partial_text.casefold() for token in ("болезнь альцгеймера", "alzheimer")
                ):
                    raise RuntimeError("The ordinary profile did not return a structured partial dossier for a different INN and indication")
                if "NCT99999999" in ordinary_partial_text or "synthetic_demo" in ordinary_partial_text:
                    raise RuntimeError("Demo registry or cohort evidence leaked into the ordinary partial dossier")
                if sentinel.read_text(encoding="utf-8") != "ordinary-profile-sentinel":
                    raise RuntimeError("The ordinary partial dossier modified the ordinary profile")
                print(
                    "Installed --demo smoke passed: isolated profiles, dated ranking, US L20 manual-review locator, "
                    "offline Retatrutide/obesity dossier, cohort revenue scenarios, alternate partial dossier, "
                    "four financial routes, revenue/NPV separation, XLSX, approval tamper refusal and offline replay."
                )
            finally:
                for proc in (normal_proc, demo_proc):
                    if proc is not None and proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                proxy.shutdown()
                proxy_thread.join(timeout=2)


def smoke_source_launcher():
    """Exercise the documented source launcher on a clean profile, then replay it offline."""
    with tempfile.TemporaryDirectory(prefix="pharmaradar-source-launcher-smoke-") as temporary:
        root = Path(temporary)
        ordinary = root / "ordinary-profile"
        ordinary.mkdir()
        sentinel = ordinary / "must-remain-untouched.txt"
        sentinel.write_text("ordinary-profile-sentinel", encoding="utf-8")
        demo_home = root / "PharmaRadar-Demo"
        client = build_opener(ProxyHandler({}))

        def port():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                return sock.getsockname()[1]

        def stop(proc):
            if proc.poll() is not None:
                return
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                else:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                proc.wait(timeout=15)

        def launch(proxy_url=None):
            listen = port()
            base = f"http://127.0.0.1:{listen}"
            env = dict(os.environ)
            env["PHARMARADAR_HOME"] = str(ordinary)
            env["PHARMARADAR_DEMO_HOME"] = str(demo_home)
            for key in ("PHARMARADAR_NORMAL_HOME", "PHARMARADAR_PACKAGES", "PYTHONPATH", "OPENFDA_API_KEY"):
                env.pop(key, None)
            proxy_keys = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
            for key in proxy_keys:
                if proxy_url:
                    env[key] = proxy_url
                else:
                    env.pop(key, None)
            env["NO_PROXY"] = "127.0.0.1,localhost"
            env["no_proxy"] = "127.0.0.1,localhost"
            if os.name == "nt":
                command = [
                    "cmd", "/d", "/c", str(ROOT / "Windows.cmd"),
                    "--demo", "--port", str(listen), "--no-browser",
                ]
            else:
                command = [
                    "sh", str(ROOT / "start.sh"),
                    "--demo", "--port", str(listen), "--no-browser",
                ]
            proc = subprocess.Popen(
                command,
                cwd=ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                start_new_session=(os.name != "nt"),
            )
            try:
                for _ in range(900):
                    if proc.poll() is not None:
                        raise RuntimeError(
                            f"Documented --demo launcher exited early ({proc.returncode})"
                        )
                    try:
                        with client.open(base + "/api/v1/status", timeout=3) as response:
                            status = json.loads(response.read())
                        break
                    except Exception:
                        time.sleep(0.4)
                else:
                    raise TimeoutError("Documented --demo launcher did not become ready")
                if status.get("demo_profile") is not True:
                    raise RuntimeError("Documented --demo launcher did not activate a demo profile")
                if status.get("active") != "demo-snapshot-20261205":
                    raise RuntimeError("Documented --demo launcher did not activate the dated snapshot")
                if Path(status.get("path", "")).resolve() != demo_home.resolve():
                    raise RuntimeError("Documented --demo launcher did not select the isolated demo home")
                return proc, base
            except Exception:
                stop(proc)
                raise

        proc, _ = launch()
        try:
            if sentinel.read_text(encoding="utf-8") != "ordinary-profile-sentinel":
                raise RuntimeError("First-run source launcher modified the ordinary profile")
        finally:
            stop(proc)

        with _CountingProxy(("127.0.0.1", 0)) as proxy:
            proxy_thread = threading.Thread(target=proxy.serve_forever, daemon=True)
            proxy_thread.start()
            proxy_url = "http://127.0.0.1:" + str(proxy.server_address[1])
            proc = None
            try:
                proc, base = launch(proxy_url)
                with client.open(base + "/api/v1/models", timeout=5) as response:
                    models = json.loads(response.read())
                if models == []:
                    raise RuntimeError("Offline source launcher lost the dated demo model")
            finally:
                if proc is not None:
                    stop(proc)
                proxy.shutdown()
                proxy_thread.join(timeout=2)
            if proxy.hits:
                raise RuntimeError("The warmed source launcher attempted outbound network access")
        if sentinel.read_text(encoding="utf-8") != "ordinary-profile-sentinel":
            raise RuntimeError("Offline source launcher modified the ordinary profile")
        print("Documented --demo source launcher smoke passed: clean first run and offline replay.")


def smoke_archive(archive):
    """Extract the produced archive into a clean folder and exercise the extracted app."""
    with tempfile.TemporaryDirectory(prefix="pharmaradar-archive-smoke-") as temporary:
        root = Path(temporary).resolve()
        if os.name == "nt":
            with zipfile.ZipFile(archive) as bundle:
                for name in bundle.namelist():
                    normalized = name.replace("\\", "/")
                    if normalized.startswith("/") or ".." in normalized.split("/"):
                        raise RuntimeError("Unsafe path in standalone ZIP")
                bundle.extractall(root)
        else:
            with tarfile.open(archive, "r:gz") as bundle:
                members = bundle.getmembers()
                for member in members:
                    target = (root / member.name).resolve()
                    if target != root and root not in target.parents:
                        raise RuntimeError("Unsafe path in standalone tar archive")
                bundle.extractall(root, members=members, filter="data")
        app = root / "PharmaRadar"
        binary = app / ("PharmaRadar.exe" if os.name == "nt" else "PharmaRadar")
        if not binary.is_file():
            raise RuntimeError("The extracted standalone archive has no application executable")
        for required in ("README.md", "DATA_LICENSES.md", "THIRD_PARTY_NOTICES", "PYTHON_NOTICES.txt"):
            if not (app / required).is_file():
                raise RuntimeError(f"The extracted standalone archive is missing {required}")
        if os.name != "nt" and not os.access(binary, os.X_OK):
            raise RuntimeError("The extracted standalone executable lost its executable bit")
        smoke(binary)
        smoke_demo(binary)
        print("Extracted standalone archive smoke passed: clean profile, isolated demo and offline replay.")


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
            "--add-data", str(ROOT/"pharmaradar/mira_worker.py")+(";" if os.name == "nt" else ":")+"pharmaradar",
            "--collect-submodules", "uvicorn", str(entry)
        ], cwd=ROOT, check=True)
        app = tmp / "dist/PharmaRadar"
        shutil.copy2(tmp / "PYTHON_NOTICES.txt", app)
        for file in ("README.md", "DATA_LICENSES.md", "THIRD_PARTY_NOTICES"):
            shutil.copy2(ROOT / file, app)
        if (ROOT / "LICENSE").is_file():
            shutil.copy2(ROOT / "LICENSE", app)
        # tar preserves symlinks used by PyInstaller on POSIX.
        archive = Path(shutil.make_archive(str(out / slug), "zip" if os.name == "nt" else "gztar",
                                           root_dir=app.parent, base_dir=app.name))
    smoke_archive(archive)
    smoke_source_launcher()
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (out / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    print(f"Smoke passed. Local candidate: {archive.name} ({digest})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    package(parser.parse_args().out)

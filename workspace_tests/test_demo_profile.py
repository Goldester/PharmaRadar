"""Acceptance tests for the generated, isolated synthetic demo distribution."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import sqlite3
import zipfile
import unittest
from unittest.mock import patch

from pharmaradar import connections
from pharmaradar.demo_profile import DEMO_DIR, DEMO_VERSION, demo_manifest, prepare_demo, _normal_home
from pharmaradar.jobs import Job
from pharmaradar.packages import Problem, Store
from radar.commercial.cohort_evidence import load_bundle


@unittest.skipUnless((DEMO_DIR / "manifest.json").is_file(), "Run tools/export_workspace.py to generate demo assets")
class DemoDistributionTests(unittest.TestCase):
    def test_manifest_covers_all_synthetic_demo_assets_and_pinned_package(self):
        manifest = demo_manifest()
        self.assertTrue(manifest["demo_only"])
        self.assertEqual(manifest["snapshot_date"], "2026-12-05")
        self.assertEqual(manifest["synthetic_registry_placeholder"], "NCT99999999")
        for relative, expected in manifest["files"].items():
            path = DEMO_DIR / relative
            self.assertTrue(path.is_file(), relative)
            raw = path.read_bytes()
            self.assertEqual(len(raw), expected["bytes"], relative)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), expected["sha256"], relative)
        pins = json.loads((DEMO_DIR.parent / "packages.json").read_text(encoding="utf-8"))
        self.assertEqual(len(pins), 1)
        self.assertEqual(pins[0]["distribution"], "synthetic_demo")
        self.assertEqual(pins[0]["version"], manifest["package"]["version"])
        self.assertEqual(pins[0]["sha256"], manifest["package"]["sha256"])
        self.assertEqual(pins[0]["bytes"], manifest["package"]["bytes"])
        archive_path = DEMO_DIR / "packages" / (manifest["package"]["version"] + ".zip")
        with zipfile.ZipFile(archive_path) as archive:
            with tempfile.TemporaryDirectory() as temporary:
                db_path = Path(temporary) / "catalog.sqlite"
                db_path.write_bytes(archive.read("catalog.sqlite"))
                db = sqlite3.connect(db_path)
                try:
                    model = json.loads(db.execute("SELECT data FROM model").fetchone()[0])
                finally:
                    db.close()
        # The front-end reads these properties directly when rendering the radar.
        for field in ("title", "normalizer", "risk_set", "experimental", "risk",
                      "target_definition", "score_date", "issued_on", "ranking_rows"):
            self.assertIn(field, model)
        self.assertIsInstance(model["normalizer"], str)
        self.assertIsInstance(model["risk_set"], str)
        self.assertGreater(model["ranking_rows"], 0)

    def test_registry_cache_and_cohort_fixture_are_explicitly_synthetic(self):
        manifest = demo_manifest()
        cache_files = [name for name in manifest["files"] if name.startswith("cache/clinicaltrials/")]
        self.assertGreaterEqual(len(cache_files), 12)
        for relative in cache_files:
            path = DEMO_DIR / relative
            if path.name == "meta.json":
                meta = json.loads(path.read_text(encoding="utf-8"))
                self.assertTrue(meta["demo_only"])
                self.assertEqual(meta["provenance"], "synthetic_demo_cache_not_a_source_snapshot")
                self.assertTrue(meta["url"].startswith("https://clinicaltrials.gov/"))
            elif path.name == "response.json":
                payload = json.loads(path.read_text(encoding="utf-8"))
                if "studies" in payload:
                    nct = payload["studies"][0]["protocolSection"]["identificationModule"]["nctId"]
                else:
                    nct = payload["protocolSection"]["identificationModule"]["nctId"]
                self.assertEqual(nct, "NCT99999999")
                self.assertTrue(payload.get("demo_only") or payload.get("studies", [{}])[0].get("demo_only"))

        cohort = json.loads((DEMO_DIR / "cohort_evidence.json").read_text(encoding="utf-8"))
        self.assertTrue(cohort["demo_only"])
        self.assertTrue(cohort["records"])
        self.assertTrue(all(row["provenance"] == "synthetic_demo" and row["test_fixture"] for row in cohort["records"]))
        self.assertTrue(all(row["inn"] == "retatrutide" and row["indication"] == "ожирение" for row in cohort["records"]))

    def test_therapy_map_fixture_contains_only_synthetic_locators(self):
        text = (DEMO_DIR / "us_guidelines_l20.csv").read_text(encoding="utf-8")
        self.assertIn("demo-us-l20,L20", text)
        self.assertIn("demo-us-e11,E11", text)
        self.assertIn("example.invalid", text)
        self.assertIn("DEMO ONLY", text)
        self.assertNotIn("guideline recommendation", text.casefold())

    def test_normal_home_respects_custom_directory_saved_in_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "config"
            config.mkdir()
            ordinary = root / "custom-ordinary-profile"
            ordinary.mkdir()
            (config / "directory.txt").write_text(str(ordinary), encoding="utf-8")
            with patch.dict(os.environ, {"PHARMARADAR_HOME": "", "PHARMARADAR_NORMAL_HOME": ""}):
                with patch("pharmaradar.demo_profile.user_config_path", return_value=config):
                    self.assertEqual(_normal_home(), ordinary.resolve())
                    self.assertEqual(Path(os.environ["PHARMARADAR_NORMAL_HOME"]), ordinary.resolve())

    def test_first_run_uses_existing_importer_and_keeps_normal_profile_isolated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            ordinary = root / "ordinary"
            ordinary.mkdir()
            sentinel = ordinary / "keep.txt"
            sentinel.write_text("unchanged", encoding="utf-8")
            demo = root / "PharmaRadar-Demo"
            env = {
                "PHARMARADAR_HOME": str(ordinary),
                "PHARMARADAR_DEMO_HOME": str(demo),
            }
            with patch.dict(os.environ, env):
                home, bundle_path = prepare_demo()
                self.assertEqual(home, demo.resolve())
                marker_path = home / ".pharmaradar-demo-profile"
                self.assertTrue(marker_path.is_file())
                marker = json.loads(marker_path.read_text(encoding="utf-8"))
                self.assertEqual(marker["schema"], "pharmaradar.demo_profile.v1")
                self.assertTrue(marker["demo_only"])
                self.assertTrue(marker["created_at"])
                self.assertEqual(Path(os.environ["PHARMARADAR_HOME"]), home)

                store = Store(home, bundle_path)
                self.assertTrue(store.demo_enabled)
                self.assertEqual(store.active().name, DEMO_VERSION)
                self.assertTrue(any(row["version"] == DEMO_VERSION for row in store.packages()))

                rows = list(connections.records(store, "us_guidelines", "therapy"))
                self.assertEqual({row["details"]["icd10"] for row in rows}, {"L20", "E11"})
                self.assertTrue(all(row["details"]["country"] == "US" for row in rows))
                cohort = load_bundle(home / "cache", allow_demo_records=True)
                self.assertEqual(cohort["status"], "loaded_demo_profile")
                self.assertGreater(cohort["demo_records_loaded"], 0)
                self.assertTrue(all(row["inn"] == "retatrutide" for row in cohort["records"]))

                home_again, _ = prepare_demo()
                self.assertEqual(home_again, home)
                rows_again = list(connections.records(store, "us_guidelines", "therapy"))
                self.assertEqual({row["details"]["icd10"] for row in rows_again}, {"L20", "E11"})
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "unchanged")
                self.assertEqual(list(ordinary.iterdir()), [sentinel])

    def test_synthetic_package_is_hidden_and_blocked_in_ordinary_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "ordinary"
            store = Store(home, DEMO_DIR / "packages")
            self.assertFalse(store.demo_enabled)
            self.assertFalse(any(item["version"] == DEMO_VERSION for item in store.packages()))
            with self.assertRaises(Problem):
                store.pin(DEMO_VERSION)
            with self.assertRaises(Problem):
                store.activate(DEMO_VERSION, Job())

    def test_tampered_demo_package_is_rejected_by_existing_package_installer(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "PharmaRadar-Demo"
            home.mkdir()
            (home / ".pharmaradar-demo-profile").write_text(json.dumps({
                "schema": "pharmaradar.demo_profile.v1",
                "demo_only": True,
                "created_at": "2026-12-05T00:00:00+00:00",
            }), encoding="utf-8")
            store = Store(home, DEMO_DIR / "packages")
            archive = DEMO_DIR / "packages" / (DEMO_VERSION + ".zip")
            raw = bytearray(archive.read_bytes())
            raw[-1] ^= 0x01
            tampered = Path(temporary) / "tampered.zip"
            tampered.write_bytes(raw)
            with self.assertRaises(Problem):
                store.install(DEMO_VERSION, Job(), uploaded=tampered)


if __name__ == "__main__":
    unittest.main()

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from workspace_tests.b_http_client import TestClient

from pharmaradar.api import create_app
from pharmaradar import credentials, catalog
from pharmaradar.jobs import Job
from pharmaradar.packages import Store, Problem, digest
from pharmaradar.transfer import backup, restore


class AppTest(unittest.TestCase):
    def test_third_party_text_is_not_echoed(self):
        from pharmaradar.analysis import public_record

        source = {"description": ["password " + "test-entry"], "nctId": "example"}
        result = public_record(source)
        self.assertEqual(result["nctId"], "example")
        self.assertNotIn("test-entry", str(result))
        self.assertNotEqual(result, source)

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.home = Path(self.folder.name)
        self.app = create_app(self.home)
        manager = TestClient(self.app, base_url="http://127.0.0.1")
        self.c = manager.__enter__()
        self.addCleanup(manager.__exit__, None, None, None)
        self.headers = {"X-PharmaRadar": "1"}

    def test_local_origin_and_redaction(self):
        path = "/api/v1/credentials/OPENFDA_API_KEY"
        for headers in (
            {},
            {**self.headers, "Origin": "https://example.com"},
            {**self.headers, "Sec-Fetch-Site": "cross-site"},
            {**self.headers, "Host": "example.com"},
        ):
            self.assertEqual(self.c.put(path, json={}, headers=headers).status_code, 403)
        response = self.c.put(path, json={"value": {"sensitive": "do-not-show"}}, headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("do-not-show", response.text)
        self.assertEqual(self.c.get("/openapi.json").status_code, 200)

    def test_vault_fail_closed(self):
        with (
            patch.dict(os.environ, {credentials.ID: ""}),
            patch.object(credentials, "vault", return_value=None),
        ):
            self.assertFalse(self.c.get("/api/v1/credentials").json()[0]["editable"])
            response = self.c.put(
                "/api/v1/credentials/" + credentials.ID, json={"value": "fixture"}, headers=self.headers
            )
            self.assertEqual(response.status_code, 409)
            self.assertNotIn("fixture", response.text)
            self.assertEqual(self.c.get("/api/v1/models").json(), [])
            self.assertTrue(self.c.get("/api/v1/sources").json())
            self.assertEqual(list(self.home.iterdir()), [])

    def test_secrets_never_returned(self):
        class Memory:
            value = None

            def get_password(self, *args):
                return self.value

            def set_password(self, *args):
                self.value = args[-1]

            def delete_password(self, *args):
                self.value = None

        mem = Memory()
        with (
            patch.dict(os.environ, {credentials.ID: ""}),
            patch.object(credentials, "vault", return_value=mem),
        ):
            for s in ("test-input-one", "test-input-two"):
                r = self.c.put(
                    "/api/v1/credentials/" + credentials.ID, json={"value": s}, headers=self.headers
                )
                self.assertTrue(r.json()[0]["configured"])
                self.assertNotIn(s, r.text)
                self.assertEqual(mem.value, s)
            self.c.delete("/api/v1/credentials/" + credentials.ID, headers=self.headers)
            self.assertIsNone(mem.value)

    def test_unreviewed_finance_and_missing_training_data(self):
        for op in ("score", "train", "finance"):
            with patch.dict(os.environ, {"PHARMARADAR_ENGINE": str(self.home / "missing")}):
                j = self.c.post("/api/v1/jobs", json={"kind": op, "payload": {}}, headers=self.headers).json()
                for _ in range(1500):
                    row = self.c.get("/api/v1/jobs/" + j["id"]).json()
                    if row["status"] == "failed":
                        break
                    time.sleep(0.02)
                self.assertEqual(row["status"], "failed")
                self.assertIsNone(row["result"])

    def test_cancel_preserves_old_pointer(self):
        job = Job()

        def operation(j):
            j.cancel()
            j.commit(lambda: self.fail("Cancelled job was published"))

        job.run(operation, None)
        self.assertEqual(job.snapshot()["status"], "cancelled")
        self.assertFalse(job.committed)

    def test_transfer(self):
        store = Store(self.home)
        stage = self.home / "pending"
        stage.mkdir()
        file = stage / "catalog.sqlite"
        db = catalog.create(file)
        catalog.insert_molecule(db, "a", "Тест", None, 0, [], [], {"source": "test"})
        db.commit()
        db.close()
        meta = dict(
            version="ct-20200101-abc12345",
            schema=catalog.SCHEMA,
            dependencies=[],
            models=[],
            installed_bytes=file.stat().st_size,
            files={"catalog.sqlite": dict(bytes=file.stat().st_size, sha256=digest(file))},
        )
        store.finish(stage, meta, Job())
        receipt = backup(store, meta["version"], Job())
        archive = store.active().with_suffix(".zip")
        with self.assertRaises(Problem):
            restore(store, archive, "0" * 64, Job())
        second = Store(self.home / "second")
        restore(second, archive, receipt["sha256"], Job())
        self.assertEqual(
            digest(second.active() / "catalog.sqlite"), meta["files"]["catalog.sqlite"]["sha256"]
        )
        with self.assertRaises(Problem):
            store.path("../other")

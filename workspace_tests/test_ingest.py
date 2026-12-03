"""Local fixtures only. No external account, model or research input required."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import gzip
import io
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from pharmaradar import ingest, ingest_files as files
from pharmaradar.jobs import Job
from pharmaradar.packages import Problem


class TestIngest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.store = SimpleNamespace(home=self.home, space=lambda size: None)
        self.file = self.home / "input"

    def send(self, source, content, date=None):
        self.file.write_bytes(content)
        return ingest.upload(self.store, source, self.file, Job(), date)

    def test_consent_and_registry(self):
        sources = ingest.sources(self.store)
        self.assertEqual(len(sources), len({s["id"] for s in sources}))
        for source in sources:
            self.assertTrue(source["terms_url"].startswith("https://"))
            self.assertIsNone(source["last"])
        with self.assertRaises(Problem):
            ingest.run(self.store, SimpleNamespace(source="fda", operation="sync", consent=False), Job())
        with self.assertRaises(Problem):
            self.send("../aact", b"")

    def test_who_remains_source(self):
        raw = b"<Trials><Trial><TrialID>example</TrialID><Source_Register>ChiCTR</Source_Register><Public_title>Example</Public_title></Trial></Trials>"
        self.send("who", gzip.compress(raw))
        rows = ingest.library(self.store, "example")["items"]
        self.assertEqual(rows[0]["source"], "who")
        self.assertEqual(rows[0]["record"]["details"]["structured"]["Source_Register"], "ChiCTR")
        with self.assertRaises(Problem):
            self.send("who", b"<!DOCTYPE Trials []>" + raw)
        self.assertEqual(ingest.library(self.store)["total"], 1)

    def test_cde_and_umin(self):
        self.send(
            "cde",
            "登记号,试验通俗题目,适应症,药物名称,试验状态\nCTR0000,Test,indication,name,status\n".encode(),
        )
        self.send(
            "umin",
            b",\n/Unique ID issued by UMIN,/Public title\nUMIN0000,Test\nC0000,Earlier\nUMIN0000_2,Test\n",
        )
        self.assertEqual(ingest.library(self.store, "Test")["total"], 3)

    def test_unverified_index_merge_and_rollback(self):
        self.send("jrct", b"id,title,date\nabc,Original,\n")
        with self.assertRaises(Problem):
            self.send("jrct", b"id,title,date\nabc,Changed,\nabc,Clash,\n")
        self.assertEqual(ingest.library(self.store, "Original")["total"], 1)
        result = self.send("jrct", b"id,title,date\nxyz,Next,\n")
        self.assertEqual(result["origin"], "user_supplied_unverified")
        self.assertEqual(result["total"], 2)

    def test_aact_date_and_traversal(self):
        stamp = "2015-01-01"
        with ZipFile(self.file, "w") as z:
            z.writestr("../studies.txt", "")
        with self.assertRaises(Problem):
            ingest.upload(self.store, "aact", self.file, Job(), stamp)
        with ZipFile(self.file, "w") as z:
            for name in files.AACT_TABLES - {"studies"}:
                z.writestr(name + ".txt", "nct_id|field\n")
            z.writestr(
                "studies.txt",
                "nct_id|study_first_posted_date|last_update_posted_date|results_first_posted_date\nNCT00000000|2015-01-02||\n",
            )
        with self.assertRaises(Problem):
            ingest.upload(self.store, "aact", self.file, Job(), stamp)
        result = ingest.upload(self.store, "aact", self.file, Job(), "2015-01-02")
        self.assertFalse(result["verified"])
        self.assertTrue((self.home / "aact/20150102_flat.zip.json").exists())

    def test_download_resumes_only_same_release(self):
        def response(code, data, headers):
            f = io.BytesIO(data)
            f.status = code
            f.headers = headers
            return f

        a = response(200, b"AB", {"ETag": '"1"', "Content-Length": "4"})
        b = response(206, b"CD", {"ETag": '"1"', "Content-Range": "bytes 2-3/4"})
        with patch.object(files, "connect", side_effect=[a, b]) as connect:
            with self.assertRaises(Problem):
                files.download(self.store, ingest.NCIT, Job(), 100)
            result = files.download(self.store, ingest.NCIT, Job(), 100)
            self.assertEqual(result.read_bytes(), b"ABCD")
            self.assertEqual(connect.call_args.kwargs["If-Range"], '"1"')

    def test_unii_pair_does_not_modify_model_inputs(self):
        date = "2015-01-01"
        with ZipFile(self.file, "w") as z:
            z.writestr("UNII_Names_1Jan2015.txt", "NAME\tTYPE\tUNII\tDISPLAY_NAME\nTest\tcn\tABC\tTest\n")
        partial = ingest.upload(self.store, "unii", self.file, Job(), date)
        self.assertIn("message", partial)
        self.assertFalse((self.home / "dictionaries").exists())
        with ZipFile(self.file, "w") as z:
            cols = ingest.unii_dictionary.RECORD_COLUMNS
            data = ["ABC", "Test"] + [""] * (len(cols) - 2)
            z.writestr("UNII_Records_1Jan2015.txt", "\t".join(cols) + "\n" + "\t".join(data) + "\n")
            z.writestr("Legacy UNIIs.txt", "Legacy UNII\tUNII\tPT\n")
        done = ingest.upload(self.store, "unii", self.file, Job(), date)
        self.assertEqual(done["records"], 1)
        self.assertEqual(ingest.library(self.store, "Test")["total"], 1)
        self.assertFalse((self.home / "engine").exists())

    def test_registration_workbook(self):
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Действующий"
        cols = sorted(ingest.grls.REQUIRED)
        ws.append([ingest.grls.HEADERS[k][0] for k in cols])
        ws.append(["Example-" + k for k in cols])
        wb.save(self.file)
        wb.close()
        with self.assertRaises(Problem):
            ingest.upload(self.store, "grls", self.file, Job())
        self.assertEqual(ingest.upload(self.store, "grls", self.file, Job(), "2020-01-01")["records"], 1)

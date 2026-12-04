"""Full workspace transaction contract; no network or real GRLS data."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from openpyxl import Workbook
from pharmaradar import connections, ingest, ru_sources
from pharmaradar.grls_archive import STATUS
from pharmaradar.jobs import Job
from pharmaradar.packages import Store

STAMP = "2000-01-02"


def xlsx(*, label="Sheet", valid=True):
    wb = Workbook()
    ws = wb.active
    ws.title = label
    ws.append(["Номер РУ", "Дата регистрации", "Держатель РУ", "Торговое наименование",
               "МНН" if valid else "Unknown"])
    ws.append(["SYNTHETIC", STAMP, "SYNTHETIC", "SYNTHETIC", "AlphaDrug"])
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class WorkspaceArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))

    def make(self, valid=True):
        path = self.store.home / "grls.zip"
        with ZipFile(path, "w") as z:
            for member in STATUS:
                z.writestr(f"grls{STAMP}-1-{member}.xlsx",
                           xlsx(valid=valid or member != "Выдано_по_правилам_ЕАЭС"))
        return path

    def test_active_legacy_and_four_status_dossier_and_rollback(self):
        active = self.store.home / "grls.xlsx"
        active.write_bytes(xlsx(label="Действующий"))
        ingest.upload(self.store, "grls", active, Job(), date=STAMP)
        old = connections.grls_adapter(self.store)
        self.assertEqual(len(old("AlphaDrug")["products"]), 1)
        before = ru_sources.collect("AlphaDrug", grls_lookup=old, normalize=connections.key)
        self.assertEqual(len(before["registration"]["records"]), 1)
        self.assertEqual(len(before["registration"]["unchecked_statuses"]), 3)

        ingest.upload(self.store, "grls", self.make(), Job(), date=STAMP)
        lookup = connections.grls_adapter(self.store)
        snap = lookup("AlphaDrug")
        self.assertEqual(len(snap["products"]), 1)
        self.assertEqual(len(snap["status_products"]), 4)
        result = ru_sources.collect("AlphaDrug", grls_lookup=lookup, normalize=connections.key)
        self.assertEqual(len(result["registration"]["records"]), 4)
        self.assertFalse(result["finance_ready"])

        with self.assertRaises(ValueError):
            ingest.upload(self.store, "grls", self.make(valid=False), Job(), date=STAMP)
        after = connections.grls_adapter(self.store)("AlphaDrug")
        self.assertEqual(after["receipt"], snap["receipt"])
        self.assertEqual(len(after["status_products"]), 4)


if __name__ == "__main__":
    unittest.main()

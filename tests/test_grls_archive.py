"""Synthetic four-status archive fixtures; no actual GRLS data."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from openpyxl import Workbook

from pharmaradar.grls_archive import STATUS, archive_rows
from pharmaradar.ru_sources import registration

STAMP = "2000-01-02"


def workbook(tab="Sheet", empty=False, bad_header=False):
    wb = Workbook()
    ws = wb.active
    ws.title = tab
    ws.append(["Номер РУ", "Дата регистрации", "Держатель РУ", "Торговое наименование",
               "МНН" if not bad_header else "Unknown"])
    if not empty:
        ws.append(["SYNTHETIC", STAMP, "SYNTHETIC", "SYNTHETIC", "AlphaDrug"])
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "grls.zip"

    def make(self, *, missing=None, mixed=None, empty=None, bad_header=None, duplicate=False, unsafe=False):
        with ZipFile(self.path, "w") as z:
            for status in STATUS:
                if status == missing:
                    continue
                stamp = "2000-01-03" if status == mixed else STAMP
                name = f"grls{stamp}-1-{status}.xlsx"
                raw = workbook(empty=status == empty, bad_header=status == bad_header)
                z.writestr(name, raw)
                if duplicate and status == "Действующий":
                    z.writestr("copy/" + name, raw)
            if unsafe:
                z.writestr("../bad.txt", b"x")

    def test_four_categories(self):
        self.make()
        rows = list(archive_rows(self.path, STAMP))
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["details"]["registration_status"] for r in rows}, set(STATUS.values()))
        self.assertEqual(len({r["id"] for r in rows}), 4)
        self.assertTrue(all(r["details"]["row"] == 2 and len(r["details"]["workbook_sha256"]) == 64 for r in rows))

    def test_reject_bad_archives(self):
        key = next(iter(STATUS))
        for opts in (dict(missing=key), dict(mixed=key), dict(empty=key), dict(bad_header=key),
                     dict(duplicate=True), dict(unsafe=True)):
            with self.subTest(opts=opts):
                self.make(**opts)
                with self.assertRaises(ValueError):
                    list(archive_rows(self.path, STAMP))

    def snapshot(self):
        self.make()
        rows = list(archive_rows(self.path, STAMP))
        products = [dict(inn=x["details"]["inn"], registration=x["details"]["certificate"],
                         product=x["title"], status=x["details"]["sheet"], source_row=x["details"]["row"],
                         receipt="receipt", snapshot_date=STAMP, archive_member=x["details"]["archive_member"],
                         workbook_tab=x["details"]["workbook_tab"], workbook_sha256=x["details"]["workbook_sha256"],
                         registration_status=x["details"]["registration_status"]) for x in rows]
        return dict(status="snapshot_parsed", as_of=STAMP, sha256="a"*64, receipt="receipt",
                    products=products[:1], status_products=products,
                    coverage=dict(rows_scanned=1,status_rows_scanned=4,status_counts={r["status"]:1 for r in products}))

    def test_dossier_statuses_and_conflicting_certificate(self):
        snap = self.snapshot()
        r = registration("AlphaDrug", lambda _:snap, str.casefold, STAMP)
        self.assertEqual(r["status"], "found")
        self.assertEqual(len(r["records"]), 4)
        self.assertEqual(r["unchecked_statuses"], [])
        self.assertTrue(all(x["review_status"] == "needs_manual_review" for x in r["records"]))
        self.assertFalse(r["source"]["legal_currentness_verified"])

    def test_no_match_is_bounded(self):
        snap = self.snapshot()
        snap["products"] = snap["status_products"] = []
        r = registration("BetaDrug", lambda _:snap, str.casefold, STAMP)
        self.assertEqual(r["status"], "not_found_in_checked_snapshot")
        self.assertEqual(r["coverage"], "partial")

    def test_member_provenance_missing(self):
        snap = self.snapshot()
        snap["status_products"][1]["workbook_sha256"] = None
        r = registration("AlphaDrug", lambda _:snap, str.casefold, STAMP)
        self.assertEqual(r["status"], "needs_manual_review")
        self.assertEqual(r["records"], [])


if __name__ == "__main__":
    unittest.main()

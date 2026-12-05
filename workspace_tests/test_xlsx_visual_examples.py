"""Create reproducible before/after XLSX files for visual QA of the dossier summary."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pharmaradar.api import create_app
from pharmaradar.jobs import Job

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "workspace_tests"))

def _standard_export(result):
    class Queue:
        def __init__(self):
            self.job = Job()
            self.job.state.update(status="done", result=result)

        def get(self, ident):
            return self.job

        def close(self):
            return None

    with patch("pharmaradar.api.jobs.Queue", Queue), tempfile.TemporaryDirectory() as home:
        with TestClient(create_app(home), base_url="http://127.0.0.1") as client:
            response = client.get("/api/v1/jobs/example/result.xlsx")
            assert response.status_code == 200
            assert "spreadsheetml.sheet" in response.headers["content-type"]
            assert response.content.startswith(b"PK")
            return response.content


def _values(workbook):
    return {
        sheet.title: tuple(tuple(row) for row in sheet.iter_rows(values_only=True))
        for sheet in workbook.worksheets
    }


def _digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    output = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "xlsx-visual-review"
    output.mkdir(parents=True, exist_ok=True)
    fixtures = runpy.run_path(str(ROOT / "workspace_tests" / "test_commercial_export.py"))
    result = fixtures["preliminary_with_revenue_contract"]()
    # Include a separately approved case so the review workbook also carries
    # both expert confirmations and their original SHA-256 digests.
    result["schema"] = "pharmaradar.commercial.scenarios.v1"
    result["cases"] = {"base": fixtures["approved_case"]()}

    payload = _standard_export(result)
    before = load_workbook(BytesIO(payload))
    after = load_workbook(BytesIO(payload))
    before_summary = before["Итог"]
    after_summary = after["Итог"]
    header_row = next(
        row for row in range(1, after_summary.max_row + 1)
        if after_summary.cell(row, 1).value == "Показание"
        and after_summary.cell(row, 5).value == "Выручка"
    )
    end_row = after_summary.max_row
    expected_filter = f"A{header_row}:K{end_row}"

    # Recreate the exact pre-fix layout: columns C:K were created only when the
    # revenue table was appended, so Excel left them at its 13-character default.
    for letter in "CDEFGHIJK":
        before_summary.column_dimensions[letter].width = 13.0
    before_summary.auto_filter.ref = before_summary.dimensions

    assert after_summary.auto_filter.ref == expected_filter
    assert _values(before) == _values(after), "Before/after examples must preserve every cell value"
    revenue_rows = list(after_summary.iter_rows(
        min_row=header_row + 1, max_row=end_row, min_col=1, max_col=11, values_only=True
    ))
    assert [row[4] for row in revenue_rows] == [100000, 200000, 300000]
    assert [row[6] for row in revenue_rows] == ["Сценарное допущение"] * 3

    approvals = list(after["Подтверждения"].iter_rows(min_row=2, values_only=True))
    assert any(row[2] == "Идентичность" and row[3] == "Подтверждено"
               and row[4] == "reviewer A" and row[6] == "b" * 64 for row in approvals)
    assert any(row[2] == "Коммерческие предпосылки" and row[3] == "Подтверждено"
               and row[4] == "reviewer B" and row[6] == "c" * 64 for row in approvals)

    before_path = output / "before-layout-fix.xlsx"
    after_path = output / "after-layout-fix.xlsx"
    before.save(before_path)
    after.save(after_path)

    widths_before = ", ".join(f"{letter}=13.0" for letter in "CDEFGHIJK")
    widths_after = ", ".join(
        f"{letter}={after_summary.column_dimensions[letter].width:g}" for letter in "CDEFGHIJK"
    )
    readme = (
        "# PharmaRadar XLSX visual QA examples\n\n"
        "Synthetic regression fixture only; not market data or a clinical recommendation.\n\n"
        f"- Report: commercial dossier export\n"
        f"- Sheet: Итог\n"
        f"- Affected range: Итог!C{header_row}:K{end_row}\n"
        f"- Revenue table: Итог!A{header_row}:K{end_row}\n"
        f"- Before widths: {widths_before}\n"
        f"- After widths: {widths_after}\n"
        f"- Before AutoFilter: {before_summary.auto_filter.ref}\n"
        f"- After AutoFilter: {after_summary.auto_filter.ref}\n"
        "- Scenario revenue values (column E) remain 100000 / 200000 / 300000; "
        "statuses (column G) remain Сценарное допущение.\n"
        "- Подтверждения retains reviewer A / identity and reviewer B / commercial "
        "approval, including the original SHA-256 digests.\n"
        "- The before file is the same export payload with only the pre-fix widths and "
        "filter range restored; all worksheet cell values are asserted identical.\n\n"
        f"- Before SHA-256: { _digest(before_path) }\n"
        f"- After SHA-256: { _digest(after_path) }\n"
    )
    (output / "README.md").write_text(readme, encoding="utf-8")
    print(readme)


if __name__ == "__main__":
    main()

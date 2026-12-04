"""Bounded import of the four GRLS status XLSX files specified on 2026-09-01."""
from datetime import date
from hashlib import sha256
from io import BytesIO
from itertools import chain, islice
from pathlib import PurePosixPath
import re
from zipfile import ZipFile
from openpyxl import load_workbook
from radar import ru_registration as grls

MIB = 1024**2
STATUS = {
    "Действующий": "listed_active",
    "Действует_на_подтверждении_государственной_регистрации": "listed_pending_confirmation",
    "Действует_в_иностранных_упаковках": "listed_foreign_packaging",
    "Выдано_по_правилам_ЕАЭС": "listed_eaeu_rules",
}
NAMES = {k.replace("_", " "): v for k, v in STATUS.items()}
MEMBER = re.compile(r"grls(\d{4}-\d{2}-\d{2})-1-(.+)\.xlsx")


def check_zip(z, *, members, total, ratio=300):
    parts = z.infolist()
    if len(parts) > members or sum(p.file_size for p in parts) > total:
        raise ValueError("archive exceeds bounds")
    for p in parts:
        path = PurePosixPath(p.filename)
        if (p.flag_bits & 1 or "\\" in p.filename or path.is_absolute() or ".." in path.parts
                or p.file_size > max(1, p.compress_size) * ratio):
            raise ValueError("unsafe archive member")
    if len({p.filename for p in parts}) != len(parts):
        raise ValueError("duplicate archive member")
    return parts


def archive_rows(path, stamp):
    """All four same-date files or reject the transaction. No extraction to disk."""
    if date.fromisoformat(stamp) > date.today():
        raise ValueError("future snapshot")
    with ZipFile(path) as archive:
        parts = check_zip(archive, members=32, total=256*MIB)
        selected = {}
        for part in parts:
            if part.is_dir():
                continue
            match = MEMBER.fullmatch(PurePosixPath(part.filename).name)
            if not match or match[2] not in STATUS:
                # Extra files are not interpreted as registration evidence.
                continue
            if match[1] != stamp or match[2] in selected:
                raise ValueError("mixed dates or duplicate status")
            selected[match[2]] = part
        if set(selected) != set(STATUS):
            raise ValueError("all four specified GRLS status files required")
        for member, status in STATUS.items():
            part = selected[member]
            raw = archive.read(part)
            digest = sha256(raw).hexdigest()
            with ZipFile(BytesIO(raw)) as nested:
                check_zip(nested, members=200, total=256*MIB)
            wb = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                label = member.replace("_", " ")
                if label in wb.sheetnames:
                    tab = label
                elif member in wb.sheetnames:
                    tab = member
                elif len(wb.sheetnames) == 1 and wb.sheetnames[0].replace("_", " ") not in NAMES:
                    # Filename is the documented status; internal sheet layout must still validate.
                    tab = wb.sheetnames[0]
                else:
                    raise ValueError("ambiguous or contradictory workbook tab")
                ws = wb[tab]
                if (ws.max_column or 0) > 256 or (ws.max_row or 0) > 1_000_000:
                    raise ValueError("workbook dimensions exceed bounds")
                rows = enumerate(ws.values, 1)
                top = list(islice(rows, 20))
                columns = {}
                for n, row in top:
                    columns = grls.find_columns([(n, row)])
                    if columns:
                        break
                if not columns:
                    raise ValueError("unrecognized GRLS headers")
                count = 0
                for i, row in chain(top[n:], rows):
                    fields = {k: grls.value_at(row, j) for k, j in columns.items()}
                    if not any(fields.values()):
                        continue
                    if not all(fields.get(k) for k in ("certificate", "trade_name", "inn", "holder")):
                        raise ValueError("incomplete GRLS record")
                    count += 1
                    yield dict(id=f"{label}:{i}", title=fields["trade_name"], kind="registration", url=grls.PORTAL,
                               details=dict(sheet=label, row=i, archive_member=part.filename, workbook_tab=tab,
                                            workbook_sha256=digest, registration_status=status, **fields))
                # An empty status file is not accepted as a complete snapshot until its format is verified.
                if not count:
                    raise ValueError("empty status workbook; manual review required")
            finally:
                wb.close()

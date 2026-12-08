"""Read the dated Russian catalog and the actual document; cover OCR is never therapy evidence."""

from functools import lru_cache
import hashlib
import io
import os
import re
from pathlib import Path
import subprocess
import tempfile

from radar import ru_guideline_discovery as discovery, ru_guideline_extract as extract, ru_pdf_identity
from . import connections, library_files
from .network import now

# Windows has a local PDF renderer and can have the Russian OCR language pack.
# Fixed script, never interpolate document text or a path in executable code.
COVER = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$methods=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
function Await($op, $t) {
    if ($t) {
        $method=($methods | Where-Object { $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name.StartsWith('IAsyncOperation') })[0].MakeGenericMethod($t)
    } else {
        $method=($methods | Where-Object { !$_.IsGenericMethod })[0]
    }
    $task=$method.Invoke($null,@($op))
    $task.Wait(-1) | Out-Null
    if ($t) { $task.Result }
}
$file=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$pdf=[Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime]
$decoder=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$ocr=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$lang=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]::new('ru')
$engine=$ocr::TryCreateFromLanguage($lang)
$document=Await ($pdf::LoadFromFileAsync((Await ($file::GetFileFromPathAsync($env:RADAR_COVER)) $file))) $pdf
$page=$document.GetPage(0)
$stream=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]::new()
$options=[Windows.Data.Pdf.PdfPageRenderOptions,Windows.Data.Pdf,ContentType=WindowsRuntime]::new()
$options.DestinationHeight=2200
Await ($page.RenderToStreamAsync($stream,$options)) $null
$stream.Seek(0)
$d=Await ($decoder::CreateAsync($stream)) $decoder
$image=Await ($d.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
$r=Await ($engine.RecognizeAsync($image)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
$r.Text
"""


def read_pages(raw, doc):
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(raw))
        if reader.is_encrypted or len(reader.pages) > 600:
            raise ValueError("Защищённый или слишком большой документ")
        pages = [(p.extract_text() or "").replace("\uf0b7", "•") for p in reader.pages]
    except PdfReadError:
        raise ValueError("Ошибка формата PDF") from None
    identity, cover = ru_pdf_identity.recover_title(doc, raw, pages, extract.title_identity)
    if identity["status"] != "found" and os.name == "nt":
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            path = Path(work) / "cover.pdf"
            path.write_bytes(raw)
            try:
                exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
                for height in (1600, 1400, 2200, 2800):
                    result = subprocess.run(
                        [exe, "-NoProfile", "-NonInteractive", "-Command", COVER.replace("2200", str(height))],
                        capture_output=True,
                        timeout=30,
                        env={**os.environ, "RADAR_COVER": str(path)},
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                    if result.returncode:
                        break
                    text = result.stdout.decode("utf-8", "replace")
                    match = extract.title_identity(doc, [text])
                    if (
                        match["status"] != "found"
                        and extract.norm(doc["title"]) in extract.norm(text)
                        and "утверждено" in extract.norm(text)
                    ):
                        body = extract.norm(" ".join(pages[:30]))
                        codes = set(discovery.ICD.findall(body.upper())) & set(doc.get("matched_codes", []))
                        if codes and re.search(r"клиническ\w+\s+рекомендац", body):
                            match = dict(
                                status="found",
                                basis="exact_cover_title_approval_and_body_icd",
                                codes=sorted(codes),
                                pdf_page=1,
                            )
                    identity["attempts"].append(
                        dict(method="windows_ocr_ru", height=height, status=match["status"])
                    )
                    if match["status"] == "found":
                        cover = [text]
                        identity = dict(
                            match, method="windows_ocr_ru", cover_text_only=True, attempts=identity["attempts"]
                        )
                        break
            except (OSError, subprocess.SubprocessError):
                pass
    identity["edition"] = extract.edition_fields(cover)
    return pages, identity


@lru_cache(maxsize=2)
def lexicon(home, receipt):
    from types import SimpleNamespace

    store = SimpleNamespace(home=home)
    names = {}
    for row in connections.records(store, "grls", "registration"):
        d = row["details"]
        if d.get("inn"):
            names.setdefault(
                d["inn"], dict(sheet=d["sheet"], row=d["row"], registration_number=d["certificate"])
            )
    # A local CT spelling is not proof of a Russian INN.
    return extract.lexicon_from_names(names), dict(
        source="GRLS", receipt=receipt, count=len(names), status="found" if names else "not_installed"
    )


def check_pdf(store, net, doc, local, *, name_index=None):
    code = doc["locator"]["code_version"]
    net.job.progress("Рекомендации РФ · " + code + " · " + doc["title"][:100])

    def validate(raw, meta):
        if not discovery.official(meta.get("final", doc["url"])) or not raw.startswith(b"%PDF-"):
            raise ValueError("Источник не вернул официальный PDF")

    if code in local:
        raw = library_files.file(store, local[code]).read_bytes()
        ref = dict(
            sha256=hashlib.sha256(raw).hexdigest(),
            url=doc["url"],
            receipt=local[code]["receipt"],
            status="library",
        )
        net.note(code, ref)
    else:
        raw, ref = net.read(doc["url"], validate, ttl=7 * 86400)
    receipt = dict(sha256=ref["sha256"], source=ref, checked_at=now(), user_supplied=code in local)
    pages, identity = read_pages(raw, doc)
    receipt.update(title_identity=identity, edition_metadata=identity["edition"], page_count=len(pages))
    if identity["status"] != "found":
        return dict(
            status="needs_manual_review",
            reason="Не удалось подтвердить заголовок. Для скана нужен OCR обложки.",
            extraction=receipt,
            evidence=[],
        )
    try:
        names, receipt["grls"] = lexicon(store.home, connections.status(store, "grls").get("receipt"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        names, receipt["grls"] = {}, dict(source="GRLS", status="source_unavailable",
                                          reason=type(exc).__name__, scope="Independent class extraction remains available.")
    # A wrapped line beginning "приложение для ..." (a software application)
    # is not an appendix heading. Require an isolated appendix letter/number.
    from .network import bind

    stop = re.compile(
        extract.STOP.pattern.replace(r"Приложение\s+[А-ЯA-Z]", r"Приложение\s+[А-ЯA-Z]\d*(?!\w)"), re.I
    )
    parser = bind(extract.extract_pages, treatment_pages=bind(extract.treatment_pages, STOP=stop))
    rows, counts = parser(pages, doc, names, receipt, name_index=name_index)
    receipt.update(counts)
    return dict(status="found_pdf", extraction=receipt, evidence=rows)


def russian(store, selected, net, *, name_index=None):
    loaded = library_files.catalog_loader(store, net)
    rows, mapping, _, _ = loaded[0]
    docs = discovery.select(selected, rows, mapping)
    local = {r["details"]["document"]: r for r in connections.records(store, "ru_guidelines", "guideline_pdf")}
    # One latest edition per series, plus every edition explicitly uploaded.
    ids = set()
    seen = set()
    for d in docs:
        code = d["locator"]["code_version"]
        series = code.split("_")[0]
        if code in local or series not in seen and len(seen) < 8:
            ids.add(code)
            seen.add(series)
    # Reuse B's scope, candidate, polarity and modality safeguards for each edition.
    reports = []
    for d in docs:
        code = d["locator"]["code_version"]
        if code not in ids:
            continue
        part = (([r for r in rows if r[mapping["identity"]] == code], *loaded[0][1:]), loaded[1])

        def check(doc):
            try:
                return check_pdf(store, net, doc, local, name_index=name_index)
            except (OSError, ValueError, KeyError) as exc:
                return dict(status="source_unavailable", reason=str(exc)[:180], evidence=[])

        report = discovery.discover_ru(selected, loader=lambda: part, check=check)
        reports.append(report)
        if report["documents"]:
            d.update(report["documents"][0])
            if code in local:
                d["access"] = "user_supplied_pdf"
            if d["official_pdf_check"]["status"] == "source_unavailable":
                d["status"] = "source_unavailable"
    info = dict(
        source="Рекомендации РФ",
        url=discovery.DATASET,
        status="found" if docs else "not_found_in_checked_search",
        checked_at=now(),
        sha256=loaded[0][2],
        catalog=len(rows),
        matched=len(docs),
        checked=len(ids),
        scope="До 8 серий и все загруженные редакции",
        grls=bool(connections.status(store, "grls")),
        directive_name_reference=name_index.receipt if name_index is not None else {"status":"not_requested"},
    )
    items = {
        k: [x for report in reports for x in report.get(k, [])]
        for k in (
            "guideline_evidence",
            "modality_evidence",
            "guideline_candidates",
            "related_document_evidence",
        )
    }
    return dict(documents=docs, discovery=dict(sources=[info]), **items)

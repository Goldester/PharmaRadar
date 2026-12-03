"""Bounded alternate front-page text extraction. OCR is a last resort, cover only."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

def run(args,timeout=20):
    result=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=True)
    if len(result.stdout)>500_000: raise ValueError("Cover text exceeds limit")
    return result.stdout.decode("utf-8",errors="replace")

def recover_title(doc,raw,pages,identity_fn,*,runner=run):
    """Return evidence of exact identity, never use OCR text for a drug directive.
    Only the first two physical pages, only after ordinary text has failed.
    """
    attempts=[]
    def check(candidate,method):
        evidence=identity_fn(doc,candidate)
        attempts.append(dict(method=method,status=evidence["status"],
                             text_sha256=[hashlib.sha256(p.encode()).hexdigest() for p in candidate]))
        if evidence["status"]=="found":
            evidence.update(method=method,attempts=attempts,cover_text_only=True)
            return evidence,candidate
        return None
    result=check(pages[:5],"pypdf")
    if result: return result
    with tempfile.TemporaryDirectory(prefix="radar-cover-") as tmp:
        root=Path(tmp); pdf=root/"source.pdf"; pdf.write_bytes(raw)
        if shutil.which("pdftotext"):
            try:
                text=runner(["pdftotext","-f","1","-l","2","-layout",str(pdf),"-"])
                result=check(text.split("\f")[:2],"poppler_layout")
                if result: return result
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                attempts.append(dict(method="poppler_layout",status="source_unavailable",reason=type(exc).__name__))
        else:
            attempts.append(dict(method="poppler_layout",status="tool_unavailable"))
        if shutil.which("pdftoppm") and shutil.which("tesseract"):
            candidate=[]
            for n in range(1,min(2,len(pages))+1):
                try:
                    prefix=root/f"cover-{n}"
                    runner(["pdftoppm","-f",str(n),"-l",str(n),"-r","200","-scale-to","2200","-singlefile","-png",str(pdf),str(prefix)],timeout=20)
                    candidate.append(runner(["tesseract",str(prefix)+".png","stdout","-l","rus+eng","--psm","6"],timeout=25))
                except (OSError,ValueError,subprocess.SubprocessError) as exc:
                    candidate.append("")
                    attempts.append(dict(method="tesseract_cover",pdf_page=n,status="source_unavailable",reason=type(exc).__name__))
                result=check(candidate,"tesseract_cover")
                if result: return result
        else:
            attempts.append(dict(method="tesseract_cover",status="tool_unavailable"))
    return dict(status="needs_manual_review",reason="Exact cover identity not established after available bounded methods",attempts=attempts),pages[:5]

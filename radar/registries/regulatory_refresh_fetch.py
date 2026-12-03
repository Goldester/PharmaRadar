"""Capture publicly downloadable regulatory files, recording inaccessible sources."""

import argparse
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from lxml import html

from radar.registries.regulatory_refresh import atomic, iso, notice_info, sha

FDA = "https://www.fda.gov/media/89850/download?attachment="
FDA_LANDING = "https://www.fda.gov/drugs/drug-approvals-and-databases/drugsfda-data-files"
JP = "https://www.pmda.go.jp/review-services/drug-reviews/review-information/p-drugs/0010.html"
CN = "https://www.smei.net.cn/news/noticeList.do"
DOMAINS = {"www.fda.gov", "www.pmda.go.jp", "www.smei.net.cn", "smei.net.cn", "www.nmpa.gov.cn"}


def fetch(url):
    addr = urlsplit(url)
    if addr.scheme != "https" or addr.hostname not in DOMAINS:
        raise ValueError("Expected HTTPS URL at the publisher")
    with urlopen(Request(url, headers={"User-Agent": "ATMG-PharmaRadar/1.0 (public regulatory files)"}), timeout=35) as res:
        raw = res.read(40_000_001)
        if len(raw) > 40_000_000:
            raise ValueError("Unexpectedly large source document")
        return raw


def store(folder, raw, ext):
    key = sha(raw)
    name = key + ext
    path = folder / name
    if path.exists():
        if sha(path.read_bytes()) != key:
            raise ValueError("Corrupt existing source blob")
        return name, key
    fd, tmp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return name, key


def links(raw, base):
    tree = html.fromstring(raw.decode("utf8"))
    return [(urljoin(base, a.get("href")), " ".join(a.text_content().split())) for a in tree.xpath("//a[@href]")]


def capture(start, through, dest):
    iso(start), iso(through)
    if start > through:
        raise ValueError("Invalid date window")
    now = datetime.now(timezone.utc)
    stamp = now.date().isoformat()
    source, issues, discovery = [], [], []
    dest.mkdir(parents=True, exist_ok=True)

    def binary(org, url, ext, **metadata):
        raw = fetch(url)
        if not raw.startswith(b"PK"):
            raise ValueError("Publisher returned non-ZIP content")
        fn, h = store(dest, raw, ext)
        return dict(regulator=org, url=url, file=fn, sha256=h, observed_on=stamp, **metadata)

    def listing(url):
        raw = fetch(url)
        fn, h = store(dest, raw, ".html")
        discovery.append(dict(url=url, file=fn, sha256=h))
        return raw

    try:
        source.append(binary("FDA", FDA, ".zip", landing_url=FDA_LANDING))
    except (OSError, ValueError) as exc:
        issues.append(dict(regulator="FDA", url=FDA, reason=str(exc)))
    try:
        candidates = links(listing(JP), JP)
        def fy(s):
            return int(s[:4]) - (int(s[5:7]) < 4)
        for year in range(fy(start), fy(through)+1):
            pages = {u for u,t in candidates if t == f"{year}年度"}
            if len(pages) != 1:
                raise ValueError(f"Expected one fiscal-year listing for {year}")
            page = pages.pop()
            docs = {u for u,_ in links(listing(page), page) if urlsplit(u).path.lower().endswith(".xlsx")}
            if len(docs) != 1:
                raise ValueError(f"Expected one public XLSX link for {year}")
            source.append(binary("PMDA", docs.pop(), ".xlsx", landing_url=page))
    except (OSError, ValueError) as exc:
        issues.append(dict(regulator="PMDA", url=JP, reason=str(exc)))
    try:
        listed = links(listing(CN), CN)
        notices = sorted({u for u,t in listed if "个药品注册证书" in t and "关于注销" in t})
        if not any("noticeDetail" in u for u,t in listed):
            raise ValueError("No recognized bulletin links on index")
        for url in notices:
            try:
                raw = fetch(url)
                meta = notice_info(raw)
                if any(start <= meta[field] <= through for field in ("decision", "published")):
                    name, h = store(dest, raw, ".html")
                    source.append(binary("NMPA", meta["annex"], ".docx", notice_url=url, notice_file=name, notice_sha256=h))
            except (OSError, ValueError) as exc:
                issues.append(dict(regulator="NMPA", url=url, reason=str(exc)))
        if not any(s["regulator"] == "NMPA" for s in source):
            issues.append(dict(regulator="NMPA", url=CN, reason="No supplied-period notice on the single discovery page; national coverage unknown"))
    except (OSError, ValueError) as exc:
        issues.append(dict(regulator="NMPA", url=CN, reason=str(exc)))
    manifest = dest / ("sources_" + now.strftime("%Y%m%dT%H%M%S%fZ") + ".json")
    atomic(manifest, dict(captured_at=now.isoformat(), discovery=discovery, sources=source, issues=issues))
    return manifest, issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", required=True)
    parser.add_argument("--through", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest, issues = capture(args.start, args.through, args.out)
    print(manifest)
    for issue in issues:
        print(issue["regulator"], issue["reason"])

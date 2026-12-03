"""Japanese approval decisions and bilingual PMDA assessment reports."""
import calendar
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from lxml import html

from radar.evidence.source_library import digest, get, write_blob
from radar.registries.regulatory_refresh import atomic, pmda
from radar.registries.regulatory_refresh_fetch import JP, links

REPORTS = {
    "drug": "https://www.pmda.go.jp/english/review-services/reviews/approved-information/drugs/0001.html",
    "regenerative": "https://www.pmda.go.jp/english/review-services/reviews/approved-information/0004.html",
}
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTH = re.compile(r"\b(" + "|".join(MONTHS) + r")\.?\s*,?\s*(20\d{2})\b", re.I)
DAY = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2}),\s*(20\d{2})\b", re.I)


def official(base, href):
    url = urljoin(base, href)
    if urlsplit(url).scheme != "https" or urlsplit(url).netloc != "www.pmda.go.jp":
        raise ValueError("Unexpected PMDA document URL: " + url)
    return url


def fiscal(day):
    value = date.fromisoformat(day)
    return value.year - (value.month < 4)


def single(urls, label):
    if len(urls) != 1:
        raise ValueError(f"Expected one {label}, found {len(urls)}")
    return urls.pop()


def capture(folder, url, extension, documents):
    raw, _ = get(url)
    key = write_blob(folder, raw, extension)
    documents.append(dict(url=url, sha256=key, format=extension.lstrip(".")))
    return raw, key


def review_rows(raw, base, category):
    table = html.fromstring(raw.decode("utf-8"))
    output = {}
    for tr in table.xpath("//tr[td]"):
        cells = tr.xpath("./td|./th")
        documents = []
        for cell in cells:
            for anchor in cell.xpath(".//a[@href]"):
                label = " ".join(anchor.text_content().split())
                lang = re.match(r"(English|Japanese)\b", label, re.I)
                if lang and ".pdf" in anchor.get("href").lower():
                    documents.append(dict(language=lang[1], url=official(base, anchor.get("href"))))
        if not documents:
            continue
        values = [" ".join(c.text_content().split()) for c in cells]
        if len(values) < 3:
            raise ValueError("Unrecognized PMDA report row: " + repr(values))
        # Some time-limited products later received a refusal, with a full date in the notes.
        date_text = values[2]
        full, month = DAY.search(date_text), MONTH.search(date_text)
        if full:
            start = end = date(int(full[3]), MONTHS[full[1].lower()], int(full[2])).isoformat()
        elif month:
            year, m = int(month[2]), MONTHS[month[1].lower()]
            start = date(year, m, 1).isoformat()
            end = date(year, m, calendar.monthrange(year, m)[1]).isoformat()
        else:
            raise ValueError("Unrecognized PMDA review date: " + repr(values))
        stable = [category, values[0], values[1], date_text]
        key = "review-" + digest(json.dumps(stable, ensure_ascii=False).encode())
        item = dict(id=key, kind="review", since=start, until=end, title=values[0] + " · " + values[1],
                    body=date_text, url=base, details=dict(product=values[0], ingredient=values[1],
                    category=category, date_precision="day" if full else "month", documents=documents))
        if key in output and output[key] != item:
            raise ValueError("Conflicting PMDA review rows: " + repr(stable))
        output[key] = item
    if not output:
        raise ValueError("Could not find any review reports at " + base)
    return list(output.values())


def cache_pdf(folder, url):
    cache = folder / "pmda-urls" / (digest(url.encode()) + ".json")
    previous = json.loads(cache.read_text("utf-8")) if cache.exists() else {}
    key = previous.get("sha256", "")
    path = folder / "blobs" / key[:2] / (key + ".pdf")
    valid = bool(key and path.is_file() and digest(path.read_bytes()) == key)
    today = datetime.now(timezone.utc).date().isoformat()
    if valid and previous.get("checked") == today:
        return key
    headers = {}
    if valid:
        if previous.get("etag"):
            headers["If-None-Match"] = previous["etag"]
        if previous.get("modified"):
            headers["If-Modified-Since"] = previous["modified"]
    try:
        raw, response = get(url, headers=headers)
    except HTTPError as exc:
        if exc.code != 304 or not valid:
            raise
    else:
        if not raw.lstrip().startswith(b"%PDF-"):
            raise ValueError("Expected PDF at " + url)
        key = write_blob(folder, raw, ".pdf")
        previous = dict(url=url, sha256=key, etag=response.get("ETag"), modified=response.get("Last-Modified"))
    atomic(cache, dict(previous, checked=today))
    return key


def collect_pmda(folder: Path, start, end, *, attachments_enabled=True):
    documents, rows = [], []
    raw, _ = capture(folder, JP, ".html", documents)
    index = links(raw, JP)
    for year in range(fiscal(start), fiscal(end) + 1):
        listing = single({official(JP, u) for u, label in index if label == f"{year}年度"}, str(year))
        raw, _ = capture(folder, listing, ".html", documents)
        book = single({official(listing, u) for u, _ in links(raw, listing)
                       if urlsplit(u).path.lower().endswith(".xlsx")}, "PMDA workbook")
        raw, key = capture(folder, book, ".xlsx", documents)
        for event in pmda(raw, {"url": book}):
            day = event["decision_date"]
            if start <= day <= end:
                rows.append(dict(id=event["event_id"], kind="decision", since=day, until=day,
                                 title=event["ingredient"] + " · " + event["product"],
                                 body=event["detail"]["indication_and_notes"], url=book,
                                 details=dict(action=event["event_type"], holder=event["holder"],
                                              locator=event["locator"], sha256=key)))
    for category, url in REPORTS.items():
        raw, _ = capture(folder, url, ".html", documents)
        rows.extend(r for r in review_rows(raw, url, category) if r["since"] <= end and r["until"] >= start)
    if not attachments_enabled:
        return rows, dict(documents=documents, pdf_files={}, unavailable={}, metadata_only=True)
    attachments = [doc for row in rows for doc in row["details"].get("documents", [])]
    urls = sorted({doc["url"] for doc in attachments})
    files, unavailable = {}, {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {url: pool.submit(cache_pdf, folder, url) for url in urls}
        for url, job in jobs.items():
            try:
                files[url] = job.result()
            except (OSError, ValueError) as exc:
                unavailable[url] = str(exc)
    for doc in attachments:
        if doc["url"] in files:
            doc["sha256"] = files[doc["url"]]
        else:
            doc["error"] = unavailable[doc["url"]]
    return rows, dict(documents=documents, pdf_files=files, unavailable=unavailable)

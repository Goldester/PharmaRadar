"""Local-only, operator-authorized guideline text; candidates, not clinical advice."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

SCHEMA = "pharmaradar.authorized_guidelines.v1"
MAX_BYTES = 4_000_000
DIRECTIVE = re.compile(r"推奨|勧める|推薦|推荐|建议|不建议|recommend(?:ed|s)?\b|should\b", re.I)
QUESTION = re.compile(r"[?？]|されるか[。．]?$|すべきか[。．]?$|なにか[。．]?$|是否.*[。．]?$")
SECTION = re.compile(r"^(?:CQ\s*[\d-]+|(?:第.+章)|(?:Chapter\s+\d+))\b", re.I)
REFERENCES = re.compile(r"^(?:参考文献|引用文献|文献|References|Bibliography)\s*[:：]?$", re.I)
COHORT = re.compile(r"^(?:対象|适用人群|适用对象|Cohort|Population)\s*[:：]\s*(.+)$", re.I)
LINE = re.compile(r"第一選択|第一线|一线|first[- ]line|第二選択|第二线|二线|second[- ]line", re.I)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(raw):
    return sha256(raw).hexdigest()


def matches(text, token):
    pattern = re.escape(token)
    if token.isascii():
        pattern = r"(?<!\w)" + pattern + r"(?!\w)"
    return bool(re.search(pattern, text, re.I))


def extract(text, doc, terms):
    """Extract explicit directives in supplied text; no inferred drug/cohort/line."""
    rows, section, question, cohort = [], None, None, None
    in_references = False
    for number, raw_line in enumerate(text.splitlines(), 1):
        line = " ".join(raw_line.split())
        if not line:
            continue
        if SECTION.match(line):
            section, question, cohort, in_references = line, None, None, False
            if QUESTION.search(line):
                question = line
            continue
        if REFERENCES.fullmatch(line):
            in_references = True
            continue
        if in_references:
            continue
        if QUESTION.search(line):
            question, cohort = line, None
            continue
        scope = COHORT.fullmatch(line)
        if scope:
            cohort = scope[1]
            continue
        if len(line) > 500 or not DIRECTIVE.search(line):
            continue
        names = sorted({canonical for token, canonical in terms.items() if matches(line, token)})
        if not names:
            continue
        lines = {"first" if re.search(r"第一|一线|first", m, re.I) else "second" for m in LINE.findall(line)}
        explicit_line = next(iter(lines)) if len(lines) == 1 else None
        scope_text = cohort or question
        rows.append(dict(
            country=doc["country"], doc_id=doc["id"], source_url=doc["url"],
            locator=dict(text_line=number, fragment_sha256=digest(line.encode()), document_sha256=doc["sha256"]),
            section=section, original=line, drug_or_class=" / ".join(names), kind="candidate_mentions",
            inns=[], cohort=dict(text=scope_text, status="candidate_scope" if cohort else "question_context_not_cohort" if question else "unresolved"),
            line=explicit_line, line_status="candidate_explicit" if explicit_line else "unresolved",
            polarity=None, strength=None, subtype_applicability="not_established",
            timing=dict(status="known_only_supplied_edition", edition=doc["edition"], exact_date=None, interval=None, precision=None),
            first_inclusion=dict(status="known_only_supplied_edition", verified_edition=None, supplied_edition=doc["edition"], exact_date=None, interval=None),
            review_status="machine_extracted_needs_clinical_review", source_status="user_supplied_authorized_text",
            consumer_drug_projection_allowed=False, redistribution_allowed=False,
        ))
        if len(rows) >= 100:
            break
    return rows


def load(root, selected, country):
    """Read only approved local text listed in a hash-bound per-document manifest."""
    root = Path(root).resolve()
    result = dict(documents=[], guideline_candidates=[], discovery=dict(sources=[]))
    receipts = result["discovery"]["sources"]
    manifest = root / "manifest.json"
    if not manifest.is_file():
        return result
    try:
        if not manifest.resolve().is_relative_to(root):
            raise ValueError("manifest outside authorized directory")
        if manifest.stat().st_size > MAX_BYTES:
            raise ValueError("manifest too large")
        data = json.loads(manifest.read_bytes())
        if data.get("schema") != SCHEMA or not isinstance(data.get("documents"), list):
            raise ValueError("manifest schema")
        if len(data["documents"]) > 100:
            raise ValueError("too many documents")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        receipts.append(dict(source="authorized local guidelines", status="needs_manual_review", reason=str(exc), checked_at=now()))
        return result
    code = selected.get("code")
    for entry in data["documents"]:
        if not isinstance(entry, dict) or entry.get("country") != country or entry.get("icd10") != code:
            continue
        receipt = dict(source="authorized local guidelines", status="needs_manual_review", checked_at=now())
        receipts.append(receipt)
        try:
            for field in ("title", "organization", "edition", "url", "path", "sha256", "observed_on"):
                if not isinstance(entry.get(field), str) or not entry[field].strip():
                    raise ValueError("missing " + field)
            url = urlsplit(entry["url"])
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ValueError("invalid source URL")
            receipt["query_url"] = entry["url"]
            rights = entry.get("rights")
            if not isinstance(rights, dict) or rights.get("local_processing_allowed") is not True or not str(rights.get("basis") or "").strip():
                raise ValueError("document-specific processing permission required")
            reviewed = date.fromisoformat(rights["reviewed_on"])
            observed = date.fromisoformat(entry["observed_on"])
            if max(reviewed, observed) > date.today():
                raise ValueError("future observation or review")
            path = (root / entry["path"]).resolve()
            if not path.is_relative_to(root) or path.suffix.lower() != ".txt":
                raise ValueError("expected local UTF-8 text inside authorized directory")
            if path.stat().st_size > MAX_BYTES:
                raise ValueError("text too large")
            raw = path.read_bytes()
            if not raw or digest(raw) != entry["sha256"]:
                raise ValueError("text checksum mismatch")
            terms = entry.get("terms")
            if not isinstance(terms, dict) or not terms or len(terms) > 1000 or any(not isinstance(k, str) or not isinstance(v, str) or len(k.strip()) < 2 or not v.strip() for k, v in terms.items()):
                raise ValueError("explicit drug/class vocabulary required")
            doc = dict(id=country+":LOCAL:"+digest((entry["url"]+entry["sha256"]+code+entry["edition"]).encode())[:24],
                       country=country, title=entry["title"], organization=entry["organization"], edition=entry["edition"],
                       publication_date=entry.get("publication_date"), url=entry["url"], sha256=entry["sha256"],
                       retrieved_at=entry["observed_on"], status="needs_manual_review", coverage="partial",
                       access="user_import", full_text_status="user_supplied_text_not_fullness_verified", rights_status="operator_attested_not_independently_verified", rights_reviewed_on=reviewed.isoformat(), redistribution_allowed=False)
            rows = extract(raw.decode("utf-8-sig"), doc, terms)
            result["documents"].append(doc)
            result["guideline_candidates"].extend(rows)
            receipt.update(status="found", sha256=entry["sha256"], retrieved_at=entry["observed_on"], candidates=len(rows))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            receipt.update(status="source_unavailable" if isinstance(exc, OSError) else "needs_manual_review", reason=str(exc))
    return result

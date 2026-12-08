"""Small bounded HTTP adapters with auditable, offline-replayable responses."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from threading import Lock
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

HOSTS = {"clinicaltrials.gov", "www.ebi.ac.uk"}
MAX_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Snapshot:
    url: str
    retrieved_at: str
    sha256: str
    payload: dict

    def reference(self):
        return {"url": self.url, "retrieved_at": self.retrieved_at,
                "sha256": self.sha256}


class SourceError(RuntimeError):
    pass

def source_failure_kind(exc):
    """Stable failure classification, separate from successful zero matches."""
    kind = getattr(exc, "source_outcome", None)
    if kind in {"timeout", "source_unavailable", "source_budget_exhausted", "invalid_response"}:
        return kind
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return "timeout"
    return "invalid_response" if isinstance(exc, ValueError) else "source_unavailable"


class SourceClient:
    def __init__(self, cache, offline=False, timeout=20):
        self.cache = Path(cache)
        self.offline = offline
        self.timeout = timeout
        self._locks = tuple(Lock() for _ in range(32))

    def get(self, url):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in HOSTS:
            raise SourceError("Unsupported source URL")
        key = hashlib.sha256(url.encode()).hexdigest()
        with self._locks[int(key[:2], 16) % len(self._locks)]:
            return self._get(url, key)

    def _get(self, url, key):
        directory = self.cache / key
        raw_path, meta_path = directory / "response.json", directory / "meta.json"
        if raw_path.exists() and meta_path.exists():
            try:
                raw = raw_path.read_bytes()
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                digest = hashlib.sha256(raw).hexdigest()
                if meta["sha256"] != digest or meta["url"] != url:
                    raise SourceError("Cache checksum or URL mismatch")
                return Snapshot(url, meta["retrieved_at"], digest, json.loads(raw))
            except (OSError, ValueError, KeyError) as exc:
                raise SourceError(f"Invalid cache: {exc}") from exc
        if self.offline:
            raise SourceError("No cached response; offline mode")
        try:
            req = Request(url, headers={"Accept": "application/json",
                                       "User-Agent": "PharmaRadar-commercial/0.1"})
            with urlopen(req, timeout=self.timeout) as response:
                actual = urlparse(response.geturl())
                if actual.scheme != "https" or actual.hostname not in HOSTS:
                    raise SourceError("Unexpected redirect")
                raw = response.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise SourceError("Response exceeds size limit")
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise SourceError("Expected a JSON object")
            digest = hashlib.sha256(raw).hexdigest()
            retrieved = datetime.now(timezone.utc).isoformat()
            directory.mkdir(parents=True, exist_ok=True)
            raw_path.write_bytes(raw)
            meta_path.write_text(json.dumps({"url": url, "sha256": digest,
                                             "retrieved_at": retrieved}), encoding="utf-8")
            return Snapshot(url, retrieved, digest, payload)
        except (OSError, ValueError) as exc:
            raise SourceError(f"{type(exc).__name__}: {exc}") from exc

    def trial(self, nct):
        nct = nct.upper().strip()
        if not re.fullmatch(r"NCT[0-9]{8}", nct):
            raise ValueError("Expected NCT identifier")
        return self.get("https://clinicaltrials.gov/api/v2/studies/" + nct)

    def intervention_search(self, query, page_size=20, *, page_token=None):
        """Search ClinicalTrials.gov by intervention name (query.intr)."""
        query = " ".join(str(query or "").split())
        if not query or len(query) > 200:
            raise ValueError("Provide a non-empty intervention name up to 200 characters")
        if not 1 <= page_size <= 50:
            raise ValueError("page_size must be 1..50")
        params = {"query.intr": query, "format": "json", "pageSize": page_size, "countTotal": "true"}
        if page_token is not None:
            if not isinstance(page_token, str) or not 1 <= len(page_token) <= 4096:
                raise ValueError("Invalid registry page token")
            params["pageToken"] = page_token
        return self.get("https://clinicaltrials.gov/api/v2/studies?" + urlencode(params))

    def literature(self, query, page_size=20):
        if not 1 <= page_size <= 50:
            raise ValueError("page_size must be 1..50")
        params = {"query": query, "format": "json", "resultType": "core",
                  "pageSize": page_size}
        return self.get("https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
                        + urlencode(params))

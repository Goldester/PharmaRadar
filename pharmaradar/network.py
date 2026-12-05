"""Per-source checked responses, retries and replay for the local analyst workspace."""

import hashlib
import json
from datetime import datetime, timezone
from http.client import HTTPException
from threading import Lock, local
import time
from types import FunctionType
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from radar.registries.regulatory_refresh import atomic
from radar.commercial.sources import Snapshot, SourceClient, SourceError, source_failure_kind

TEMPORARY = {408, 425, 429, 500, 502, 503, 504}


def bind(fn, **adapters):
    """Give an unchanged research function request-local dependencies, never patch modules."""
    scoped = FunctionType(
        fn.__code__, {**fn.__globals__, **adapters}, fn.__name__, fn.__defaults__, fn.__closure__
    )
    scoped.__kwdefaults__ = fn.__kwdefaults__
    return scoped


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def reason(exc):
    if isinstance(exc, HTTPError):
        return f"HTTP {exc.code}" + (
            " · доступ запрещён. При наличии прав импортируй файл вручную." if exc.code == 403 else ""
        )
    if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
        return "истекло время ожидания ответа"
    return type(exc).__name__


def retry(fn, emit, label):
    for attempt in range(3):
        emit(label + (f" · повтор {attempt}/2" if attempt else ""))
        try:
            return fn()
        except (OSError, HTTPException) as exc:
            if isinstance(exc, HTTPError) and exc.code not in TEMPORARY:
                raise
            if attempt == 2:
                raise
            delay = exc.headers.get("Retry-After", "") if isinstance(exc, HTTPError) and exc.headers else ""
            if delay and (not delay.isdigit() or int(delay) > 15):
                raise
            time.sleep(float(delay) if delay else 0.5 * 2**attempt)


class Network:
    def __init__(self, store, live, job):
        self.home = store.home / "cache" / "responses"
        self.live = live
        self.job = job
        self.log = {}
        self.lock = Lock()
        self.locks = [Lock() for _ in range(32)]
        self.failures = {}
        self.missed = {}
        self.retry_missing = False
        self.context = local()
        self.europe_pmc_budget = None
        self.europe_pmc_deadline = None
        self.europe_pmc_attempts = 0
        self.europe_pmc_skips = 0
        self.missed_outcomes = {}
        self.trace_lock = Lock()
        self.active_requests = {}
        self.recent_requests = []
        self.slowest_requests = []
        self.request_sequence = 0
        self.trace_enabled = False

    def limit_optional_literature(self, seconds=45, attempt_timeout=8):
        """Commercial only: bound new Europe PMC requests; preserve checked cache."""
        if seconds <= 0 or attempt_timeout <= 0:
            raise ValueError("Positive literature budget required")
        self.europe_pmc_budget = (seconds, attempt_timeout)
        self.trace_enabled = True

    def literature_budget_report(self):
        with self.lock:
            return dict(provider="Europe PMC",
                        budget_seconds=self.europe_pmc_budget[0] if self.europe_pmc_budget else None,
                        per_attempt_timeout_seconds=self.europe_pmc_budget[1] if self.europe_pmc_budget else None,
                        attempts=self.europe_pmc_attempts, skipped_budget=self.europe_pmc_skips,
                        policy="Single attempt; no new network reads after shared provider deadline; checked cache remains usable.")

    def _limited_literature(self, url):
        parsed = urlsplit(url)
        return bool(self.europe_pmc_budget and parsed.hostname == "www.ebi.ac.uk"
                    and parsed.path.startswith("/europepmc/"))

    def _literature_timeout(self, url, timeout):
        if not self._limited_literature(url):
            return timeout
        with self.lock:
            clock = time.monotonic()
            if self.europe_pmc_deadline is None:
                self.europe_pmc_deadline = clock + self.europe_pmc_budget[0]
            remaining = self.europe_pmc_deadline - clock
            if remaining <= 0:
                self.europe_pmc_skips += 1
                exc = SourceError("Europe PMC: source_budget_exhausted; optional literature deadline reached")
                exc.source_outcome = "source_budget_exhausted"
                raise exc
            self.europe_pmc_attempts += 1
            return min(timeout, self.europe_pmc_budget[1], remaining)

    def _publish_trace(self):
        # Called with trace_lock held. Record public provider routes, not response bodies.
        self.job.preview("Сетевые запросы", dict(
            active=[dict(row) for row in self.active_requests.values()],
            recent=[dict(row) for row in self.recent_requests[-24:]],
            slowest=[dict(row) for row in self.slowest_requests]))

    def stage(self, text):
        self.context.stage = text
        self.job.progress(text)

    def note(self, key, meta):
        with self.lock:
            self.log[key] = meta
            self.job.preview("Источники", list(self.log.values())[-12:])

    def read(self, url, check=None, *, ttl=86400, limit=32_000_000, timeout=12, load=None):
        key = hashlib.sha256(url.encode()).hexdigest()
        stripe = self.locks[int(key[:2], 16) % len(self.locks)]
        if not self.trace_enabled:
            with stripe:
                return self._read(url, key, check, ttl, limit, timeout, load)
        started = time.monotonic()
        parsed = urlsplit(url)
        with self.trace_lock:
            self.request_sequence += 1
            ident = self.request_sequence
            row = dict(request_id=ident, request_key=key, route=(parsed.hostname or "") + parsed.path,
                       stage=getattr(self.context, "stage", "Поиск"), phase="queued",
                       started_at=now())
            if parsed.hostname in {"www.ebi.ac.uk", "clinicaltrials.gov"}:
                row["url"] = url[:1400]
            self.active_requests[ident] = row
            self._publish_trace()
        try:
            with stripe:
                acquired = time.monotonic()
                with self.trace_lock:
                    row.update(phase="reading", queue_seconds=round(acquired-started, 3))
                    self._publish_trace()
                return self._read(url, key, check, ttl, limit, timeout, load)
        finally:
            with self.trace_lock:
                self.active_requests.pop(ident, None)
                receipt = self.log.get(key, {})
                row.update(phase="finished", elapsed_seconds=round(time.monotonic()-started, 3),
                           status=receipt.get("status"), source_outcome=receipt.get("source_outcome"))
                self.recent_requests.append(dict(row))
                self.recent_requests = self.recent_requests[-24:]
                self.slowest_requests = sorted([*self.slowest_requests, dict(row)],
                    key=lambda entry: entry["elapsed_seconds"], reverse=True)[:12]
                self._publish_trace()

    def _read(self, url, key, check, ttl, limit, timeout, load):
        host = urlsplit(url).hostname
        route = host + urlsplit(url).path
        folder = self.home / key[:2] / key
        info = folder / "latest.json"
        old = None
        if info.exists():
            try:
                meta = json.loads(info.read_bytes())
                name = meta["sha256"]
                if len(name) != 64 or not all(x in "0123456789abcdef" for x in name):
                    raise ValueError
                raw = (folder / name).read_bytes()
                if meta["url"] != url or hashlib.sha256(raw).hexdigest() != name:
                    raise ValueError
                if check:
                    check(raw, meta)
                old = raw, meta
                if (
                    not self.live
                    or self.retry_missing
                    and not (folder / "failed").exists()
                    or 0 <= time.time() - datetime.fromisoformat(meta["retrieved_at"]).timestamp() < ttl
                ):
                    self.note(key, dict(meta, status="cache"))
                    return old
            except (ValueError, OSError, SourceError, KeyError):
                self.note(key, dict(url=url, status="error", error="Повреждён кеш источника."))
        if not self.live:
            raise OSError("Нет проверенной локальной копии " + host)

        def fetch():
            effective_timeout = self._literature_timeout(url, timeout)
            if load:
                raw, final = load()
            else:
                with urlopen(
                    Request(url, headers={"User-Agent": "PharmaRadar/0.1 (local research)"}), timeout=effective_timeout
                ) as r:
                    final = r.geturl()
                    raw = r.read(limit + 1)
            # Do not record temporary signed redirections.
            if len(raw) > limit or not raw:
                raise ValueError("Нет данных или превышен допустимый размер ответа")
            meta = dict(url=url, sha256=hashlib.sha256(raw).hexdigest(), retrieved_at=now())
            if check:
                check(raw, {**meta, "final": final})
            return raw, meta

        try:
            if key in self.missed or self.failures.get(route, 0) >= 2:
                exc = SourceError(self.missed.get(key, "Повторные сбои поставщика. Повтори этап позднее."))
                exc.source_outcome = self.missed_outcomes.get(key, "source_unavailable")
                raise exc
            name = {
                "www.ebi.ac.uk": "ChEMBL" if "/chembl/" in route else "Europe PMC",
                "api.fda.gov": "openFDA",
                "pots.minzdrav.gov.ru": "Реестр цен",
                "dailymed.nlm.nih.gov": "DailyMed",
            }.get(host, host)
            stage = getattr(self.context, "stage", "Поиск")
            label = f"{stage} · {name} · ответов обработано {len(self.log)}"
            if self._limited_literature(url):
                self.job.progress(label)
                raw, meta = fetch()
            else:
                raw, meta = retry(fetch, self.job.progress, label)
            self.failures[route] = 0
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "response.part"
            path.write_bytes(raw)
            path.replace(folder / meta["sha256"])
            atomic(info, meta)
            (folder / "failed").unlink(missing_ok=True)
            self.note(key, dict(meta, status="downloaded"))
            return raw, meta
        except (OSError, HTTPException, SourceError, ValueError) as exc:
            if isinstance(exc, (OSError, HTTPException)) and (
                not isinstance(exc, HTTPError) or exc.code in TEMPORARY
            ):
                self.failures[route] = self.failures.get(route, 0) + 1
            msg = str(exc) if isinstance(exc, SourceError) else reason(exc)
            outcome = source_failure_kind(exc)
            self.missed[key] = msg
            self.missed_outcomes[key] = outcome
            self.note(key, dict(old[1] if old else {"url": url}, status="stale" if old else "error",
                                error=msg, source_outcome=outcome))
            if old:
                (folder / "failed").touch()
                return old
            if isinstance(exc, HTTPError) and exc.code == 404:
                raise
            error = OSError(host + " · " + msg)
            error.source_outcome = outcome
            raise error from None

    def json(self, url, **kwargs):
        def validate(raw, meta):
            if not isinstance(json.loads(raw), dict):
                raise ValueError
            if urlsplit(meta.get("final", url)).hostname != urlsplit(url).hostname:
                raise ValueError

        raw, meta = self.read(url, validate, **kwargs)
        return Snapshot(url, meta["retrieved_at"], meta["sha256"], json.loads(raw))


class Client(SourceClient):
    def __init__(self, store, net):
        super().__init__(store.home / "cache" / "clinicaltrials", offline=not net.live)
        self.net = net

    def _get(self, url, key):
        from .connections import internal
        from urllib.parse import unquote_plus

        if internal(unquote_plus(url)):
            raise SourceError("Внутренний ID нельзя передать поставщику.")
        try:
            return self.net.json(url, timeout=15)
        except (OSError, ValueError) as exc:
            # Legacy fallback is replay only: a missing body must not reopen the provider.
            if (self.cache / key / "meta.json").is_file() and (self.cache / key / "response.json").is_file():
                return super()._get(url, key)
            if self.offline:
                raise SourceError("No cached response; offline mode") from None
            error = SourceError(str(exc))
            error.source_outcome = source_failure_kind(exc)
            raise error from None

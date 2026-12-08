"""Optional Europe PMC budget, cache and HTTP 503 regressions."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from pharmaradar.network import Client, Network, SourceError
from radar.commercial.sources import source_failure_kind

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query="
EPMC = BASE + "synthetic"
FULL_TEXT = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC11116248/fullTextXML"
CHEMBL = "https://www.ebi.ac.uk/chembl/api/data/molecule.json"


class FakeJob:
    def progress(self, label):
        pass

    def preview(self, title, value):
        pass


class FakeResponse:
    def __init__(self, url, body):
        self.url = url
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self):
        return self.url

    def read(self, limit):
        return self.body


def http_503(url):
    return HTTPError(url, 503, "Service Unavailable", None, None)


class CommercialSourceBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = SimpleNamespace(home=Path(self.tmp.name))
        self.net = Network(self.store, True, FakeJob())
        self.net.limit_optional_literature(seconds=45, attempt_timeout=8)
        self.client = Client(self.store, self.net)

    def test_provider_budget_is_shared_but_not_chembl(self):
        with patch("pharmaradar.network.time.monotonic", return_value=100):
            self.assertEqual(self.net._literature_timeout(EPMC, 15), 8)
        with patch("pharmaradar.network.time.monotonic", return_value=143):
            self.assertEqual(self.net._literature_timeout(EPMC, 15), 2)
        with patch("pharmaradar.network.time.monotonic", return_value=146):
            with self.assertRaises(SourceError) as raised:
                self.net._literature_timeout(EPMC, 15)
            self.assertEqual(source_failure_kind(raised.exception), "source_budget_exhausted")
            self.assertEqual(self.net._literature_timeout(CHEMBL, 15), 15)
            self.assertFalse(self.net._limited_literature(FULL_TEXT))
            self.assertEqual(self.net._literature_timeout(FULL_TEXT, 40), 40)
            self.assertTrue(self.net._limited_full_text(FULL_TEXT))
            self.assertEqual(self.net._full_text_timeout(FULL_TEXT, 40), 12)
        report = self.net.literature_budget_report()
        self.assertEqual(report["attempts"], 2)
        self.assertEqual(report["skipped_budget"], 1)

    def test_full_text_timeout_is_one_attempt_and_has_exact_outcome(self):
        with patch("pharmaradar.network.urlopen", side_effect=URLError(TimeoutError())) as request:
            with self.assertRaises(OSError) as raised:
                self.net.read(FULL_TEXT)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(getattr(raised.exception, "source_outcome", None), "timeout")
        receipt = next(iter(self.net.log.values()))
        self.assertEqual(receipt["status"], "error")
        self.assertEqual(receipt["source_outcome"], "timeout")

    def test_full_text_budget_is_shared_and_cache_first(self):
        first = FULL_TEXT
        second = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC9810467/fullTextXML"
        self.net.europe_pmc_full_text_deadline = 101
        with patch("pharmaradar.network.time.monotonic", side_effect=[100.1, 101.1]):
            with patch("pharmaradar.network.urlopen", side_effect=http_503(first)) as request:
                with self.assertRaises(OSError) as first_error:
                    self.net.read(first)
                self.assertEqual(getattr(first_error.exception, "source_outcome", None), "source_unavailable")
                with self.assertRaises(OSError) as second_error:
                    self.net.read(second)
                self.assertEqual(getattr(second_error.exception, "source_outcome", None), "source_budget_exhausted")
                self.assertEqual(request.call_count, 1)
        self.assertEqual(self.net.europe_pmc_full_text_attempts, 1)
        self.assertEqual(self.net.europe_pmc_full_text_skips, 1)
        raw = b"<article/>"
        self.net.europe_pmc_full_text_deadline = None
        self.net.read(FULL_TEXT + "?cached=1", load=lambda: (raw, FULL_TEXT + "?cached=1"))
        self.net.europe_pmc_full_text_deadline = 0
        with patch("pharmaradar.network.urlopen") as request:
            cached, meta = self.net.read(FULL_TEXT + "?cached=1")
        request.assert_not_called()
        self.assertEqual(cached, raw)
        self.assertEqual(self.net.log[hashlib.sha256((FULL_TEXT + "?cached=1").encode()).hexdigest()]["status"], "cache")

    def test_http_503_is_source_unavailable_and_distinct_fallback_can_run(self):
        primary = BASE + "primary"
        cohort = BASE + "cohort"
        fallback = BASE + "fallback"
        body = b'{"hitCount":1,"resultList":{"result":[{"pmid":"123"}]}}'
        with patch(
            "pharmaradar.network.urlopen",
            side_effect=[http_503(primary), http_503(cohort), FakeResponse(fallback, body)],
        ) as request:
            for url in (primary, cohort):
                with self.assertRaises(SourceError) as raised:
                    self.client.get(url)
                self.assertEqual(source_failure_kind(raised.exception), "source_unavailable")
            snapshot = self.client.get(fallback)

        self.assertEqual(request.call_count, 3)
        self.assertEqual(snapshot.payload["hitCount"], 1)
        self.assertEqual(self.net.europe_pmc_attempts, 3)
        self.assertEqual(self.net.europe_pmc_skips, 0)
        self.assertEqual(self.net.failures.get("www.ebi.ac.uk/europepmc/webservices/rest/search", 0), 0)
        for url in (primary, cohort):
            key = hashlib.sha256(url.encode()).hexdigest()
            receipt = self.net.log[key]
            self.assertEqual(receipt["status"], "error")
            self.assertEqual(receipt["source_outcome"], "source_unavailable")

    def test_primary_and_fallback_share_one_deadline(self):
        primary = BASE + "primary-budget"
        fallback = BASE + "fallback-budget"
        self.net.europe_pmc_deadline = 101
        with patch("pharmaradar.network.time.monotonic", side_effect=[100.1, 101.1]):
            with patch("pharmaradar.network.urlopen", side_effect=http_503(primary)) as request:
                with self.assertRaises(SourceError) as first:
                    self.client.get(primary)
                self.assertEqual(source_failure_kind(first.exception), "source_unavailable")
                with self.assertRaises(SourceError) as second:
                    self.client.get(fallback)
                self.assertEqual(source_failure_kind(second.exception), "source_budget_exhausted")
                self.assertEqual(request.call_count, 1)
        self.assertEqual(self.net.europe_pmc_attempts, 1)
        self.assertEqual(self.net.europe_pmc_skips, 1)

    def test_timed_out_request_is_distinct_from_unavailable_and_budget(self):
        with patch("pharmaradar.network.urlopen", side_effect=URLError(TimeoutError())) as request:
            with self.assertRaises(SourceError) as raised:
                self.client.get(EPMC)
            self.assertEqual(source_failure_kind(raised.exception), "timeout")
            self.assertEqual(request.call_count, 1)
        receipt = next(iter(self.net.log.values()))
        self.assertEqual(receipt["source_outcome"], "timeout")
        self.assertEqual(source_failure_kind(OSError("offline")), "source_unavailable")

    def test_checked_cache_survives_exhausted_budget_without_network(self):
        raw = b'{"hitCount":0,"resultList":{"result":[]}}'
        self.net.read(EPMC, load=lambda: (raw, EPMC))
        self.net.europe_pmc_deadline = 0
        with patch("pharmaradar.network.urlopen") as request:
            snapshot = self.net.json(EPMC)
        request.assert_not_called()
        self.assertEqual(snapshot.payload["hitCount"], 0)
        key = hashlib.sha256(EPMC.encode()).hexdigest()
        self.assertEqual(self.net.log[key]["status"], "cache")

    def test_checked_stale_cache_survives_http_503_with_stale_receipt(self):
        raw = b'{"hitCount":2,"resultList":{"result":[]}}'
        self.net.read(EPMC, load=lambda: (raw, EPMC))
        key = hashlib.sha256(EPMC.encode()).hexdigest()
        folder = self.net.home / key[:2] / key
        (folder / "failed").touch()
        self.net.retry_missing = True
        with patch("pharmaradar.network.urlopen", side_effect=http_503(EPMC)) as request:
            snapshot = self.net.json(EPMC, ttl=0)
        self.assertEqual(request.call_count, 1)
        self.assertEqual(snapshot.payload["hitCount"], 2)
        self.assertEqual(self.net.log[key]["status"], "stale")
        self.assertEqual(self.net.log[key]["source_outcome"], "source_unavailable")

    def test_exhausted_budget_does_not_issue_network_request(self):
        self.net.europe_pmc_deadline = 0
        with patch("pharmaradar.network.urlopen") as request:
            with self.assertRaises(SourceError) as raised:
                self.client.get(EPMC)
        request.assert_not_called()
        self.assertEqual(source_failure_kind(raised.exception), "source_budget_exhausted")
        key = hashlib.sha256(EPMC.encode()).hexdigest()
        self.assertEqual(self.net.log[key]["source_outcome"], "source_budget_exhausted")


if __name__ == "__main__":
    unittest.main()

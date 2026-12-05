"""Optional source deadline, checked cache and diagnostic boundary regressions."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import URLError

from pharmaradar.network import Client, Network, SourceError
from radar.commercial.sources import source_failure_kind

EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=synthetic"
CHEMBL = "https://www.ebi.ac.uk/chembl/api/data/molecule.json"


class FakeJob:
    def progress(self, label):
        pass

    def preview(self, title, value):
        pass


class CommercialSourceBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = SimpleNamespace(home=Path(self.tmp.name))
        self.net = Network(self.store, True, FakeJob())
        self.net.limit_optional_literature(seconds=45, attempt_timeout=8)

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
        self.assertEqual(self.net.literature_budget_report()["skipped_budget"], 1)

    def test_timed_out_request_is_distinct_from_unavailable_and_budget(self):
        with patch("pharmaradar.network.urlopen", side_effect=URLError(TimeoutError())) as request:
            with self.assertRaises(SourceError) as raised:
                Client(self.store, self.net).get(EPMC)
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
            snapshot = Client(self.store, self.net).get(EPMC)
        request.assert_not_called()
        self.assertEqual(snapshot.payload["hitCount"], 0)
        self.assertEqual(next(iter(self.net.log.values()))["status"], "cache")

    def test_exhausted_budget_does_not_issue_network_request(self):
        self.net.europe_pmc_deadline = 0
        with patch("pharmaradar.network.urlopen") as request:
            with self.assertRaises(SourceError) as raised:
                Client(self.store, self.net).get(EPMC)
        request.assert_not_called()
        self.assertEqual(source_failure_kind(raised.exception), "source_budget_exhausted")
        self.assertEqual(next(iter(self.net.log.values()))["source_outcome"], "source_budget_exhausted")

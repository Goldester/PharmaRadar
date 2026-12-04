"""Synthetic catalogue responses only; no clinical data or external requests."""
import json
import unittest
from unittest.mock import patch

from pharmaradar.asia_sources import official_asia


class CachedNetwork:
    live = False

    def __init__(self, missing=False):
        self.missing = missing
        self.calls = []

    def read(self, url, check, **kwargs):
        self.calls.append(url)
        if self.missing:
            raise OSError("no local cache")
        if "wp-json" in url:
            raw = json.dumps([dict(
                title="SYNTHETIC guideline",
                url="https://minds.jcqhc.or.jp/summary/synthetic/",
            )]).encode()
        else:
            raw = b"<html></html>"
        meta = dict(retrieved_at="2000-01-02T00:00:00+00:00")
        check(raw, meta)
        return raw, meta


class RC3AsiaTest(unittest.TestCase):
    def test_offline_cache_retains_observation(self):
        net = CachedNetwork()
        with patch("pharmaradar.asia_sources.fetch", side_effect=AssertionError("network attempted")):
            result = official_asia("JP", dict(family_name_en="SYNTHETIC", family_name_ja="SYNTHETIC"), net, catalogue_permissions=("minds.jcqhc.or.jp",))
        self.assertEqual(len(net.calls), 2)
        self.assertEqual(len(result["documents"]), 1)
        self.assertEqual(result["documents"][0]["retrieved_at"], "2000-01-02T00:00:00+00:00")
        self.assertEqual(result["guideline_evidence"], [])
        self.assertIsNone(result["documents"][0]["edition"])
        self.assertFalse(result["source_receipts"][0]["redirect_verified"])

    def test_offline_without_cache_is_unavailable(self):
        net = CachedNetwork(missing=True)
        with patch("pharmaradar.asia_sources.fetch", side_effect=AssertionError("network attempted")):
            result = official_asia("CN", dict(family_name_en="SYNTHETIC", family_name_zh="SYNTHETIC"), net)
        self.assertEqual(result["status"], "source_unavailable")
        self.assertEqual(result["documents"], [])
        self.assertTrue(all(r["status"] == "source_unavailable" for r in result["source_receipts"]))


if __name__ == "__main__":
    unittest.main()

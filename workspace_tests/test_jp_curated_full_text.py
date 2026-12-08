"""Runtime verification of curated Japanese OA full text and cache provenance."""
import hashlib
import unittest

from pharmaradar.therapy import fetch_curated_oa_full_text
from pharmaradar.network import SourceError
from radar import jp_guideline_facts

PMID = "38713253"
PMCID = "PMC11116248"
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
URL = "https://www.ebi.ac.uk/europepmc/webservices/rest/PMC11116248/fullTextXML"
RAW = (
    b'<article xmlns:xlink="http://www.w3.org/1999/xlink">'
    b'<front><article-meta>'
    b'<article-id pub-id-type="pmid">38713253</article-id>'
    b'<article-id pub-id-type="pmcid">PMC11116248</article-id>'
    b'<permissions><license xlink:href="https://creativecommons.org/licenses/by/4.0/"/></permissions>'
    b'</article-meta></front><body><sec><title>Recommendations</title>'
    b'<p>Checked source text.</p></sec></body></article>'
)


class FakeNet:
    def __init__(self, status="downloaded", error=None):
        self.status = status
        self.error = error
        self.log = {}

    def read(self, url, check, **kwargs):
        self.assert_url = url
        meta = {
            "url": url,
            "sha256": hashlib.sha256(RAW).hexdigest(),
            "retrieved_at": "2026-12-08T15:00:00+00:00",
        }
        check(RAW, {**meta, "final": url})
        key = hashlib.sha256(url.encode()).hexdigest()
        self.log[key] = {
            **meta,
            "status": self.status,
            "error": self.error,
            "source_outcome": "source_unavailable" if self.status == "stale" else None,
        }
        return RAW, meta


class FailedNet:
    def __init__(self):
        self.log = {}

    def read(self, url, check, **kwargs):
        key = hashlib.sha256(url.encode()).hexdigest()
        self.log[key] = {
            "url": url, "status": "error", "error": "HTTP 503",
            "source_outcome": "source_unavailable",
        }
        exc = OSError("www.ebi.ac.uk · HTTP 503")
        exc.source_outcome = "source_unavailable"
        raise exc


class OfflineNet:
    def __init__(self):
        self.log = {}

    def read(self, url, check, **kwargs):
        raise SourceError("No cached response; offline mode")


class CuratedJapaneseFullTextTests(unittest.TestCase):
    def n18_doc(self):
        docs, rows = jp_guideline_facts.checked_facts({"code": "N18"})
        self.assertEqual(len(rows), 2)
        self.assertEqual(docs[0]["pmid"], PMID)
        self.assertEqual(docs[0]["pmcid"], PMCID)
        return docs[0]

    def test_n18_fetch_verifies_article_identity_license_and_sha(self):
        doc = fetch_curated_oa_full_text(self.n18_doc(), FakeNet())
        self.assertEqual(doc["full_text_status"], "found")
        self.assertEqual(doc["full_text_rights_status"], "article_license_verified")
        self.assertEqual(doc["full_text_license"], LICENSE)
        self.assertEqual(doc["full_text_url"], URL)
        self.assertEqual(doc["full_text_sha256"], hashlib.sha256(RAW).hexdigest())
        self.assertEqual(doc["full_text_source"]["status"], "downloaded")

    def test_n18_checked_cache_and_stale_cache_have_distinct_statuses(self):
        cached = fetch_curated_oa_full_text(self.n18_doc(), FakeNet(status="cache"))
        self.assertEqual(cached["full_text_status"], "found")
        self.assertEqual(cached["full_text_source"]["status"], "cache")

        stale = fetch_curated_oa_full_text(
            self.n18_doc(), FakeNet(status="stale", error="HTTP 503")
        )
        self.assertEqual(stale["full_text_status"], "found")
        self.assertEqual(stale["full_text_source"]["status"], "stale")
        self.assertEqual(stale["full_text_source"]["source_outcome"], "source_unavailable")
        self.assertEqual(stale["full_text_error"], "HTTP 503")
        self.assertEqual(stale["full_text_sha256"], hashlib.sha256(RAW).hexdigest())

    def test_n18_http_503_without_checked_cache_is_not_promoted_to_found(self):
        doc = fetch_curated_oa_full_text(self.n18_doc(), FailedNet())
        self.assertEqual(doc["full_text_status"], "source_unavailable")
        self.assertEqual(doc["full_text_rights_status"], "not_confirmed")
        self.assertEqual(doc["full_text_source_outcome"], "source_unavailable")
        self.assertEqual(doc["full_text_error"], "www.ebi.ac.uk · HTTP 503")
        self.assertIsNone(doc.get("full_text_sha256"))

    def test_n18_offline_without_cache_keeps_local_cq_facts(self):
        docs, rows = jp_guideline_facts.checked_facts({"code": "N18"})
        before = [dict(row) for row in rows]
        doc = fetch_curated_oa_full_text(docs[0], OfflineNet())
        self.assertEqual(doc["full_text_status"], "source_unavailable")
        self.assertEqual(doc["full_text_error"], "No cached response; offline mode")
        self.assertIsNone(doc.get("full_text_sha256"))
        self.assertEqual(rows, before)
        self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()

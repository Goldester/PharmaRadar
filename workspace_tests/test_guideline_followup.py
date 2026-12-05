"""Acceptance of RC3 adapters; no actual external requests."""
import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pharmaradar import therapy

ARTICLE = b'''<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<article-id pub-id-type="pmid">123</article-id>
<permissions><license xlink:href="https://creativecommons.org/licenses/by/4.0/"/></permissions>
</article-meta></front><body><p>Synthetic text</p></body></article>'''


class Net:
    def __init__(self, raw, final=None):
        self.raw, self.final, self.calls = raw, final, 0

    def read(self, url, check, **kwargs):
        self.calls += 1
        meta = dict(url=url, final=self.final or url, sha256=hashlib.sha256(self.raw).hexdigest())
        check(self.raw, meta)
        return self.raw, meta


class GuidelineFollowup(unittest.TestCase):
    def test_primary_loader_applies_identity_and_license_to_raw(self):
        def probe(selected, loader, *, checked_xml_loader):
            raw, sha, url = checked_xml_loader('PMC123', '123')
            self.assertEqual(raw, ARTICLE)
            self.assertEqual(sha, hashlib.sha256(ARTICLE).hexdigest())
            self.assertTrue(url.endswith('/PMC123/fullTextXML'))
            return [], [], []
        with patch.object(therapy.guide, 'discover_guidelines', side_effect=probe):
            self.assertEqual(therapy.primary({}, Net(ARTICLE), True)['guideline_evidence'], [])
            for net in (Net(ARTICLE.replace(b'/by/4.0/', b'/by-nc/4.0/')),
                        Net(ARTICLE.replace(b'>123<', b'>456<')),
                        Net(ARTICLE, 'https://example.invalid/article')):
                with self.subTest(net=net), self.assertRaises(ValueError):
                    therapy.primary({}, net, True)
            net = Net(ARTICLE)
            with self.assertRaises(ValueError):
                therapy.primary({}, net, False)
            self.assertEqual(net.calls, 0)

    def test_va_catalogue_adapter_and_no_false_negative(self):
        selected = dict(code='X00', family_name_en='Synthetic disease')
        raw = b'<a href="/guidelines/">Guidelines</a><a href="/guidelines/cd/x00/">Synthetic disease</a>'
        found = therapy.va_catalogue(selected, Net(raw))
        self.assertEqual(len(found['documents']), 1)
        self.assertEqual(found['discovery']['sources'][0]['status'], 'found')
        failure = therapy.va_catalogue(selected, Net(raw, 'https://example.invalid/'))
        self.assertEqual(failure['documents'], [])
        self.assertEqual(failure['discovery']['sources'][0]['status'], 'source_unavailable')


    def test_regional_full_text_requires_identity_license_and_records_hash_and_locator(self):
        raw = ARTICLE.replace(
            b'<body><p>Synthetic text</p></body>',
            b'<body><sec id="sec-recs"><title>Recommendations</title>'
            b'<p>The guideline panel recommends metformin for adults with chronic kidney disease.</p>'
            b'</sec></body>',
        )
        curated_doc = {
            "id": "JP:JSN:CKD:2023:2024-english-digest",
            "pmid": "123", "pmcid": "PMC123",
            "title": "Chronic kidney disease clinical practice guideline",
            "authors": "Japanese Society of Nephrology", "edition": "2023",
            "publication_date": "2024-06", "source_date": "2024-05-07",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
        }
        selected = {"code": "N18", "family_name_en": "Chronic kidney disease"}
        store = SimpleNamespace(active=lambda: None)
        with patch("pharmaradar.therapy.us.source_call", return_value=(None, {"status": "source_unavailable", "reason": "simulated search outage"})), \
             patch("pharmaradar.therapy.jp_guideline_facts.checked_facts", return_value=([curated_doc], [])), \
             patch("pharmaradar.therapy.links.records", return_value=[]), \
             patch("pharmaradar.therapy.links._search_terms", return_value={"metformin": "CHEMBL123"}):
            result = therapy.regional("JP", selected, Net(raw), store, full=True)
        doc = result["documents"][0]
        self.assertEqual(doc["full_text_status"], "found")
        self.assertEqual(doc["full_text_license"], "https://creativecommons.org/licenses/by/4.0/")
        self.assertEqual(doc["full_text_rights_status"], "article_license_verified")
        self.assertEqual(doc["access"], "public_full_text_xml")
        self.assertEqual(doc["full_text_sha256"], hashlib.sha256(raw).hexdigest())
        row = result["guideline_candidates"][0]
        self.assertEqual(row["review_status"], "machine_extracted_needs_clinical_review")
        self.assertIsNone(row["polarity"])
        self.assertIsNone(row["line"])
        self.assertEqual(row["locator"]["pmid"], "123")
        self.assertEqual(row["locator"]["pmcid"], "PMC123")
        self.assertEqual(row["locator"]["full_text_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(row["fragment_status"], "short_excerpt_attribution_required")
        self.assertEqual(row["source_status"], "found")

    def test_regional_full_text_rejects_noncommercial_license_and_unexpected_redirect(self):
        curated_doc = {
            "id": "JP:JSN:CKD:2023:2024-english-digest",
            "pmid": "123", "pmcid": "PMC123",
            "title": "Chronic kidney disease clinical practice guideline",
            "authors": "Japanese Society of Nephrology", "edition": "2023",
            "publication_date": "2024-06", "source_date": "2024-05-07",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
        }
        selected = {"code": "N18", "family_name_en": "Chronic kidney disease"}
        store = SimpleNamespace(active=lambda: None)
        bad_license = ARTICLE.replace(b"/by/4.0/", b"/by-nc/4.0/")
        with patch("pharmaradar.therapy.us.source_call", return_value=(None, {"status": "source_unavailable"})), \
             patch("pharmaradar.therapy.jp_guideline_facts.checked_facts", return_value=([curated_doc], [])), \
             patch("pharmaradar.therapy.links.records", return_value=[]), \
             patch("pharmaradar.therapy.links._search_terms", return_value={}):
            denied = therapy.regional("JP", selected, Net(bad_license), store, full=True)
            redirected = therapy.regional(
                "JP", selected, Net(ARTICLE, "https://example.invalid/"), store, full=True
            )
        self.assertEqual(denied["documents"][0]["full_text_status"], "needs_manual_review")
        self.assertEqual(denied["documents"][0]["full_text_rights_status"], "not_confirmed")
        self.assertEqual(denied["guideline_candidates"], [])
        self.assertEqual(redirected["documents"][0]["full_text_status"], "needs_manual_review")
        self.assertEqual(redirected["documents"][0]["full_text_rights_status"], "not_confirmed")


if __name__ == '__main__': unittest.main()

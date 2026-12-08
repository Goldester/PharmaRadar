"""Synthetic text and rights attestations; no publisher content."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from radar.authorized_asia import SCHEMA, digest, load
from radar.asia_catalog_probe import discover_asia


class AuthorizedAsiaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.raw = ('CQ 1\nSYNTHETIC?\nCohort: synthetic adults\n'
                    'AlphaDrug is recommended first-line.\n'
                    'Is AlphaDrug recommended?\n'
                    'References\nAlphaDrug is recommended.\n').encode()
        (self.root / 'source.txt').write_bytes(self.raw)
        self.entry = dict(country='JP', icd10='X00', title='SYNTHETIC', organization='SYNTHETIC', edition='2000',
                          url='https://example.invalid/source', path='source.txt', sha256=digest(self.raw),
                          observed_on='2000-01-02', terms={'AlphaDrug':'AlphaDrug'},
                          rights=dict(local_processing_allowed=True, basis='synthetic fixture', reviewed_on='2000-01-02'))

    def result(self, **changes):
        entry = {**self.entry, **changes}
        (self.root / 'manifest.json').write_text(json.dumps(dict(schema=SCHEMA, documents=[entry])))
        return load(self.root, dict(code='X00'), 'JP')

    def test_candidate_not_verified(self):
        r = self.result()
        self.assertEqual(len(r['documents']), 1)
        self.assertEqual(len(r['guideline_candidates']), 1)
        c = r['guideline_candidates'][0]
        self.assertEqual(c['cohort']['text'], 'synthetic adults')
        self.assertEqual(c['line'], 'first')
        self.assertIsNone(c['polarity'])
        self.assertIsNone(c['first_inclusion']['exact_date'])
        self.assertFalse(c['consumer_drug_projection_allowed'])
        self.assertEqual(c['locator']['text_line'], 4)

    def test_no_rights(self):
        r = self.result(rights={})
        self.assertEqual(r['documents'], [])
        self.assertEqual(r['discovery']['sources'][0]['status'], 'needs_manual_review')

    def test_hash_mismatch(self):
        self.assertEqual(self.result(sha256='0'*64)['documents'], [])

    def test_path_escape(self):
        self.assertEqual(self.result(path='../source.txt')['documents'], [])

    def test_no_family_projection(self):
        self.assertEqual(self.result(icd10='X00.1')['documents'], [])

    def test_mixed_lines_not_projected(self):
        self.raw = '推荐意见1：AlphaDrug 一线，BetaDrug 二线。'.encode()
        (self.root / 'source.txt').write_bytes(self.raw)
        r = self.result(sha256=digest(self.raw), terms={'AlphaDrug':'AlphaDrug','BetaDrug':'BetaDrug'})
        self.assertIsNone(r['guideline_candidates'][0]['line'])

    def test_minds_no_requests_without_permission(self):
        def forbidden(*args):
            self.fail('restricted catalogue request')
        r = discover_asia(dict(family_name_en='SYNTHETIC'), 'JP', loader=forbidden)
        self.assertEqual(r['source_receipts'][0]['reason'], 'rights_permission_required')

    def test_cma_no_requests_without_permission(self):
        urls = []
        def loader(url, hosts):
            urls.append(url)
            self.assertNotIn("cs.medjournals.cn", hosts)
            self.assertNotIn("cmab.yiigle.com", hosts)
            return b'[]', 'application/json', url
        r = discover_asia(dict(family_name_en='SYNTHETIC', family_name_zh='SYNTHETIC'), 'CN', loader=loader)
        self.assertEqual(len(urls), 1)
        self.assertIn('nhc.gov.cn', urls[0])
        self.assertTrue(any(x.get('reason') == 'rights_permission_required' for x in r['source_receipts']))

    def test_completed_empty_catalogue_search_is_not_found(self):
        def loader(url, hosts):
            if "wp-json" in url:
                return b"[]", "application/json", url
            return b"<html><body>No results found</body></html>", "text/html", url

        result = discover_asia(
            dict(family_name_en="synthetic disease", family_name_ja="合成疾患"),
            "JP",
            loader=loader,
            catalogue_permissions=("minds.jcqhc.or.jp",),
        )

        self.assertEqual(result["status"], "not_found_in_checked_search")
        self.assertEqual(result["documents"], [])
        self.assertTrue(result["source_receipts"])
        self.assertTrue(all(
            row["status"] == "not_found_in_checked_search"
            for row in result["source_receipts"]
        ))

    def test_mixed_completed_and_unavailable_catalogues_are_partial(self):
        def loader(url, hosts):
            self.assertTrue(any(host.endswith("nhc.gov.cn") for host in hosts))
            return b"<html><body>No results found</body></html>", "text/html", url

        result = discover_asia(
            dict(family_name_en="synthetic disease", family_name_zh="合成疾病"),
            "CN",
            loader=loader,
        )

        statuses = {row["status"] for row in result["source_receipts"]}
        self.assertIn("not_found_in_checked_search", statuses)
        self.assertIn("source_unavailable", statuses)
        self.assertEqual(result["status"], "partial")

    def test_unparseable_catalogue_response_requires_manual_review(self):
        def loader(url, hosts):
            if "wp-json" in url:
                return b'{"results":[]}', "application/json", url
            return b"<html><body>No results found</body></html>", "text/html", url

        result = discover_asia(
            dict(family_name_en="synthetic disease", family_name_ja="合成疾患"),
            "JP",
            loader=loader,
            catalogue_permissions=("minds.jcqhc.or.jp",),
        )

        self.assertEqual(result["status"], "needs_manual_review")
        self.assertTrue(any(
            row["status"] == "needs_manual_review"
            for row in result["source_receipts"]
        ))


if __name__ == '__main__':
    unittest.main()

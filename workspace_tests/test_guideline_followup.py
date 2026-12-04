"""Acceptance of RC3 adapters; no actual external requests."""
import hashlib
import unittest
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


if __name__ == '__main__': unittest.main()

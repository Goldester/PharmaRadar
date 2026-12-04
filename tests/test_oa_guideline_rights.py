import unittest
from radar.oa_guideline_rights import checked_article


def xml(*urls, pmid='123', body_license=None):
    nodes = ''.join(f'<license xlink:href="{url}"/>' for url in urls)
    body = f'<license xlink:href="{body_license}"/>' if body_license else ''
    return (f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>'
            f'<article-id pub-id-type="pmid">{pmid}</article-id><permissions>{nodes}</permissions>'
            f'</article-meta></front><body>{body}</body></article>').encode()


class RightsTest(unittest.TestCase):
    def test_cc_by(self):
        _, license_url = checked_article(xml('http://creativecommons.org/licenses/by/4.0/'), '123')
        self.assertEqual(license_url, 'https://creativecommons.org/licenses/by/4.0/')

    def test_cc0(self):
        self.assertEqual(checked_article(xml('https://creativecommons.org/publicdomain/zero/1.0/'), '123')[1],
                         'https://creativecommons.org/publicdomain/zero/1.0/')

    def test_nc_nd_and_unknown(self):
        for url in ('https://creativecommons.org/licenses/by-nc/4.0/',
                    'https://creativecommons.org/licenses/by-nd/4.0/',
                    'https://example.invalid/license',
                    'https://creativecommons.org.evil.invalid/licenses/by/4.0/'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                checked_article(xml(url), '123')

    def test_body_license_not_article_license(self):
        with self.assertRaises(ValueError):
            checked_article(xml(body_license='https://creativecommons.org/licenses/by/4.0/'), '123')

    def test_conflicting_license(self):
        with self.assertRaises(ValueError):
            checked_article(xml('https://creativecommons.org/licenses/by/4.0/',
                                'https://creativecommons.org/licenses/by-nc/4.0/'), '123')

    def test_wrong_pmid(self):
        with self.assertRaises(ValueError):
            checked_article(xml('https://creativecommons.org/licenses/by/4.0/', pmid='456'), '123')


if __name__ == '__main__':
    unittest.main()

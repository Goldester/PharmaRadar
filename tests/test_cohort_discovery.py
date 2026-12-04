import unittest
from urllib.parse import parse_qs, urlsplit
from radar.commercial.cohort_discovery import discover, queries, extract
from radar.oa_guideline_rights import checked_article

ARTICLE = b'''<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
<article-id pub-id-type="pmid">123</article-id><permissions><license xlink:href="https://creativecommons.org/licenses/by/4.0/"/></permissions>
<abstract><p>Synthetic disease prevalence was 12.5% (10 of 80 participants).</p>
<p>Synthetic disease incidence rate was 8 per 100,000 person-years.</p>
<p>Other disease prevalence was 99%.</p></abstract></article-meta></front>
<body><sec sec-type="results"><title>Results</title><p>Synthetic disease treatment coverage was 20%.</p></sec></body>
<back><ref-list><p>Synthetic disease prevalence was 99%.</p></ref-list></back></article>'''


class Snap:
    def __init__(self, records, total=None):
        self.payload = {'hitCount': len(records) if total is None else total, 'resultList': {'result': records}}
    def reference(self):
        return {'url': 'https://example.invalid/search', 'sha256': 'a'*64, 'retrieved_at': '2000-01-01'}


class Client:
    def __init__(self, records=None, fail=(), total=None):
        self.records = records if records is not None else [dict(pmid='123', pmcid='PMC123', title='Synthetic', isOpenAccess='Y')]
        self.fail, self.total, self.calls = fail, total, []
    def get(self, url):
        self.calls.append(parse_qs(urlsplit(url).query))
        if len(self.calls) in self.fail:
            raise RuntimeError('offline')
        return Snap(self.records, self.total)


def loader(pmid, pmcid):
    root, license_url = checked_article(ARTICLE, pmid)
    return root, license_url, {'sha256':'b'*64}


class DiscoveryTest(unittest.TestCase):
    def test_three_independent_queries(self):
        q=queries('Synthetic disease', ['Alias'])
        self.assertEqual(len(q),3)
        self.assertTrue(all('TITLE_ABS:"Synthetic disease"' in x and 'TITLE_ABS:"Russia"' in x for x in q.values()))
        self.assertIn('incidence',q['epidemiology'])
        self.assertIn('severity',q['clinical_subgroups'])
        self.assertIn('treatment coverage',q['treatment_access'])

    def test_no_query_injection(self):
        for value in ('a" OR *:*', 'M-'+'a'*32, ''):
            with self.subTest(value=value), self.assertRaises(ValueError): queries(value)

    def test_metadata_only_and_deduplication(self):
        c=Client(); r=discover(c,'Synthetic disease')
        self.assertEqual(len(r['documents']),1)
        self.assertEqual(len(r['documents'][0]['query_kinds']),3)
        self.assertEqual(r['candidates'],[])
        self.assertTrue(all(x['resultType']==['lite'] for x in c.calls))

    def test_checked_article_candidates_not_finance(self):
        r=discover(Client(),'Synthetic disease',article_loader=loader)
        self.assertEqual(len(r['candidates']),4)
        self.assertEqual({x['unit_hint'] for x in r['candidates']},{'percent','per_100000_person_years',None})
        pair=next(x for x in r['candidates'] if x['metric_hint']=='sample_ratio')
        self.assertEqual((pair['numerator_candidate'],pair['denominator_candidate']),(10,80))
        for x in r['candidates']:
            self.assertFalse(x['usable_in_financial_model'])
            self.assertIsNone(x['territory']); self.assertIsNone(x['cohort']); self.assertIsNone(x['observation_period'])
            self.assertEqual(len(x['locator']['paragraph_sha256']),64)
            self.assertNotIn('original',x)

    def test_restricted_article(self):
        def restricted(pmid,pmcid):
            root, lic=checked_article(ARTICLE.replace(b'/by/4.0/',b'/by-nc/4.0/'),pmid)
            return root,lic,{}
        r=discover(Client(),'Synthetic disease',article_loader=restricted)
        self.assertEqual(r['candidates'],[])
        self.assertEqual(r['documents'][0]['full_text_status'],'unavailable_or_rights_unconfirmed')

    def test_partial_source_failure(self):
        r=discover(Client(fail=(1,)),'Synthetic disease')
        self.assertEqual(r['searches'][0]['status'],'source_unavailable')
        self.assertEqual(r['status'],'needs_manual_review')

    def test_no_results_and_offline_differ(self):
        self.assertEqual(discover(Client([]),'Synthetic disease')['status'],'not_found_in_checked_search')
        self.assertEqual(discover(Client(fail=(1,2,3)),'Synthetic disease')['status'],'source_unavailable')
        self.assertEqual(discover(Client([],total=9),'Synthetic disease')['status'],'source_unavailable')

    def test_fulltext_limit(self):
        rows=[dict(pmid=str(i),pmcid='PMC'+str(i),isOpenAccess='Y') for i in range(5)]
        calls=[]
        def missing(pmid,pmcid):
            calls.append(pmid); raise OSError('missing')
        r=discover(Client(rows),'Synthetic disease',article_loader=missing,full_text_limit=2)
        self.assertEqual(len(calls),2)
        self.assertEqual(r['full_text_attempts'],2)

    def test_explicit_count_and_coverage_no_inference(self):
        raw=ARTICLE.replace(b'Synthetic disease prevalence was 12.5%',b'Synthetic disease registered patients numbered 1,234. Synthetic disease prevalence was 12.5%')
        def count_loader(pmid,pmcid):
            root,lic=checked_article(raw,pmid)
            return root,lic,{'sha256':'c'*64}
        r=discover(Client(total=20),'Synthetic disease',article_loader=count_loader)
        count=next(x for x in r['candidates'] if x['metric_hint']=='reported_count')
        self.assertEqual(count['raw_value'],'1,234')
        self.assertEqual(count['unit_hint'],'persons_or_cases_unverified')
        self.assertIsNone(count['territory'])
        self.assertFalse(count['usable_as_eligible_population'])
        self.assertEqual(r['coverage_summary']['permitted_full_texts'],1)
        self.assertEqual(r['coverage_summary']['truncated_queries'],3)
        self.assertEqual(r['coverage_summary']['numeric_candidates'],5)
        metadata=discover(Client(),'Synthetic disease')
        self.assertFalse(metadata['coverage_summary']['full_text_enabled'])
        self.assertEqual(metadata['coverage_summary']['full_text_not_checked'],1)

    def test_count_excludes_ages_rates_and_ratios(self):
        from radar.commercial.cohort_discovery import COUNT
        for phrase in ("registered patients were 12%", "treated patients were 8 years old",
                       "registered patients numbered 12%", "eligible cases numbered 40 of 100 patients",
                       "incident cases numbered 12 per 100,000", "registered patients numbered 12.5%",
                       "registered patients numbered 1,234.5"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(COUNT.search(phrase))
        self.assertEqual(COUNT.search("registered patients numbered 1,234 in 2020")[1],"1,234")
        self.assertEqual(COUNT.search("eligible cases count was 350")[1],"350")

    def test_not_open_access_never_loaded(self):
        r=discover(Client([dict(pmid='123',pmcid='PMC123',isOpenAccess='N')]),'Synthetic disease',article_loader=loader)
        self.assertEqual(r['full_text_attempts'],0)


if __name__ == '__main__': unittest.main()

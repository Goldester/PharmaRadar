"""Synthetic arbitrary-name regression; no disease/INN fixture whitelist."""
import unittest
from radar.commercial.registry_identity_hint import probe
from radar.commercial.identity_resolution import transliteration_variants

class RegistrySpellingTests(unittest.TestCase):
    def identity(self,name,status="unresolved"):
        return dict(query=name,status=status,review_status="pending",
                    clinical_search_terms=[],russian_name_candidates=[])

    def lookup(self,matched,calls,kind="DRUG"):
        def search(client,program,size,max_pages):
            term=program["label"];calls.append((term,size,max_pages))
            return dict(exact_matches=[dict(nct="NCT00000001",matched_interventions=[term],
                matched_intervention_types=[kind])] if term in matched else [],
                searches=[dict(term=term,status="ok")])
        return search

    def test_arbitrary_names_one_exact_spelling(self):
        for name in ("фенозувир","цимелотан","юмифлоксан"):
            with self.subTest(name=name):
                variants=transliteration_variants(name,limit=4)
                calls=[]
                original=self.identity(name)
                result=probe(None,original,lookup=self.lookup({variants[-1]},calls))
                self.assertEqual(result["clinical_search_terms"],[variants[-1]])
                self.assertEqual(result["status"],"transliteration_registry_search_only")
                self.assertIsNone(result["international_inn_candidate"])
                self.assertFalse(result["registry_spelling_probe"]["identity_confirmed"])
                self.assertEqual(original["clinical_search_terms"],[])
                self.assertLessEqual(len(calls),4)
                self.assertTrue(all(x[2]==1 for x in calls))

    def test_competing_names_fail_closed(self):
        name="ксилозан"
        variants=transliteration_variants(name,limit=4)
        self.assertGreaterEqual(len(variants),2)
        result=probe(None,self.identity(name),lookup=self.lookup(set(variants),[]))
        self.assertEqual(result["status"],"ambiguous_registry_spelling")
        self.assertEqual(result["clinical_search_terms"],[])

    def test_unverified_transliteration_terms_are_refined_by_exact_registry_match(self):
        name="фенозувир"; variants=transliteration_variants(name,limit=4); calls=[]
        original=self.identity(name,"russian_name_candidate")
        original.update(clinical_search_terms=variants,
                        clinical_search_terms_basis="unverified_transliteration_search_hints",
                        clinical_search_terms_verified=False)
        result=probe(None,original,lookup=self.lookup({variants[-1]},calls))
        self.assertEqual(result["clinical_search_terms"],[variants[-1]])
        self.assertEqual(result["status"],"transliteration_registry_search_only")
        self.assertEqual(result["clinical_search_terms_basis"],"unverified_transliteration_search_hints")
        self.assertFalse(result["clinical_search_terms_verified"])
        self.assertLessEqual(len(calls),4)

    def test_not_drug_and_existing_ambiguity(self):
        name="ксилозан"; variants=transliteration_variants(name,limit=4)
        result=probe(None,self.identity(name),lookup=self.lookup(set(variants),[],kind="DEVICE"))
        self.assertEqual(result["clinical_search_terms"],[])
        calls=[]
        for status in ("ambiguous","crosswalk_conflict","truncated_search_requires_review","crosswalk_invalid"):
            original=self.identity(name,status)
            self.assertEqual(probe(None,original,lookup=self.lookup(set(variants),calls)),original)
        self.assertEqual(calls,[])

    def test_no_source_is_not_no_drug(self):
        def unavailable(*a,**kw):raise OSError("synthetic")
        result=probe(None,self.identity("фенозувир"),lookup=unavailable)
        self.assertEqual(result["status"],"unresolved")
        self.assertEqual(result["clinical_search_terms"],[])
        self.assertTrue(all(x["status"]=="source_unavailable" for x in result["registry_spelling_probe"]["observations"]))

if __name__=="__main__":unittest.main()

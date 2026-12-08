import unittest

from radar.icd_reference import key, resolve


REFERENCE = (
    {
        "G20": "Parkinson disease",
        "K50": "Crohn disease [regional enteritis]",
        "K50.0": "Crohn disease of small intestine",
        "K50.1": "Crohn disease of large intestine",
        "K50.9": "Crohn disease, unspecified",
        "C34": "Malignant neoplasm of bronchus and lung",
        "C18": "Malignant neoplasm of colon",
    },
    {
        "G20": ["Болезнь Паркинсона"],
        "K50": ["Болезнь Крона"],
    },
    {"who": {"url": "https://example.org/icd", "sha256": "fixture"}},
)


class ICDTextResolutionTests(unittest.TestCase):
    def test_english_possessive_eponyms_normalize_to_preferred_label(self):
        self.assertEqual(key("Parkinson's disease"), "parkinson disease")
        self.assertEqual(key("Crohn’s disease"), "crohn disease")

    def test_parkinsons_text_name_resolves_to_unique_icd_code(self):
        result = resolve("Parkinson's disease", reference=REFERENCE)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["selected"]["code"], "G20")
        self.assertEqual(result["selected"]["name_match_basis"], "ICD_reference_exact")

    def test_crohns_exact_family_label_wins_over_descendant_subtypes(self):
        result = resolve("Crohn's disease", reference=REFERENCE)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["selected"]["code"], "K50")
        self.assertEqual(result["selected"]["name_match_basis"], "ICD_reference_exact")
        self.assertEqual(result["candidate_count"], 1)

    def test_broad_malignant_neoplasm_query_stays_ambiguous(self):
        result = resolve("malignant neoplasm", reference=REFERENCE)
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["selected"])
        self.assertEqual(result["candidate_count"], 2)
        self.assertEqual({row["code"] for row in result["candidates"]}, {"C18", "C34"})


if __name__ == "__main__":
    unittest.main()

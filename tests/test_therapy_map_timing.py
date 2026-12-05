import unittest

from radar.therapy_map import resolve, timing


class TestTherapyMapTiming(unittest.TestCase):
    def test_year_only_edition_does_not_become_first_inclusion_date(self):
        row = {"doc_id": "ru-ad-2024", "polarity": "positive",
               "inns": ["dupilumab"], "class_id": None, "cohort": "adults",
               "line": "systemic"}
        doc = {"id": "ru-ad-2024", "edition": "2024", "country": "RU",
               "disease": "atopic dermatitis", "series": "ad-guideline"}
        result = timing(row, {doc["id"]: doc}, [row])
        self.assertEqual(result["edition_date"], "2024")
        self.assertEqual(result["edition_precision"], "year")
        self.assertIsNone(result["first_documented_inclusion_date"])
        self.assertIsNone(result["first_documented_inclusion_precision"])
        self.assertIsNone(result["exact_date"])

    def test_explicit_first_inclusion_is_separate_from_edition(self):
        row = {"doc_id": "ru-ad-2024", "polarity": "positive",
               "inns": ["dupilumab"], "class_id": None, "cohort": "adults",
               "line": "systemic",
               "explicit_inclusion": {"date": "2021-08", "precision": "month",
                                      "source_url": "https://example.org/history",
                                      "section": "2.3"}}
        doc = {"id": "ru-ad-2024", "edition": "2024", "country": "RU",
               "disease": "atopic dermatitis", "series": "ad-guideline"}
        result = timing(row, {doc["id"]: doc}, [row])
        self.assertEqual(result["edition_date"], "2024")
        self.assertEqual(result["first_documented_inclusion_date"], "2021-08")
        self.assertEqual(result["first_documented_inclusion_precision"], "month")
        self.assertEqual(result["first_documented_inclusion_source"]["section"], "2.3")

    def test_icd_codes_are_resolved_by_code_not_by_drug_name(self):
        index = {
            "diseases": [
                {"id": "ad", "name_en": "Atopic dermatitis", "name_ru": "Атопический дерматит",
                 "codes": ["L20"], "aliases": []},
                {"id": "epilepsy", "name_en": "Epilepsy", "name_ru": "Эпилепсия",
                 "codes": ["G40"], "aliases": []},
            ],
            "ambiguities": {},
        }
        self.assertEqual(resolve("L20", index)["selected"]["id"], "ad")
        self.assertEqual(resolve("G40", index)["selected"]["id"], "epilepsy")

"""Acceptance of the class recognizer through the existing RU document pipeline."""
import unittest
from radar import ru_guideline_discovery as discovery, ru_guideline_extract as extract


MAPPING = dict(identity="id", title="title", codes=["codes"], age="age")
SELECTED = dict(code="X00", family_code="X00", family_name_ru="Синтетическая нозология")
RECEIPT = dict(sha256="a"*64, grls={"status":"not_installed"})
GRADE = "УУР A (УДД 2)"


def report(codes, text, lex=None):
    rows = [dict(id="123_1", title=SELECTED["family_name_ru"], codes=codes, age="Взрослые")]
    def check(doc):
        parsed, stats = extract.extract_pages(
            ["3. Лечение\n3.1 Синтетический раздел\n" + text + "\n" + GRADE],
            doc, lex or {}, RECEIPT)
        return dict(status="found_pdf", extraction=stats, evidence=parsed)
    return discovery.discover_ru(SELECTED, loader=lambda: ((rows,MAPPING,"b"*64,list(MAPPING)),"synthetic"), check=check)


class ClassIntegration(unittest.TestCase):
    def test_class_replaces_unclassified_without_grls(self):
        out = report("X00", "Рекомендуется назначение ингибиторов НГЛТ-2.")
        row, = out["guideline_evidence"]
        self.assertEqual(row["kind"],"class")
        self.assertEqual(row["class_id"],"ru_lexical:sglt2_inhibitors")
        self.assertEqual(out["guideline_candidates"],[])
        self.assertEqual(row["inns"],[])
        self.assertFalse(row["consumer_drug_projection_allowed"])
        self.assertEqual(out["documents"][0]["official_pdf_check"]["extraction"]["class_blocks"],1)

    def test_multi_family_is_document_evidence_only(self):
        out = report("X00, X01", "Рекомендуется назначение статинов.")
        self.assertEqual(out["guideline_evidence"],[])
        row, = out["related_document_evidence"]
        self.assertEqual(row["document_polarity"],"positive")
        self.assertIsNone(row["polarity"])
        self.assertEqual(row["timing"]["status"],"needs_manual_review")
        self.assertEqual(row["document_code_families"],["X00","X01"])

    def test_existing_regimen_record_not_duplicated(self):
        lex = extract.lexicon_from_names({"синтетицин":{"row":4}})
        out = report("X00", "Рекомендуется назначение статинов, включая синтетицин.", lex)
        row, = out["guideline_evidence"]
        self.assertEqual(row["kind"],"regimen")
        self.assertEqual(row["class_mentions"][0]["class_id"],"ru_lexical:statins")
        self.assertEqual(row["class_context_status"],"machine_extracted_class")
        self.assertEqual(len(row["drug_mentions"]),1)

    def test_negative_class_remains_candidate(self):
        out = report("X00", "Не рекомендовано назначение статинов.")
        self.assertEqual(out["guideline_evidence"],[])
        row, = out["guideline_candidates"]
        self.assertEqual(row["evidence_status"],"class_context_candidate")
        self.assertIsNone(row["polarity"])


if __name__ == "__main__":
    unittest.main()

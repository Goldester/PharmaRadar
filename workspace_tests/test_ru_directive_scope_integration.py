"""Scope routing through real extract_pages and discover_ru, synthetic texts only."""
import unittest
from radar import ru_guideline_discovery as discovery, ru_guideline_extract as extract

MAPPING = dict(identity="id", title="title", codes=["codes"])
RECEIPT = dict(sha256="a"*64, grls={"status":"not_installed"}, title_identity={"status":"found"})
GRADE = "УУР A (УДД 2)"
CODES = "X00, X01, X00.1"


def report(code, text, *, title_identity="found", lex=None):
    selected = dict(code=code, family_code=code.split(".")[0], family_name_ru="Синтетическая нозология")
    rows = [dict(id="123_1",title=selected["family_name_ru"],codes=CODES)]
    def check(doc):
        receipt = dict(RECEIPT,title_identity={"status":title_identity})
        parsed, stats = extract.extract_pages(["3. Лечение\n" + text],doc,lex or {},receipt)
        return dict(status="found_pdf",extraction={**receipt,**stats},evidence=parsed)
    return discovery.discover_ru(selected,loader=lambda: ((rows,MAPPING,"b"*64,list(MAPPING)),"synthetic"),check=check)


class DirectiveScopeIntegration(unittest.TestCase):
    def test_two_codes_separate(self):
        text = "\n".join(["3.1 Синтетический раздел",
                         "Пациентам с X00 рекомендуется назначение статинов.",GRADE,
                         "Пациентам с X01 рекомендуется назначение диуретиков.",GRADE])
        for code, key in (("X00","statins"),("X01","diuretics")):
            with self.subTest(code=code):
                out=report(code,text)
                row,=out["guideline_evidence"]
                self.assertEqual(row["class_id"],"ru_lexical:"+key)
                self.assertEqual(row["query_scope_code"],code)
                self.assertFalse(row["clinical_applicability_verified"])
                self.assertFalse(row["redistribution_allowed"])
                other,=out["related_document_evidence"]
                self.assertIsNone(other["polarity"])

    def test_heading_only_and_conflicting_heading_stay_document_level(self):
        for text in ("3.1 X00\nРекомендуется назначение статинов.\n"+GRADE,
                     "3.1 X01\nПациентам с X00 рекомендуется назначение статинов.\n"+GRADE):
            out=report("X00",text)
            self.assertEqual(out["guideline_evidence"],[])
            self.assertEqual(len(out["related_document_evidence"]),1)

    def test_exact_subtype_does_not_become_family(self):
        text="3.1 Синтетический раздел\nПациентам с X00.1 рекомендуется назначение статинов.\n"+GRADE
        self.assertEqual(len(report("X00.1",text)["guideline_evidence"]),1)
        self.assertEqual(report("X00",text)["guideline_evidence"],[])

    def test_unverified_identity(self):
        text="3.1 Синтетический раздел\nПациентам с X00 рекомендуется назначение статинов.\n"+GRADE
        self.assertEqual(report("X00",text,title_identity="needs_manual_review")["guideline_evidence"],[])

    def test_named_regimen_remains_machine_review(self):
        text="3.1 Синтетический раздел\nПациентам с X00 рекомендуется назначение синтетицинa.\n"+GRADE
        lex=extract.lexicon_from_names({"синтетицин":{"row":4}})
        # Use Cyrillic inflection, not a Latin lookalike.
        out=report("X00",text.replace("синтетицинa","синтетицина"),lex=lex)
        row,=out["guideline_evidence"]
        self.assertEqual(row["kind"],"regimen")
        self.assertEqual(row["directive_scope"]["cohort_code"],"X00")
        self.assertFalse(row["clinical_applicability_verified"])

    def test_negative_class_is_not_promoted(self):
        text="3.1 Синтетический раздел\nПациентам с X00 не рекомендовано назначение статинов.\n"+GRADE
        out=report("X00",text)
        self.assertEqual(out["guideline_evidence"],[])
        row,=out["guideline_candidates"]
        self.assertIsNone(row["polarity"])


if __name__=="__main__": unittest.main()

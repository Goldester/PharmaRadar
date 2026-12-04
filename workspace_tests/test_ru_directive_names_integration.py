"""Integration acceptance for name matching in RU guideline scope (synthetic)."""
import unittest
from radar import ru_guideline_discovery as discovery, ru_guideline_extract as extract
from radar.ru_directive_names import NameIndex

SOURCES={k:dict(status="found",sha256=c*64) for k,c in [("en","a"),("ru","b")]}
EN={"X00":"Synthetic one","X00.1":"Synthetic subtype","X01":"Synthetic other"}
RU={"X00":["Синтетическая болезнь органа"],"X00.1":["Синтетическая болезнь органа 1 степени"],"X01":["Синтетическая анемия"]}
MAPPING=dict(identity="id",title="title",codes=["codes"])
GRADE="УУР A (УДД 2)"


def report(code, text, codes="X00, X01, X00.1", sources=SOURCES):
    selected=dict(code=code,family_code=code.split(".")[0],family_name_ru="Синтетическая нозология")
    records=[dict(id="123_1",title=selected["family_name_ru"],codes=codes)]
    names=NameIndex(EN,RU,sources)
    def check(doc):
        receipt=dict(sha256="c"*64,grls={"status":"not_installed"},title_identity={"status":"found"})
        rows,stats=extract.extract_pages(["3. Лечение\n"+text+"\n"+GRADE],doc,{},receipt,name_index=names)
        return dict(status="found_pdf",extraction={**receipt,**stats},evidence=rows)
    return discovery.discover_ru(selected,loader=lambda:((records,MAPPING,"b"*64,list(MAPPING)),"synthetic"),check=check)


class NameScopeIntegration(unittest.TestCase):
    def test_named_cohort_routed_to_exact_code(self):
        text="3.1 Синтетический раздел\nПациентам с синтетической анемией рекомендуется назначение диуретиков."
        out=report("X01",text)
        row,=out["guideline_evidence"]
        self.assertEqual(row["query_scope_code"],"X01")
        self.assertEqual(row["document_scope"],"explicit_cohort_reference_name_machine_review_required")
        self.assertFalse(row["clinical_applicability_verified"])
        self.assertFalse(row["redistribution_allowed"])
        self.assertEqual(report("X00",text)["guideline_evidence"],[])

    def test_same_family_multiple_subcodes_require_scope(self):
        out=report("X00","3.1 Синтетический раздел\nРекомендуется назначение статинов.",codes="X00, X00.1")
        self.assertEqual(out["guideline_evidence"],[])
        self.assertEqual(len(out["related_document_evidence"]),1)
        text="3.1 Синтетический раздел\nПациентам с синтетической болезнью органа рекомендуется назначение статинов."
        self.assertEqual(len(report("X00",text,codes="X00, X00.1")["guideline_evidence"]),1)
        self.assertEqual(report("X00.1",text,codes="X00, X00.1")["guideline_evidence"],[])

    def test_missing_reference_keeps_document_only(self):
        text="3.1 Синтетический раздел\nПациентам с синтетической анемией рекомендуется назначение диуретиков."
        self.assertEqual(report("X01",text,sources={})["guideline_evidence"],[])

    def test_single_code_conflict_not_promoted(self):
        text="3.1 Синтетический раздел\nПациентам с синтетической анемией рекомендуется назначение диуретиков."
        self.assertEqual(report("X00",text,codes="X00")["guideline_evidence"],[])

    def test_heading_only_never_promotes_nonexact_document(self):
        text="3.1 Синтетическая анемия\nРекомендуется назначение диуретиков."
        self.assertEqual(report("X01",text)["guideline_evidence"],[])


if __name__=="__main__": unittest.main()

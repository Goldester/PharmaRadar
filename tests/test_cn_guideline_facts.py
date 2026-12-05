from radar import cn_guideline_facts
import unittest

class TestChinaGuidelineFacts(unittest.TestCase):
    def test_china_metadata_catalogue_covers_new_and_control_cases_without_recommendations(self):
        for code in ("G20", "E11", "C34", "I27.0"):
            docs, rows = cn_guideline_facts.checked_facts({"code": code})
            assert docs, code
            assert rows == [], code
            assert all(d["status"] == "needs_manual_review" for d in docs)
            assert all(d["source_status"] == "found_metadata_only" for d in docs)
    
    
    def test_china_cteph_and_achd_pah_are_not_projected_to_all_pah(self):
        docs, _ = cn_guideline_facts.checked_facts({"code": "I27.0"})
        by_id = {d["id"]: d for d in docs}
        assert by_id["CN:CMA:CTEPH:2024"]["match_scope"] == "related_group_not_exact"
        assert by_id["CN:CMA:ACHD_PAH:2026"]["match_scope"] == "related_subtype_not_all_PAH"

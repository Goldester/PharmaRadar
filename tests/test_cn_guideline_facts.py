from radar import cn_guideline_facts
import unittest

class TestChinaGuidelineFacts(unittest.TestCase):
    def test_china_metadata_catalogue_covers_new_and_control_cases_without_recommendations(self):
        for code in ("G20", "G40", "E11", "C34", "I27.0"):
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

    def test_china_focal_epilepsy_consensus_is_related_metadata_not_all_g40(self):
        docs, rows = cn_guideline_facts.checked_facts({"code": "G40"})
        assert len(docs) == 1
        assert rows == []
        doc = docs[0]
        assert doc["document_type"] == "expert_consensus"
        assert doc["pmid"] == "40121855"
        assert doc["doi"] == "10.1016/j.seizure.2025.02.016"
        assert doc["match_scope"] == "related_subtype_not_all_epilepsy"
        assert doc["rights_status"] == "publisher_license_not_verified_metadata_only"
        assert "not a national NHC guideline" in doc["scope"]

    def test_china_crohn_guideline_is_found_as_metadata_only_with_non_derivative_rights(self):
        docs, rows = cn_guideline_facts.checked_facts({"code": "K50"})
        assert len(docs) == 1
        assert rows == []
        doc = docs[0]
        assert doc["id"] == "CN:CMA:CROHN:2023:2024"
        assert doc["source_status"] == "found_metadata_only"
        assert doc["status"] == "needs_manual_review"
        assert doc["rights_status"] == "CC_BY_NC_ND_4.0_metadata_only_no_derivative_extraction"
        assert doc["license_url"] == "https://creativecommons.org/licenses/by-nc-nd/4.0/"
        assert doc["publication_date"] == "2024-07-20"

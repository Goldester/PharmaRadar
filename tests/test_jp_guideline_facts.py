from radar import jp_guideline_facts
import unittest

class TestJapanGuidelineFacts(unittest.TestCase):
    def test_japan_parkinson_guideline_is_metadata_only_and_rights_limited(self):
        docs, rows = jp_guideline_facts.checked_facts({"code": "G20"})
        assert rows == []
        assert len(docs) == 1
        doc = docs[0]
        assert doc["edition"] == "2018"
        assert doc["status"] == "needs_manual_review"
        assert doc["source_status"] == "found_metadata_only"
        assert doc["rights_status"] == "manual_permission_required"
    
    
    def test_japan_t2d_and_lung_cancer_have_distinct_edition_metadata(self):
        t2d, t2d_rows = jp_guideline_facts.checked_facts({"code": "E11"})
        lung, lung_rows = jp_guideline_facts.checked_facts({"code": "C34"})
        assert t2d_rows == lung_rows == []
        assert t2d[0]["edition"] == "2024"
        assert t2d[0]["document_type"] == "society_consensus_statement"
        assert lung[0]["edition"] == "2026"
        assert "histology, stage" in lung[0]["scope"]
    
    
    def test_japan_pulmonary_hypertension_keeps_nc_nd_rights_and_scope(self):
        docs, rows = jp_guideline_facts.checked_facts({"code": "I27.0"})
        assert rows == []
        assert docs[0]["edition"] == "2025"
        assert docs[0]["publication_date"] == "2026-09-25"
        assert docs[0]["rights_status"] == "CC_BY_NC_ND_metadata_only_no_derivative_extraction"
        assert "not an I27.0-only" in docs[0]["scope"]

    def test_japan_crohn_guideline_is_official_metadata_only_until_permission(self):
        docs, rows = jp_guideline_facts.checked_facts({"code": "K50"})
        assert len(docs) == 1
        assert rows == []
        doc = docs[0]
        assert doc["id"] == "JP:JSGE:IBD:CROHN:2020"
        assert doc["source_status"] == "found_metadata_only"
        assert doc["status"] == "needs_manual_review"
        assert doc["rights_status"] == "permission_required_no_derivative_extraction"
        assert doc["publication_date"] == "2020-11-15"

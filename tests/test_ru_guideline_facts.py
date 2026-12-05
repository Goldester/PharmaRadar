from radar import ru_guideline_facts
import unittest

class TestRussianGuidelineFacts(unittest.TestCase):
    def test_russian_validation_documents_are_metadata_only_and_scope_limited(self):
        for code in ("G20", "E11", "C34", "I27.0"):
            docs, rows = ru_guideline_facts.checked_facts({"code": code})
            assert len(docs) == 1
            assert rows == []
            assert docs[0]["status"] == "needs_manual_review"
            assert docs[0]["source_status"] == "found_metadata_only"
            assert docs[0]["url"].startswith("https://cr.minzdrav.gov.ru/")
        assert ru_guideline_facts.checked_facts({"code": "E11"})[0][0]["match_scope"] == "subcodes_only"
        assert ru_guideline_facts.checked_facts({"code": "I27.0"})[0][0]["match_scope"] == "related_group_not_exact"

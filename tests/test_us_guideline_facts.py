from radar import us_guideline_facts
import unittest

class TestUSGuidelineFacts(unittest.TestCase):
    def test_aan_parkinson_recommendations_keep_early_stage_and_strength(self):
        docs, rows = us_guideline_facts.checked_facts({"code": "G20"})
        assert [doc["id"] for doc in docs] == ["US:AAN:PD:2002", "US:AAN:PD:2021"]
        assert len(rows) == 5
        by_section = {row["section"]: row for row in rows}
        assert by_section["Recommendation 1b"]["inns"] == ["levodopa"]
        assert by_section["Recommendation 1b"]["strength"] == "Level B"
        assert by_section["Recommendation 1b"]["timing"]["first_documented_inclusion_date"] == "1993"
        assert by_section["Recommendation 1b"]["timing"]["precision"] == "year"
        assert by_section["Recommendation 1c"]["cohort"]["age_upper_exclusive"] == 60
        assert by_section["Recommendation 1c"]["timing"]["first_documented_inclusion_date"] == "2002-01-08"
        assert by_section["Recommendation 1c"]["timing"]["precision"] == "day"
        assert by_section["Recommendation 1d"]["polarity"] == "negative"
        assert by_section["Recommendation 1d"]["timing"]["first_documented_inclusion_date"] is None
    assert by_section["Recommendation 1d"]["timing"]["evidence_doc_ids"] == ["US:AAN:PD:2021"]
        assert by_section["Recommendation 2a"]["form"] == "immediate-release"
        assert by_section["Recommendation 2a"]["timing"]["first_documented_inclusion_date"] is None
        assert by_section["Recommendation 6b"]["strength"] == "Level C"
        assert by_section["Recommendation 6b"]["timing"]["first_documented_inclusion_date"] is None
        for section in ("Recommendation 1b", "Recommendation 1c", "Recommendation 1d"):
            assert by_section[section]["timing"]["evidence_doc_ids"] == ["US:AAN:PD:2002", "US:AAN:PD:2021"]
        for section in ("Recommendation 2a", "Recommendation 6b"):
            assert by_section[section]["timing"]["evidence_doc_ids"] == ["US:AAN:PD:2021"]
        assert all(row["review_status"] == "source_checked_needs_clinical_review" for row in rows)
    
    
    def test_us_crohn_guidelines_keep_adult_and_moderate_severe_scope_distinct(self):
        docs, rows = us_guideline_facts.checked_facts({"code": "K50"})
        assert rows == []
        assert [doc["id"] for doc in docs] == ["US:ACG:CD:2025", "US:AGA:CD:2025"]
        by_id = {doc["id"]: doc for doc in docs}
        assert "suspected, newly diagnosed or established" in by_id["US:ACG:CD:2025"]["scope"]
        assert "fistulizing and stricturing" in by_id["US:ACG:CD:2025"]["scope"]
        assert "moderate-to-severely active" in by_id["US:AGA:CD:2025"]["scope"]
        assert by_id["US:AGA:CD:2025"]["publication_date"] == "2025-11-20"
        assert by_id["US:AGA:CD:2025"]["source_date"] == "2026-03"
        assert all(doc["source_status"] == "found_metadata_only" for doc in docs)
        assert all(doc["status"] == "needs_manual_review" for doc in docs)

    def test_us_control_guidelines_are_metadata_only_and_stratum_limited(self):
        for code in ("E11", "C34", "I27.0"):
            docs, rows = us_guideline_facts.checked_facts({"code": code})
            assert len(docs) == 1
            assert rows == []
            assert docs[0]["status"] == "needs_manual_review"
            assert docs[0]["source_status"] == "found_metadata_only"
        assert "Stage IV" in us_guideline_facts.checked_facts({"code": "C34"})[0][0]["scope"]
        assert "Adult PAH" in us_guideline_facts.checked_facts({"code": "I27.0"})[0][0]["scope"]

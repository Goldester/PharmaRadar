import unittest

from tools.accept_commercial_inn_cases import classify_probe


class TestCommercialProbeStatus(unittest.TestCase):
    def test_completed_source_probe_is_done(self):
        status, errors = classify_probe({
            "job": "done", "error": None, "literature": "ok", "indications": [],
        })
        self.assertEqual(status, "done")
        self.assertEqual(errors, [])

    def test_partial_literature_is_not_misreported_as_done(self):
        status, errors = classify_probe({
            "job": "done", "error": None, "literature": "partial", "indications": [],
        })
        self.assertEqual(status, "partial")
        self.assertEqual(errors, ["global_literature_partial"])

    def test_literature_error_is_partial_not_top_level_timeout(self):
        status, errors = classify_probe({
            "job": "done", "error": None, "literature": "error", "indications": [],
        })
        self.assertEqual(status, "partial")
        self.assertEqual(errors, ["global_literature_error"])

    def test_indication_error_is_reported_as_partial(self):
        status, errors = classify_probe({
            "job": "done", "error": None, "literature": "ok",
            "indications": [{"error": True}],
        })
        self.assertEqual(status, "partial")
        self.assertEqual(errors, ["indication_dossier_error"])

    def test_top_level_timeout_takes_precedence(self):
        status, errors = classify_probe({
            "job": "timeout", "error": None, "literature": "partial", "indications": [],
        })
        self.assertEqual(status, "timeout")
        self.assertEqual(errors, ["global_literature_partial"])

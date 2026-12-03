"""Missing decisions and verified zero candidates have different meanings."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from pharmaradar.analysis import shap_available
from pharmaradar.packages import Problem, digest


@unittest.skipUnless(shap_available(), "optional engine")
class DecisionCache(unittest.TestCase):
    def test_explicit_empty_and_wrong_generation(self):
        import polars as pl
        from pharmaradar.supplement import cached, decisions

        with TemporaryDirectory() as work:
            cache = Path(work)
            path = cache / "batch"
            path.mkdir()
            data = path / "historical_mira.parquet"
            ner = path / "historical_mira_ner.parquet"
            pl.DataFrame({"label": ["A", "B"], "typed_ids": [[], ["test-id"]]}).write_parquet(data)
            pl.DataFrame({"label": ["A"]}).write_parquet(ner)
            receipt = dict(
                engine="E", decisions_sha256=digest(data), ner_evidence=dict(artifact_sha256=digest(ner))
            )
            (path / "historical_mira.json").write_text(json.dumps(receipt))
            self.assertEqual(cached(cache, ["A", "C"], "E"), {"A": []})
            self.assertEqual(decisions({}, cache, ["A", "B"], "E"), {"A": [], "B": ["test-id"]})
            self.assertEqual(cached(cache, ["A"], "wrong"), {})
            ner.write_bytes(b"truncated")
            with self.assertRaises(Problem):
                cached(cache, ["A"], "E")

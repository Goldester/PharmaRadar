import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pharmaradar import analysis, september
from pharmaradar.packages import Problem, digest


@unittest.skipUnless(analysis.shap_available(), "optional model dependencies")
class SeptemberLedger(unittest.TestCase):
    def setUp(self):
        import polars as pl

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.ledger = self.folder / "reports/identity_fallback_v2/assignments.parquet"
        self.ledger.parent.mkdir(parents=True)
        self.aliases = self.folder / "aliases.parquet"
        self.arms = self.folder / "arms.parquet"
        nct = "NCT00000101"
        # Two arms share one comparator intervention. The roster must contain
        # exactly one comparator row and only one experimental pair.
        pl.DataFrame(
            dict(
                nct_id=[nct] * 3,
                intervention_id=["1", "2", "2"],
                name=["Empagliflozin", "Metformin", "Metformin"],
                design_group_id=["1", "2", "3"],
                background=[False] * 3,
                group_type=["EXPERIMENTAL", "ACTIVE_COMPARATOR", "ACTIVE_COMPARATOR"],
            )
        ).write_parquet(self.arms)
        pl.DataFrame(dict(nct_id=[nct], intervention_id=["2"], name=["brand"])).write_parquet(self.aliases)
        pl.DataFrame(
            dict(
                nct_id=[nct] * 2,
                intervention_id=["1", "2"],
                new_id=["m1", "m2"],
                raw=["Empagliflozin", "Metformin"],
                display=["EMPAGLIFLOZIN", "METFORMIN"],
                new_method=["mira", "legacy_internal"],
                aliases=[[], ["brand"]],
                mira_candidate=[True, False],
                fallback_called=[False, True],
            )
        ).write_parquet(self.ledger)
        self.selected = pl.DataFrame(
            dict(
                nct_id=[nct],
                molecule_id=["m1"],
                display=["EMPAGLIFLOZIN"],
                mira_nct_agrees=[True],
                role=["investigational"],
            )
        )
        pins = patch.multiple(
            september, ASSIGNMENTS=digest(self.ledger), ARMS=digest(self.arms), ALIASES=digest(self.aliases)
        )
        pins.start()
        self.addCleanup(pins.stop)

    def replay(self):
        return september.complete(
            {"assets": self.folder}, self.folder, self.aliases, self.selected, lambda _: None
        )

    def test_comparator_restored_once_and_excluded_from_scoring(self):
        from phase_rank.identity import molecular_programs

        links = self.replay()
        self.assertTrue(molecular_programs(links).select(self.selected.columns).equals(self.selected))
        self.assertEqual(links.height, 2)
        (other,) = [v for v in links.to_dicts() if v["role"] == "comparator"]
        self.assertIsNone(other["mira_nct_agrees"])
        self.assertTrue(other["fallback_called"])
        self.assertEqual(other["source_aliases"], ["brand"])
        self.assertEqual(other["method"], ["legacy_internal"])

    def test_absent_or_changed_inputs_require_normalization(self):
        for file in (self.ledger, self.arms, self.aliases):
            value = file.read_bytes()
            file.write_bytes(b"changed")
            self.assertIsNone(self.replay())
            file.write_bytes(value)
        self.ledger.unlink()
        self.assertIsNone(self.replay())

    def test_different_selected_name_is_rejected(self):
        import polars as pl

        self.selected = self.selected.with_columns(pl.lit("different").alias("display"))
        with self.assertRaises(Problem):
            self.replay()

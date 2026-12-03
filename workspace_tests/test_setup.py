"""Native trust must be granted even for an apparently valid tree."""

from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest

from pharmaradar.setup import attach, discover, inspect, runtime_root
from pharmaradar.packages import Problem


class Setup(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.assets = self.root / "PharmaRadar"
        self.base = self.root / "state"
        self.catalog = self.root / "data/molecule_crosswalk/molecule_catalog.sqlite"

        def put(path, body=""):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, "utf8")

        self.put = put
        put(self.catalog)
        put(self.root / "Mira/.venv/bin/python")
        put(self.assets / "radar/catalog/registry_alias_mapper.py")
        put(self.assets / "Mira/release-state/CURRENT_VALIDATED", "gen")
        put(
            self.assets / "Mira/release-state/validated/gen/receipt.json",
            '{"generation":"gen","engine":"mapper"}',
        )
        put(self.assets / "Mira/results/baseline.json", json.dumps({"catalog_sha256": "a" * 64}))
        put(self.assets / "phase_rank/artifacts/historical_mira.json", '{"engine":"mapper"}')
        for name in (
            "Mira/results/unii_chembl",
            "Mira/results/legacy",
            "Mira/data/26.09/drug_molecule/00000000",
            "phase_rank/artifacts/historical_mira",
            "phase_rank/artifacts/mira_spellings",
            "Mira/release-state/validated/gen/clinical_report",
        ):
            put(self.assets / (name + ".parquet"))

    def test_split_trusted_layout(self):
        paths = discover(self.root, self.base)
        self.assertEqual(paths["catalog"], self.catalog)
        self.assertEqual(runtime_root(paths), self.root)
        self.assertFalse(attach(self.base, self.assets, lambda _: False)["connected"])
        self.assertFalse(self.base.exists())
        res = attach(self.base, self.assets, lambda text: str(self.root / "Mira") in text)
        self.assertTrue(res["connected"])
        self.assertTrue(res["missing"])
        self.assertEqual(json.loads((self.base / "inputs.json").read_bytes()), res["paths"])

    def test_mismatched_generation_preserves_settings(self):
        self.put(self.base / "inputs.json", "{}")
        self.put(self.assets / "phase_rank/artifacts/historical_mira.json", '{"engine":"other"}')
        with self.assertRaises(Problem):
            attach(self.base, self.root, lambda _: True)
        self.assertEqual((self.base / "inputs.json").read_text(), "{}")
        self.put(self.assets / "Mira/release-state/CURRENT_VALIDATED", "../outside")
        with self.assertRaises(Problem):
            inspect(discover(self.root, self.base))

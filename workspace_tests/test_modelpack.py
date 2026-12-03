"""Offline contract of the shipped models and the archive-free update path."""

import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pharmaradar import analysis, catalog, engine, modelpack
from pharmaradar.api import Operation
from pharmaradar.jobs import Job
from pharmaradar.packages import Problem, Store, digest
from pharmaradar.training import TITLES


class Bundle(unittest.TestCase):
    def test_bindings_and_no_unlisted_files(self):
        spec = modelpack.manifest(verify=True)
        items = {p.relative_to(modelpack.ROOT).as_posix() for p in modelpack.ROOT.rglob("*") if p.is_file()}
        self.assertEqual(items, modelpack.members() | {"manifest.json"})
        self.assertEqual(len([k for k in items if k.endswith(".cbm")]), 11)
        self.assertEqual(len(spec["features"]), 101)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "manifest.json").write_bytes(b"{}")
            with self.assertRaises(Problem):
                modelpack.manifest(folder)
            with self.assertRaises(Problem):
                engine.run(Store(tmp), Operation(kind="update", source="ctgov-direct"), Job())

    @unittest.skipUnless(analysis.shap_available(), "requires numeric dependencies")
    def test_native_releases_and_unknown_alias(self):
        from catboost import CatBoostClassifier
        from pharmaradar import scoring, pipeline, portable

        spec = modelpack.manifest()
        self.assertEqual(spec["pipeline"], pipeline.pipeline_id())
        for key in TITLES:
            meta, cbm = scoring.passport(modelpack.ROOT / key, key, spec["cohort"])
            self.assertEqual(digest(cbm), meta["model_sha256"])
            native = CatBoostClassifier().load_model(str(cbm))
            self.assertEqual(native.feature_names_, spec["features"])
        with gzip.open(modelpack.ROOT / "encoder.json.gz") as f:
            blob = json.load(f)
        self.assertEqual(
            portable.unquoted_terms(blob, ['"Raylis"', '"Unknown-XYZ"', '"X / Y"']), {'"Raylis"': "Raylis"}
        )
        resolver = portable.Resolver(blob, ["Retatrutide", "Example_unseen_0001"])
        self.assertTrue(resolver.resolve_in_study("Retatrutide", ())[0])
        self.assertEqual(
            resolver.resolve_in_study("Retatrutide", ("Example_unseen_0001",))[2], "awaiting_mira"
        )
        resolver.resolve.cache_clear()
        resolver.resolve_in_study.cache_clear()

    @unittest.skipUnless(analysis.shap_available(), "requires numeric dependencies")
    def test_direct_then_incremental_changes_native_score(self):
        from pharmaradar import pipeline, live_registry
        from workspace_tests.test_ct_delta import record

        # Artificial records. Only the model weights and identity rules are real.
        first = record(1)
        second = record(2, "2026-12-04")
        second["protocolSection"]["statusModule"]["studyFirstPostDateStruct"]["date"] = "2026-12-04"
        for r in [first, second]:
            p = r["protocolSection"]
            p["designModule"]["designInfo"] = {"primaryPurpose": "TREATMENT"}
            p["designModule"]["phases"] = ["PHASE2"]
            p["armsInterventionsModule"]["interventions"][0].update(name="Retatrutide", otherNames=[])
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(tmp)
            base = store.home / "engine"

            def run(i, previous, day, replies):
                stage = store.home / str(i)
                stage.mkdir()
                with (
                    patch.object(live_registry.ct, "version", return_value=day),
                    patch.object(live_registry.Pages, "get", side_effect=replies),
                ):
                    info = pipeline.execute(
                        store,
                        base,
                        previous,
                        stage,
                        "update",
                        ["new_trial_12m"],
                        True,
                        lambda _: None,
                        "ctgov-direct",
                    )
                folder = stage / "workspace"
                files = {p.name: dict(bytes=p.stat().st_size, sha256=digest(p)) for p in folder.iterdir()}
                info.update(version=str(i), files=files, normalizer_version=2)
                (folder / "installed.json").write_text(catalog.dump(info), encoding="utf8")
                with catalog.read(folder) as db:
                    result = tuple(db.execute("SELECT model,molecule,score FROM score").fetchone())
                return folder, result, info

            def page(*items):
                return dict(studies=items, totalCount=len(items))

            old, a, _ = run(1, None, "2026-12-03", [page(first)])
            _, b, meta = run(2, old, "2026-12-04", [page(second), page(first, second), page(second)])
            self.assertEqual(a[:2], b[:2])
            self.assertNotEqual(a[2], b[2])
            self.assertEqual(meta["overlay"]["requested"], 1)
            self.assertEqual(meta["ancestors"], ["1"])
            self.assertFalse(base.exists())
            self.assertFalse((store.home / "aact").exists())

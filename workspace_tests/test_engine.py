import tempfile
import unittest
from datetime import date
from pathlib import Path
from pharmaradar import analysis, catalog, engine
from pharmaradar.packages import Store, digest, Problem
from pharmaradar.jobs import Job


class History(unittest.TestCase):
    def test_incomplete_v2_transfer_is_rejected(self):
        from pharmaradar.transfer import safe

        with self.assertRaises(Problem):
            safe(
                dict(
                    schema=catalog.SCHEMA,
                    version="v2-20260901-ab123456",
                    normalizer_version=2,
                    models=[],
                    files={"catalog.sqlite": {"bytes": 1}},
                    installed_bytes=1,
                )
            )

    def test_never_uses_future_date_or_different_weights(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            for day, series in [("01", "one"), ("02", "two"), ("03", "one"), ("04", "one")]:
                folder = store.home / "stage"
                folder.mkdir()
                db = catalog.create(folder / "catalog.sqlite")
                m = dict(model_id="model", series=series, score_date="2026-09-" + day)
                db.execute("INSERT INTO model VALUES(?,?)", ("model", catalog.dump(m)))
                db.execute("INSERT INTO score VALUES(?,?,?,?,?)", ("model", int(day), "abc", "Test", 0))
                db.commit()
                db.close()
                file = folder / "catalog.sqlite"
                store.finish(
                    folder,
                    dict(
                        version="test-" + day,
                        schema=catalog.SCHEMA,
                        dependencies=[],
                        files={"catalog.sqlite": dict(bytes=file.stat().st_size, sha256=digest(file))},
                        models=["model"],
                        score_date=m["score_date"],
                        created=day,
                    ),
                    Job(),
                )
            store.activate("test-03", Job())
            rows = engine.history(store, "abc", "model")
            self.assertEqual([r["rank"] for r in rows], [1, 3])
            self.assertEqual(rows[0]["score"], 0.0)


@unittest.skipUnless(analysis.shap_available(), "optional model dependencies")
class Inference(unittest.TestCase):
    def test_partial_fit_preserves_receipt_and_rejects_new_population(self):
        from pharmaradar.pipeline import bind_cohort

        with tempfile.TemporaryDirectory() as d:
            current, old = Path(d) / "current", Path(d) / "original"
            old.write_bytes(b'{"methods":{"a":1,"b":2},"panel_sha256":"same"}\r\n')
            current.write_bytes(b'{"panel_sha256":"same","methods":{"b":2,"a":1}}')
            bind_cohort(current, old, True)
            self.assertEqual(current.read_bytes(), old.read_bytes())
            current.write_bytes(b'{"panel_sha256":"changed","methods":{"b":2,"a":1}}')
            with self.assertRaises(Problem):
                bind_cohort(current, old, True)

    def test_inference_responds_to_data_and_binds_schema(self):
        from catboost import CatBoostClassifier
        import polars as pl
        from pharmaradar.scoring import predict

        day = date(2026, 9, 1)
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / "model.cbm"
            model = CatBoostClassifier(
                iterations=6, depth=2, verbose=False, thread_count=1, allow_writing_files=False
            )
            model.fit([[0], [0], [3], [3]], [0, 0, 1, 1])
            model.set_feature_names(["trials"])
            model.save_model(str(file))
            meta = dict(
                normalizer_version=2, training_date=str(day), features=["trials"], model_sha256=digest(file)
            )
            data = pl.DataFrame(
                dict(as_of=[day, day], display=["A", "B"], molecule_id=["a", "b"], trials=[0, 3])
            )
            self.assertEqual(predict(meta, file, data, day)["molecule_id"][0], "b")
            self.assertEqual(
                predict(meta, file, data.with_columns(pl.col("trials").reverse()), day)["molecule_id"][0], "a"
            )
            for bad in (
                dict(normalizer_version=1),
                dict(training_date="2026-09-02"),
                dict(features=["n"]),
                dict(model_sha256="other"),
            ):
                with self.assertRaises(Problem):
                    predict(meta | bad, file, data, day)

import unittest
from pharmaradar.analysis import shap_available
from pharmaradar.inspector import inspect_model
from pharmaradar.packages import Problem


@unittest.skipUnless(shap_available(), "optional CatBoost runtime")
class Inspector(unittest.TestCase):
    def test_scale_bias_nan_and_structure(self):
        from catboost import CatBoostClassifier
        import numpy as np

        for mode in ("Max", "Min"):
            x = np.array([[np.nan, 1], [0, 1], [1, 0], [7, 2], [np.nan, 2], [4, 2]], dtype=np.float32)
            m = CatBoostClassifier(
                iterations=11,
                depth=3,
                nan_mode=mode,
                thread_count=1,
                verbose=False,
                allow_writing_files=False,
            )
            m.fit(x, [1, 0, 0, 0, 1, 0])
            m.set_feature_names(["a", "b"])
            m.set_scale_and_bias(2.5, -0.18)
            for v in x[:2]:
                expected = m.predict_proba(v)[1]
                summary, trees = inspect_model(m, v, v, expected)
                self.assertLess(summary["max_error"], 1e-8)
                self.assertEqual(len(trees), m.tree_count_)
                self.assertEqual(summary["scale"], 2.5)
                for element, tree in zip(summary["trees"], trees):
                    i = sum(int(s["go_right"]) << s["bit"] for s in tree["splits"])
                    self.assertEqual(element["leaf"], i)
                    self.assertAlmostEqual(element["contribution"], 2.5 * tree["leaves"][i])
                with self.assertRaises(Problem):
                    inspect_model(m, v, v, expected + 0.02)

    def test_complete_feature_dictionary(self):
        from pharmaradar.lineage import definitions

        self.assertEqual(len(definitions()), 101)
        self.assertTrue(all(v["fields"] for v in definitions().values()))

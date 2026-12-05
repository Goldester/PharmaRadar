"""Regression guard for the explicit data-free export allowlist."""
import ast
from pathlib import Path
import unittest


class CardDistributionTests(unittest.TestCase):
    def test_b_modules_are_exported(self):
        root=Path(__file__).resolve().parents[1]
        tree=ast.parse((root/"tools/export_workspace.py").read_text(encoding="utf8"))
        value=next(node.value for node in tree.body if isinstance(node,ast.Assign)
                   and any(isinstance(t,ast.Name) and t.id=="MODULES" for t in node.targets))
        modules=ast.literal_eval(value)
        names=set(modules["pharmaradar"].split())
        for name in ("card_projection","commercial_batch","review_approval"):
            self.assertIn(name,names)
            self.assertTrue((root/"pharmaradar"/(name+".py")).is_file())


if __name__=="__main__":
    unittest.main()

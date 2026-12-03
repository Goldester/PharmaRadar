"""A full overlay must reconcile removals and preserve untouched records and titles."""

import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pharmaradar import ct_delta as ct
from pharmaradar.packages import Problem, digest

ML = all(importlib.util.find_spec(m) for m in ("polars", "pyarrow"))


def record(n, updated="2025-01-01", status="RECRUITING"):
    return {
        "protocolSection": {
            "identificationModule": {"nctId": f"NCT{n:08}", "briefTitle": f"Study {n}"},
            "statusModule": {
                "studyFirstPostDateStruct": {"date": "2020-01-01"},
                "startDateStruct": {"date": "2024-02", "type": "ACTUAL"},
                "lastUpdatePostDateStruct": {"date": updated},
                "overallStatus": status,
            },
            "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE1", "PHASE2"]},
            "armsInterventionsModule": {
                "armGroups": [{"label": "A", "type": "EXPERIMENTAL"}],
                "interventions": [
                    {"type": "DRUG", "name": "Example", "armGroupLabels": ["A"], "otherNames": ["Synonym"]}
                ],
            },
            "sponsorCollaboratorsModule": {"leadSponsor": {"name": "ORG", "class": "OTHER"}},
        }
    }


class Delta(unittest.TestCase):
    def test_pagination_and_stale_metadata(self):
        pages = ct.Pages(Path.cwd(), "example", lambda s: None)
        replies = [
            {"studies": [record(1)], "totalCount": 2, "nextPageToken": "next"},
            {"studies": [record(2)], "nextPageToken": "past_end"},
        ]
        with patch.object(pages, "get", side_effect=replies):
            self.assertEqual(len(list(pages.listing("", "", ""))), 2)
        replies[-1] = {"studies": [record(1)]}
        with patch.object(pages, "get", side_effect=replies), self.assertRaises(Problem):
            list(pages.listing("", "", ""))

    def test_scope_exit_and_silent_status_change(self):
        base = {ct.nct(record(i)): ct.signature(record(i)) for i in (1, 2, 3)}
        scope = [record(1), record(2, status="UNKNOWN"), record(4, "2025-01-02")]
        pages = SimpleNamespace(
            listing=lambda q, fields, msg: scope if q == ct.SCOPE else [record(4), record(3)]
        )
        take, remove, meta = ct.changes(pages, base, "2025-01-01", "2025-01-02")
        self.assertEqual(remove, {"NCT00000003"})
        self.assertEqual(set(take), {"NCT00000002", "NCT00000004"})
        self.assertEqual(meta["silent_changes"], 1)

    @unittest.skipUnless(ML, "Requires optional explain environment")
    def test_month_end_and_sae(self):
        item = record(1)
        item["resultsSection"] = {
            "adverseEventsModule": {
                "eventGroups": [{"seriousNumAffected": 1}],
                "seriousEvents": [{"stats": [{"numAffected": 1}]}, {"stats": [{"numAffected": 1}]}],
            }
        }
        s, rows, aliases, title = ct.adapt(item, "2025-01-02")
        self.assertEqual(s["start_date"], "2024-02-29")
        self.assertEqual(s["number_of_sae_subjects"], "2")
        self.assertEqual(s["phase"], "PHASE1/PHASE2")
        self.assertEqual(rows[0]["group_type"], "EXPERIMENTAL")
        self.assertEqual(aliases[0]["intervention_id"], rows[0]["intervention_id"])
        with self.assertRaises(Problem):
            ct.adapt(item, "2024-12-31")

    @unittest.skipUnless(ML, "Requires optional explain environment")
    def test_update_is_isolated_and_verified(self):
        import polars as pl

        day = "2025-01-01"
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            root = home / "baseline"
            root.mkdir()
            store = SimpleNamespace(home=home, space=lambda size: None)
            inputs = {i: ct.adapt(record(i), day) for i in (1, 2)}
            pl.DataFrame([v[0] for v in inputs.values()]).write_parquet(root / "studies.parquet")
            for j, name in [(1, "arms"), (2, "aliases")]:
                pl.DataFrame([row for v in inputs.values() for row in v[j]]).write_parquet(
                    root / (name + ".parquet")
                )
            baseline = dict(
                date=day, sha256="archive", outputs={p.name: digest(p) for p in root.glob("*.parquet")}
            )
            (root / "receipt.json").write_text(json.dumps(baseline))

            def reply(self, **p):
                if "filter.ids" in p:
                    return {"studies": [record(3)], "nextPageToken": "past_end"}
                items = [record(1), record(3)] if p["filter.advanced"] == ct.SCOPE else [record(3)]
                return {"studies": items, "totalCount": len(items)}

            def update():
                return ct.update(store, root, root / "aliases.parquet", day, lambda _: None)

            with (
                patch.object(ct.Pages, "get", reply),
                patch.object(ct, "version", side_effect=["2025-01-02", "2025-01-03"]),
            ):
                with self.assertRaises(Problem):
                    update()
            self.assertFalse(list((home / "ct-delta").iterdir()))
            with patch.object(ct.Pages, "get", reply), patch.object(ct, "version", return_value="2025-01-02"):
                dest, alias, meta = update()
                self.assertTrue(meta["experimental"])
                self.assertEqual(meta["removed"], 1)
                self.assertEqual(pl.read_parquet(alias)["nct_id"].to_list(), ["NCT00000001", "NCT00000003"])
                self.assertEqual(
                    pl.read_parquet(dest / "titles.parquet")["brief_title"].to_list(), ["Study 3"]
                )
                self.assertEqual(update()[2]["sha256"], meta["sha256"])
                (dest / "arms.parquet").write_bytes(b"invalid")
                with self.assertRaises(Problem):
                    update()
            self.assertEqual(digest(root / "studies.parquet"), baseline["outputs"]["studies.parquet"])

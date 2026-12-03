"""Exercise durable cache and incremental projection without a live connection."""

import io
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from pharmaradar import catalog
from pharmaradar.jobs import Job
from pharmaradar.packages import Store, Problem
from pharmaradar.refresh import refresh, name_references
from radar.commercial.sources import SourceError


def trial(n, name, phase):
    return dict(
        protocolSection=dict(
            identificationModule={"nctId": f"NCT{n:08}", "briefTitle": "Example"},
            statusModule={},
            designModule={"phases": [phase]},
            armsInterventionsModule={"interventions": [dict(type="DRUG", name=name)]},
        )
    )


class Refresh(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(temp.name)
        self.date = "2025-01-01"
        self.requests = []
        self.replies = []
        self.mock = patch("radar.commercial.sources.urlopen", self.network)
        self.mock.start()
        self.addCleanup(self.mock.stop)

    def network(self, req, timeout):
        url = req.full_url
        if url.endswith("/version"):
            payload = {"dataTimestamp": self.date + "T12:00:00"}
        else:
            self.requests.append(parse_qs(urlsplit(url).query))
            payload = self.replies.pop(0)
            if payload is None:
                raise OSError("Interrupted")
        f = io.BytesIO(json.dumps(payload).encode())
        f.geturl = lambda: url
        return f

    def test_resume_incremental(self):
        self.replies = [
            {"studies": [trial(1, "Old", "PHASE2")], "nextPageToken": "two"},
            None,
            {"studies": [trial(2, "Kept", "PHASE1")]},
            {"studies": [trial(1, "Kept", "PHASE3"), trial(3, "New", "PHASE2")]},
        ]
        with self.assertRaises(SourceError):
            refresh(self.store, "Example", Job())
        self.assertIsNone(self.store.active())
        old = refresh(self.store, "Example", Job())
        self.assertEqual(len(self.requests), 3)  # First page came from the cache.
        self.assertEqual(self.requests[1], self.requests[2])
        self.date = "2025-01-02"
        new = refresh(self.store, "", Job(), incremental=True)
        self.assertEqual(new["query"], "Example")
        self.assertEqual(new["previous_version"], old["version"])
        self.assertIn("2025-01-01", self.requests[-1]["filter.advanced"][0])
        self.assertEqual(new["records"], 3)
        with catalog.read(self.store.active()) as db:
            rows = db.execute("SELECT display,phase,trials FROM molecule ORDER BY display")
            self.assertEqual(list(map(tuple, rows)), [("Kept", 3, 2), ("New", 2, 1)])
        with self.assertRaises(Problem):
            refresh(self.store, "Another", Job(), incremental=True)

    def test_changed_version_does_not_activate(self):
        self.replies = [{"studies": [trial(1, "A", "PHASE2")]}]
        with patch("pharmaradar.refresh.timestamp", side_effect=["2025-01-01", "2025-01-02"]):
            with self.assertRaises(Problem):
                refresh(self.store, "", Job())
        self.assertIsNone(self.store.active())

    def test_v2_reference_needs_exact_unambiguous_alias_and_evidence(self):
        from contextlib import closing

        v2 = self.store.path("v2-example")
        v2.mkdir()
        meta = {"normalizer_version": 2, "score_date": "2024-01-01"}
        (v2 / "installed.json").write_text(json.dumps(meta))
        with closing(catalog.create(v2 / "catalog.sqlite")) as db:
            for mid, name, terms in [("A", "Alpha", ["First", "Collision"]), ("B", "COLLISION", [])]:
                aliases = {term: [None, "AACT NCT00000001"] for term in terms}
                catalog.insert_molecule(db, mid, name, 3, 42, [], [], {"aliases": aliases})
            db.commit()
        self.store.pointer.write_text(v2.name)
        terms = {"First", "first", "Alpha", "Collision", "Unknown"}
        self.assertFalse(name_references(self.store, terms, "2023-01-01", Job()))
        self.assertEqual(set(name_references(self.store, terms, self.date, Job())), {"First"})
        self.replies = [{"studies": [trial(1, "First", "PHASE1")]}]
        refresh(self.store, "", Job())
        with catalog.read(self.store.active()) as db:
            mid, phase, raw = db.execute("SELECT id,phase,identity_data FROM molecule").fetchone()
            self.assertTrue(mid.startswith("ct-"))
            self.assertEqual(phase, 1)
            self.assertEqual(json.loads(raw)["name_reference"]["molecule_id"], "A")
            self.assertEqual(catalog.models(db), [])

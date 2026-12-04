"""Small isolated contracts. Live acceptance uses the installed client and real provider data."""

from contextlib import closing
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from pharmaradar import analysis, catalog, commerce, connections, ingest, market, network, therapy
from pharmaradar.api import Operation
from pharmaradar.jobs import Job, Cancelled
from pharmaradar.packages import Store, Problem
from radar.commercial.sources import SourceError


class Integration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name))
        self.net = network.Network(self.store, False, Job())
        self.folder = self.store.home / "data"
        self.folder.mkdir()
        self.mid = "M-" + "5" * 32
        with closing(catalog.create(self.folder / "catalog.sqlite")) as db, db:
            for mid, name in [(self.mid, "ZZX-49765"), ("CHEMBL12123", "Comparison")]:
                catalog.insert_molecule(db, mid, name, 1, 0, [], [], {"aliases": {"collision": []}})
        self.store.active = lambda: self.folder

    def test_no_internal_id_or_shared_alias_outbound(self):
        get = connections.grls_adapter(self.store)
        c = network.Client(self.store, self.net)
        self.assertEqual(
            commerce.identity(self.store, c, self.mid, get)["clinical_search_terms"], ["ZZX-49765"]
        )
        self.assertFalse(commerce.identity(self.store, c, "M-" + "a" * 32, get)["clinical_search_terms"])
        self.assertEqual(commerce.identity(self.store, c, "collision", get)["status"], "ambiguous")
        with self.assertRaises(SourceError):
            c.literature(self.mid)
        self.assertFalse(self.net.log)

    def test_russian_access_query_remains_literal_without_grls_identity(self):
        query = "Синтетическое вещество"
        with patch.object(commerce.ru_sources, "collect", wraps=commerce.ru_sources.collect) as collect:
            result = commerce.run(self.store, Operation(kind="commercial", query=query), Job())
        self.assertEqual(collect.call_args.args[0], query)
        bundle = result["ru_source_bundle"]
        self.assertEqual(bundle["query"]["identity_basis"], "literal_russian_query")
        self.assertFalse(bundle["query"]["molecule_link_verified"])
        self.assertEqual(bundle["access_programs"][0]["reason"], "workspace_access_not_imported")

    def test_four_country_transcriptions_and_index_invalidation(self):
        for country, key in (("RU", "ru_guidelines"), ("CN", "cma"), ("US", "us_guidelines"), ("JP", "minds")):
            path = self.store.home / "test.csv"
            path.write_text(
                "id,icd10,title,edition,section,inn,statement,url\n"
                "a,L20,TEST,1,3,ZZX-49765,User note,https://example.org/evidence\n",
                encoding="utf8",
            )
            ingest.upload(self.store, key, path, Job())
            r = therapy.build(self.store, Operation(kind="therapy", query="L20"), Job())
            row = next(p for p in r["countries"] if p["country"] == country)["recommendations"][0]
            self.assertEqual(row["catalog_links"][0]["molecule_id"], self.mid)
            self.assertEqual(row["review_status"], "needs_manual_review")
        cache = therapy.build(self.store, Operation(kind="therapy", query="L20"), Job())
        self.assertEqual(cache["mode"], "personal_cache")
        self.assertEqual([len(c["recommendations"]) for c in cache["countries"]], [1] * 4)
        self.assertEqual(connections.related(self.store, self.mid, lambda _: None)["count"], 4)

    def test_prices_distinguish_no_results_and_changed_layout(self):
        raw = (
            '<html>Реестр предельных отпускных цен<input name="q[mnn_or_inn_ru_name_cont]" value="препарат">'
            '<table class="table-mz"></table></html>'
        ).encode()
        self.assertTrue(market.parse(raw, "препарат", {})["empty_search"])
        for b in (b"<html>Forbidden</html>", raw.replace(b"table-mz", b"changed")):
            with self.assertRaises(SourceError):
                market.parse(b, "препарат", {})
        with self.assertRaises(SourceError):
            market.parse(raw, "другое", {})
        parsed = market.pack(
            "раствор для подкожного введения, 0,25/0,5 мг/доза, 3 мл — шприц-ручки (1) — пачки картонные"
        )
        self.assertEqual(parsed["strengths"], ["0.25", "0.5"])
        self.assertIsNone(parsed["doses_per_pack"])

    def test_cache_retry_and_blocked_source(self):
        url = "https://example.org/item"
        hits = []

        def load():
            hits.append(1)
            if len(hits) == 1:
                raise TimeoutError()
            return b'{"ok":1}', url

        net = network.Network(self.store, True, Job())
        with patch("time.sleep"):
            ref = net.json(url, load=load)
        self.assertEqual(len(hits), 2)
        self.assertEqual(self.net.json(url).sha256, ref.sha256)

        def forbidden():
            hits.append(1)
            raise HTTPError(url, 403, "Forbidden", {}, None)

        self.assertEqual(net.json(url, load=forbidden, ttl=0).sha256, ref.sha256)
        self.assertEqual(len(hits), 3)
        self.assertEqual(next(iter(net.log.values()))["status"], "stale")
        net.job.cancel()
        with self.assertRaises(Cancelled):
            net.json(url)

    def test_install_requires_consent(self):
        with self.assertRaises(Problem):
            analysis.task(self.store, Operation(kind="normalizer-install"), Job())

    @unittest.skipUnless(analysis.shap_available(), "requires numerical dependencies")
    def test_formulation_extraction_requires_same_trial_and_complete_code(self):
        import polars as pl
        from pharmaradar.full_identity import title_codes

        frame = pl.DataFrame(
            dict(
                nct_id=["X", "X", "Y", "X", "Z"],
                intervention_id=list("ABCDE"),
                name=[
                    "ZZX-49765 Tablet Fed",
                    "ZZX-49765 Placebo",
                    "ZZX-49765 Tablets",
                    "ZZX-49765 + Another",
                    "ZZX-49765 Injection",
                ],
            )
        )
        rows = list(title_codes(frame, dict(X="Study of ZZX-49765", Y="Study of ZZX-497650", Z="Other code")))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1], "A")

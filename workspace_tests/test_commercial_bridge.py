"""Offline synthetic tests; no external datasets, source calls, or approvals created."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from radar.commercial import identity_resolution as ids, dossier, molecule_dossier, catboost
from radar.commercial.sources import Snapshot, SourceError
from radar.commercial.patient_forecast import calculate_forecast
from radar.commercial.patient_cashflow_adapter import attach_patient_forecast_sales
from radar.commercial import cohort_evidence, cohort_estimate, indication_funnel
from datetime import date
from pharmaradar.commerce import interface_contract, augment_alternatives, registry
from pharmaradar import labels


class FakeChEMBL:
    def __init__(self, name, ident="CHEMBL99999999", *, fail=False, conflict=False):
        self.name, self.ident, self.fail, self.conflict = name, ident, fail, conflict
        self.queries = []

    def get(self, url):
        if self.fail:
            raise SourceError("Synthetic offline source")
        parsed = urlsplit(url)
        query = parse_qs(parsed.query).get("q", [""])[0]
        self.queries.append(query)
        row = dict(molecule_chembl_id=self.ident, pref_name=self.name,
                   molecule_synonyms=[])
        rows = [row] if query == self.name else []
        if self.conflict and rows:
            rows += [dict(row, molecule_chembl_id="CHEMBL99999998")]
        data = dict(molecules=rows, page_meta=dict(total_count=len(rows), next=None))
        if not query:
            data = row
        return Snapshot(url, "2026-01-01T00:00:00Z", "a"*64, data)


def no_grls(*args, **kwargs):
    return dict(status="not_installed", products=[])


class IdentityTest(unittest.TestCase):
    def test_three_russian_spellings(self):
        for russian, latin in (("мацитентан", "macitentan"),
                              ("канакинумаб", "canakinumab"),
                              ("рисдиплам", "risdiplam")):
            with self.subTest(russian=russian):
                client = FakeChEMBL(latin)
                out = ids.resolve_molecule(client, russian, grls_loader=no_grls, crosswalk_path=None)
                self.assertEqual(out["status"], "unique_source_candidate")
                self.assertEqual(out["clinical_search_terms"][0], latin)
                self.assertEqual(out["russian_inn_candidate"], russian)
                self.assertEqual(out["review_status"], "pending")

    def test_generic_spelling_without_a_drug_list(self):
        for russian, latin in (("омепразол", "omeprazole"),
                              ("амоксициллин", "amoxicillin"),
                              ("пембролизумаб", "pembrolizumab"),
                              ("метотрексат", "methotrexate"),
                              ("флуконазол", "fluconazole"),
                              ("эритромицин", "erythromycin"),
                              ("гидрохлоротиазид", "hydrochlorothiazide")):
            with self.subTest(russian=russian):
                self.assertIn(latin, ids.transliteration_variants(russian))
                out = ids.resolve_molecule(FakeChEMBL(latin), russian,
                                           grls_loader=no_grls, crosswalk_path=None)
                self.assertEqual(out["status"], "unique_source_candidate")
                self.assertEqual(out["clinical_search_terms"][0], latin)

    def test_unknown_russian_and_new_latin_code_are_not_auto_approved(self):
        result = ids.resolve_molecule(FakeChEMBL("unrelated"), "неизвестное",
                                      grls_loader=no_grls, crosswalk_path=None)
        self.assertEqual(result["status"], "unresolved")
        self.assertTrue(result["clinical_search_terms"])
        self.assertEqual(result["clinical_search_terms_basis"], "unverified_transliteration_search_hints")
        self.assertFalse(result["clinical_search_terms_verified"])
        result = ids.resolve_molecule(FakeChEMBL("unrelated"), "NEW-CODE-123",
                                      grls_loader=no_grls, crosswalk_path=None)
        self.assertEqual(result["status"], "literal_registry_search_only")
        self.assertEqual(result["clinical_search_terms"], ["NEW-CODE-123"])
        self.assertEqual(result["review_status"], "pending")

    def test_ambiguity_stops(self):
        out = ids.resolve_molecule(FakeChEMBL("macitentan", conflict=True), "мацитентан",
                                   grls_loader=no_grls, crosswalk_path=None)
        self.assertEqual(out["status"], "ambiguous")
        self.assertEqual(out["clinical_search_terms"], [])

    def test_local_crosswalk_conflict(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "crosswalk.json"
            path.write_text(json.dumps({"schema": ids.CROSSWALK_SCHEMA, "records": [
                {"russian_inn": "пример", "international_inn": "example",
                 "chembl_id": "CHEMBL99999999",
                 "sources": [{"url": "https://example.invalid", "locator": "synthetic"}]}
            ]}), encoding="utf8")
            out = ids.resolve_molecule(FakeChEMBL("different"), "пример",
                                       grls_loader=no_grls, crosswalk_path=path)
            self.assertEqual(out["status"], "crosswalk_conflict")
            self.assertTrue(out["clinical_search_terms"])
            self.assertEqual(out["clinical_search_terms_basis"], "unverified_transliteration_search_hints")
            self.assertFalse(out["clinical_search_terms_verified"])
            path.write_text("{}", encoding="utf8")
            out = ids.resolve_molecule(FakeChEMBL("example"), "пример",
                                       grls_loader=no_grls, crosswalk_path=path)
            self.assertEqual(out["status"], "unresolved")
            self.assertEqual(out["crosswalk_status"], "invalid")
            self.assertTrue(out["clinical_search_terms"])
            self.assertEqual(out["clinical_search_terms_basis"], "unverified_transliteration_search_hints")


def study(nct, name, conditions, phase="PHASE2", kind="DRUG"):
    return {"protocolSection": {
        "identificationModule": {"nctId": nct, "briefTitle": name + " synthetic study"},
        "conditionsModule": {"conditions": conditions},
        "designModule": {"phases": [phase]},
        "statusModule": {"overallStatus": "COMPLETED",
                         "lastUpdatePostDateStruct": {"date": "2026-10-01"}},
        "eligibilityModule": {"eligibilityCriteria": "Synthetic adults"},
        "armsInterventionsModule": {"interventions": [
            {"type": kind, "name": name}, {"type": "DRUG", "name": "Background therapy"}]},
    }}


class FakeRegistry:
    def __init__(self, studies, fail=False):
        self.studies = studies
        self.fail = fail
        self.queries = []

    def intervention_search(self, term, page_size):
        if self.fail:
            raise SourceError("offline fixture miss")
        return Snapshot("https://clinicaltrials.gov/api/v2/studies?query.intr=test",
            "2026-12-02T00:00:00+00:00", "a"*64, {"studies": self.studies})

    def trial(self, nct):
        item = next(s for s in self.studies if s["protocolSection"]["identificationModule"]["nctId"] == nct)
        return Snapshot("https://clinicaltrials.gov/api/v2/studies/"+nct,
            "2026-12-02T00:00:00+00:00", "b"*64, item)

    def literature(self, query, page_size):
        self.queries.append(query)
        if self.fail:
            raise SourceError("offline fixture miss")
        return Snapshot("https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=test",
            "2026-12-02T00:00:00+00:00", "c"*64,
            {"hitCount": 1, "resultList": {"result": [{
                "id": "123", "pmid": "123", "source": "MED", "title": "Synthetic paper",
                "abstractText": "Clinical response improved in 50% of patients.",
                "pubYear": "2026"}]}})



class RussianDossierTest(unittest.TestCase):
    def test_one_russian_input_to_three_indication_cards(self):
        for russian, latin, condition in (
                ("мацитентан", "macitentan", "Pulmonary Arterial Hypertension"),
                ("канакинумаб", "canakinumab", "Cryopyrin-Associated Periodic Syndromes"),
                ("рисдиплам", "risdiplam", "Spinal Muscular Atrophy")):
            with self.subTest(russian=russian):
                # All protocol identifiers and responses are synthetic.
                class Client(FakeChEMBL, FakeRegistry):
                    pass
                client = Client(latin)
                client.studies = [study("NCT00000001", latin, [condition]),
                                  study("NCT00000002", latin, ["Healthy Volunteers"], phase="PHASE1")]
                client.fail = False
                out = molecule_dossier.auto_collect_molecule(
                    client, russian,
                    resolver=lambda c, q: ids.resolve_molecule(
                        c, q, grls_loader=no_grls, crosswalk_path=None))
                self.assertEqual(out["identity_resolution"]["clinical_search_terms"][0], latin)
                self.assertEqual([r["indication"] for r in out["indication_dossiers"]], [condition])
                row = out["indication_dossiers"][0]
                self.assertEqual(row["anchor_nct"], "NCT00000001")
                self.assertIsNone(row["error"])
                self.assertEqual(out["research_contexts"][0]["condition"], "Healthy Volunteers")
                self.assertFalse(out["research_contexts"][0]["commercial_eligible"])
                self.assertFalse(row["preliminary_potential"]["usable_in_financial_model"])
                self.assertEqual(out["review_gates"], {"identity": "pending", "commercial": "pending"})


class LabelFallbackTest(unittest.TestCase):
    def test_label_source_outage_is_not_a_negative(self):
        class Net:
            def json(self, *args, **kwargs):
                raise OSError("Synthetic outage")
        with patch.object(labels.connections, "records", return_value=[]):
            out = labels.molecule_label_context(None, ["new arbitrary drug"], Net(), search_remote=True)
        self.assertEqual(out["status"], "source_unavailable")
        self.assertEqual(out["coverage"], "partial")
        self.assertEqual(out["records"], [])

    def test_old_or_unstudied_molecule_uses_label_without_fake_nct(self):
        single = dict(set_id="11111111-1111-1111-1111-111111111111", id="synthetic",
                      effective_time="20260101", version="1",
                      indications_and_usage=["Synthetic indication for arbitrary old medicine"],
                      openfda=dict(substance_name=["Arbitrary old medicine"]))
        combo = dict(single, set_id="22222222-2222-2222-2222-222222222222",
                     openfda=dict(substance_name=["Arbitrary old medicine", "Another medicine"]))
        other = dict(single, set_id="33333333-3333-3333-3333-333333333333",
                     openfda=dict(substance_name=["Different medicine"]))
        def records(store, source, kind):
            if source == "dailymed":
                return [dict(details=r, url="https://example.invalid", receipt="fixture", since="2026-01-01")
                        for r in (single, combo, other)]
            return []
        with patch.object(labels.connections, "records", side_effect=records):
            out = labels.molecule_label_context(None, ["arbitrary old medicine"], None)
        self.assertEqual(len(out["records"]), 2)
        self.assertEqual(out["records"][0]["identity_scope"], "exact_active_ingredient_candidate")
        self.assertEqual(out["records"][1]["identity_scope"], "combination_context_only")
        self.assertTrue(all(r["anchor_nct"] is None for r in out["records"]))
        self.assertFalse(out["usable_in_financial_model"])


class UniversalResearchTest(unittest.TestCase):
    def test_metadata_search_unknown_drug_and_partial_outage(self):
        from radar.commercial.discovery import market_research
        class Client:
            def literature(self, query, page_size):
                if "procurement" in query:
                    raise SourceError("Synthetic outage")
                return Snapshot("https://www.ebi.ac.uk/europepmc/webservices/rest/search",
                    "2026-01-01", "a"*64, {"hitCount": 2, "resultList": {"result": [
                        dict(source="MED", id="123456", title="Synthetic arbitrary drug study",
                             firstPublicationDate="2025-01-01")]}})
        out = market_research(Client(), "Unindexed disease", ["new arbitrary molecule"])
        self.assertEqual(out["status"], "partial")
        self.assertEqual(len(out["searches"]), 4)
        self.assertEqual(len(out["publications"]), 1)
        row = out["publications"][0]
        self.assertEqual(len(row["matches"]), 3)
        self.assertIsNone(row["value"])
        self.assertFalse(row["usable_in_financial_model"])
        self.assertTrue(all("Unindexed disease" in s["query"] for s in out["searches"]))

    def test_generic_archived_price_without_patient_or_net_inference(self):
        from radar.commercial.source_market_evidence import generic_procurement_references
        row = dict(inn="новое вещество", contract_number="synthetic-1", signed_date="2026-01-01",
                   registration="synthetic-RU", dosage_form="synthetic form", strength="10 mg",
                   line_unit_code="796", line_unit_name="piece", line_quantity="10",
                   unit_price_rub_as_reported="12.34", line_sum_rub_as_reported="123.40",
                   allocation_status="single_trade_presentation", match_basis="exact_registration_number",
                   source_url="https://example.invalid/contract", download_date_utc="2026-02-01",
                   upstream_response_sha256="a"*64, local_file_sha256="b"*64)
        items = [dict(query=row["inn"], role="target", result=dict(procurement_observations=[
            row, dict(row), dict(row, allocation_status="shared_line_multiple_presentations"),
            dict(row, line_sum_rub_as_reported="999")]))]
        out = generic_procurement_references(items)
        self.assertEqual(len(out["observations"]), 1)
        self.assertEqual(len(out["audit"]), 2)
        self.assertEqual(out["observations"][0]["price"]["value"], "12.34")
        self.assertIsNone(out["observations"][0]["manufacturer_net_price"])
        self.assertIsNone(out["observations"][0]["treated_patients"])
        self.assertFalse(out["usable_in_financial_model"])


class UniversalAlternativeTest(unittest.TestCase):
    def test_generic_map_positive_only_and_registration_candidates(self):
        result = dict(scope=dict(indication="unindexed disease"), candidates=[
            dict(name="New Latin comparator", role="active_trial_comparator", ru_inn=None)],
            sources=[])
        common = dict(source_url="https://example.invalid/edition", timing=dict(edition="2026"),
                      section="synthetic", polarity="positive", consumer_drug_projection_allowed=True)
        maps = [dict(code="X00", version="fixture", countries=[dict(country="RU", recommendations=[
            dict(common, inns=["новый аналог"]),
            dict(common, inns=["не рекомендован"], polarity="negative"),
            dict(common, inns=["не подтвержден"], consumer_drug_projection_allowed=False),
            dict(common, inns=["комбинация 1", "комбинация 2"]),
        ])])]
        def grls(name, identity_lookup=False):
            return dict(status="snapshot_parsed", as_of="2026-01-01",
                        products=[dict(inn="кандидат" if identity_lookup else name, registration="synthetic")])
        out = augment_alternatives(result, maps, grls, ["target"])
        self.assertEqual(len(out["therapy_map_context"]), 4)
        self.assertEqual(len(out["candidates"]), 2)
        new = out["candidates"][1]
        self.assertEqual(new["ru_inn"], "новый аналог")
        self.assertEqual(new["russian_registration"]["status"], "exact_inn_matches")
        self.assertFalse(new["usable_in_model"])
        latin = out["candidates"][0]
        self.assertIsNone(latin["ru_inn"])
        self.assertEqual(latin["russian_registration_candidates"]["status"], "candidate_matches")


class RegistryPaginationTest(unittest.TestCase):
    def test_explicit_nct_outside_catalog_is_independently_checked(self):
        class Client:
            def intervention_search(self, term, page_size, **kw):
                return Snapshot("https://clinicaltrials.gov/api/v2/studies", "2026-01-01", "a"*64,
                                {"studies": []})
            def trial(self, nct):
                return Snapshot("https://clinicaltrials.gov/api/v2/studies/" + nct, "2026-01-01", "b"*64,
                                study(nct, "unindexed molecule", ["Unindexed disease"]))
        out = registry(Client(), {"label": "unindexed molecule", "search_terms": ["unindexed molecule"]},
                       20, {}, "nct00000042")
        self.assertEqual(out["exact_matches"][0]["nct"], "NCT00000042")
        self.assertEqual(out["direct_nct_checks"][0]["status"], "exact_drug_match")
        mismatch = registry(Client(), {"label": "different", "search_terms": ["different"]},
                            20, {}, "NCT00000042")
        self.assertFalse(mismatch["exact_matches"])
        self.assertEqual(mismatch["direct_nct_checks"][0]["status"], "unconfirmed_intervention")


    def test_second_page_new_indication_and_bounded_coverage(self):
        class Client:
            def intervention_search(self, term, page_size, *, page_token=None):
                nct = "NCT00000001" if page_token is None else "NCT00000002"
                condition = "Synthetic disease A" if page_token is None else "Synthetic disease B"
                return Snapshot("https://clinicaltrials.gov/api/v2/studies",
                                "2026-01-01T00:00:00Z", ("a" if page_token is None else "b")*64,
                                {"studies": [study(nct, term, [condition])],
                                 "nextPageToken": "second" if page_token is None else "third"})
        result = catboost.discover_program(Client(), {"label": "new-code"}, max_pages=2)
        self.assertEqual({r["nct"] for r in result["exact_matches"]},
                         {"NCT00000001", "NCT00000002"})
        receipt = result["searches"][0]
        self.assertEqual(receipt["pages_scanned"], 2)
        self.assertTrue(receipt["page_truncated"])
        self.assertEqual(len(receipt["page_receipts"]), 2)

    def test_failed_page_keeps_successful_results(self):
        class Client:
            def intervention_search(self, term, page_size, *, page_token=None):
                if page_token:
                    raise SourceError("Synthetic page unavailable")
                return Snapshot("https://clinicaltrials.gov/api/v2/studies",
                                "2026-01-01T00:00:00Z", "a"*64,
                                {"studies": [study("NCT00000001", term, ["Synthetic disease"])],
                                 "nextPageToken": "second"})
        out = catboost.discover_program(Client(), {"label": "new-code"})
        self.assertEqual(len(out["exact_matches"]), 1)
        self.assertEqual(out["searches"][0]["status"], "partial")
        self.assertTrue(out["searches"][0]["page_truncated"])


class CohortTest(unittest.TestCase):
    def test_local_import_preserves_scoped_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            common = dict(inn="synthetic", indication="synthetic condition", territory="RU",
                          period="2026", population_id="synthetic-target",
                          metric="eligible_prevalent_patients", unit="patients",
                          observation_date="2026-01-01",
                          criteria={k: "synthetic " + k for k in cohort_evidence.CRITERIA},
                          status="estimate", method="Synthetic fixture only",
                          source=dict(url="https://example.invalid", locator="fixture line 1"))
            records = [dict(common, kind="target_definition",
                            clinical_scope="drug_specific_market_eligibility"),
                       dict(common, kind="direct", value=123)]
            path = Path(folder) / "cohort_evidence.json"
            path.write_text(json.dumps(dict(schema=cohort_evidence.SCHEMA, records=records)), encoding="utf8")
            bundle = cohort_evidence.load_bundle(folder)
            self.assertEqual(bundle["status"], "loaded")
            row = dict(indication="synthetic condition", anchor_nct="NCT00000001")
            scope, _, definition, direct, chains, _ = cohort_evidence.normalize(
                row, ["synthetic"], bundle, as_of=date(2026, 1, 1))
            self.assertIsNotNone(definition)
            estimate, _ = cohort_estimate.select_estimate(scope, direct, chains)
            self.assertEqual(estimate["value"], 123)
            self.assertEqual(estimate["steps"][0]["observation_date"], "2026-01-01")
            self.assertEqual(estimate["steps"][0]["unit"], "patients")
            scope, _, _, direct, chains, _ = cohort_evidence.normalize(
                row, ["synthetic"], bundle, as_of=date(2027, 1, 1))
            self.assertIsNone(cohort_estimate.select_estimate(scope, direct, chains)[0])


class HistoricalCohortTest(unittest.TestCase):
    def test_historical_scope_not_relabelled_and_undated_rejected(self):
        common = dict(inn="new substance", indication="new condition", territory="RU",
            population_id="target", metric="eligible_prevalent_patients", unit="patients",
            period="2024", source_date="2025-02-01", status="estimate", method="Synthetic only",
            criteria={k: "synthetic " + k for k in cohort_evidence.CRITERIA},
            source=dict(url="https://example.invalid", locator="fixture"))
        definition = dict(common, kind="target_definition", clinical_scope="drug_specific_market_eligibility")
        direct = dict(common, kind="direct", value=321)
        bundle = dict(records=[definition, direct])
        row = dict(indication="new condition", anchor_nct="NCT00000001")
        out = cohort_estimate.normalized_history(row, ["new substance"], bundle, as_of=date(2026, 1, 1))
        self.assertEqual(out[0]["estimate"]["value"], 321)
        self.assertEqual(out[0]["scope"]["period"], "2024")
        self.assertIsNone(out[0]["current_year_value"])
        self.assertFalse(out[0]["usable_in_financial_model"])
        direct["source_date"] = "2027-01-01"
        out = cohort_estimate.normalized_history(row, ["new substance"], bundle, as_of=date(2026, 1, 1))
        self.assertIsNone(out[0]["estimate"])
        direct["source_date"] = None
        out = cohort_estimate.normalized_history(row, ["new substance"], bundle, as_of=date(2026, 1, 1))
        self.assertIsNone(out[0]["estimate"])


class UniversalMarketTest(unittest.TestCase):
    def fixture(self, metric="eligible_prevalent_patients", unit="patients",
                basis="52_week_equivalents"):
        criteria = {k: "synthetic " + k for k in cohort_evidence.CRITERIA}
        scope = dict(indication="arbitrary indication", inn_terms=["arbitrary molecule"],
                     territory="RU", period="2026", population_id="target", metric=metric,
                     unit=unit, as_of="2026-12-01", definition_status="source_defined_preliminary")
        cohort = dict(scope=scope, criteria=criteria, eligible_estimate=dict(
            value=100, low=100, high=100, status="estimate", method="synthetic count",
            steps=[dict(source=dict(url="https://example.invalid"), source_date="2026-01-01")]))
        common = dict(kind="commercial_input", inn="arbitrary molecule", indication="arbitrary indication",
                      territory="RU", period="2026", population_id="target", criteria=criteria, basis=basis,
                      status="estimate", source_date="2026-01-01", method="Synthetic only",
                      source=dict(url="https://example.invalid", locator="fixture"))
        def record(field, value, **extra):
            return dict(common, field=field, value=value, unit=indication_funnel.MARKET_FIELDS[field], **extra)
        pack = dict(presentation_id="exact-pack", regimen_id="exact-regimen")
        records = [
            record("access_fraction", .5, denominator_population_id="target",
                   numerator_population_id="accessible"),
            record("share_fraction", .2, denominator_population_id="accessible"),
            record("packs_per_exposure", 4, **pack),
            record("dosage_units_per_exposure", 20, dosage_unit="mg", **pack),
            record("net_rub_per_pack", 1000, price_basis="manufacturer_net", **pack),
        ]
        return cohort, {"records": records}

    def test_unknown_drug_full_scoped_funnel(self):
        cohort, bundle = self.fixture()
        out = indication_funnel.scoped_market_funnel(cohort, bundle)
        stages = {r["id"]: r for r in out["stages"]}
        self.assertEqual(stages["prescriptions"]["value"], 10)
        self.assertEqual(stages["therapy_volume"]["value"], 200)
        self.assertEqual(stages["packs"]["value"], 40)
        self.assertEqual(stages["manufacturer_revenue"]["value"], 40000)
        self.assertEqual(out["status"], "conditional_estimate")
        self.assertFalse(out["usable_in_financial_model"])
        self.assertTrue(all(r["source_date"] for r in out["inputs"].values()))

    def test_course_is_not_patient_year_and_price_is_not_ceiling(self):
        cohort, bundle = self.fixture("eligible_episodes", "episodes_per_year", "single_course")
        out = indication_funnel.scoped_market_funnel(cohort, bundle)
        stages = {r["id"]: r for r in out["stages"]}
        self.assertEqual(stages["prescriptions"]["unit"], "completed_courses_per_year")
        self.assertEqual(stages["manufacturer_revenue"]["unit"], "RUB_per_year")
        bundle["records"][-1]["price_basis"] = "registered_ceiling"
        out = indication_funnel.scoped_market_funnel(cohort, bundle)
        self.assertIsNone(out["stages"][-1]["value"])
        self.assertEqual(out["first_blocked_stage"], "manufacturer_revenue")

    def test_foreign_reference_for_arbitrary_drug_never_fills_net_price(self):
        cohort, bundle = self.fixture()
        reference = dict(bundle["records"][-1], kind="foreign_price_reference",
                         field="foreign_pack_price", value=50, unit="currency_per_pack",
                         comparator_inn="arbitrary comparator", country="DE", currency="EUR",
                         price_tier="list", vat_basis="ex_vat", packs_per_exposure=4,
                         comparability_method="Synthetic matched regimen",
                         fx=dict(value=100, currency="EUR", unit="RUB_per_currency_unit",
                                 status="estimate", source_date="2026-01-01", method="Synthetic quote",
                                 source=dict(url="https://example.invalid", locator="FX fixture")))
        bundle["records"] = [reference]
        out = indication_funnel.foreign_price_references(cohort, bundle)
        self.assertEqual(out["observations"][0]["rub_per_comparable_exposure"]["value"], 20000)
        self.assertIsNone(out["observations"][0]["manufacturer_net_rub_per_pack"])
        self.assertFalse(out["usable_in_financial_model"])
        self.assertEqual(indication_funnel.scoped_market_funnel(cohort, bundle)["status"],
                         "no_scoped_market_inputs")
        reference["fx"]["currency"] = "USD"
        self.assertFalse(indication_funnel.foreign_price_references(cohort, bundle)["observations"])

    def test_wrong_population_date_regimen_and_conflict_fail_closed(self):
        cohort, bundle = self.fixture()
        bundle["records"][1]["denominator_population_id"] = "different-accessible"
        bundle["records"][3]["source_date"] = "2027-01-01"
        bundle["records"][-1]["presentation_id"] = "different-pack"
        out = indication_funnel.scoped_market_funnel(cohort, bundle)
        self.assertIsNone(out["inputs"]["share_fraction"]["value"])
        self.assertIsNone(out["inputs"]["dosage_units_per_exposure"]["value"])
        self.assertIsNone(out["inputs"]["net_rub_per_pack"]["value"])
        self.assertEqual(out["first_blocked_stage"], "prescriptions")
        cohort, bundle = self.fixture()
        bundle["records"].append(dict(bundle["records"][0], value=.7))
        out = indication_funnel.scoped_market_funnel(cohort, bundle)
        self.assertIsNone(out["inputs"]["access_fraction"]["value"])
        self.assertEqual(out["first_blocked_stage"], "access")


# Reused synthetic-only financial fixture from ATMG-PharmaRadar PR #17.
def scenario(value, assumption="Synthetic integration fixture only."):
    return {"value": value, "status": "scenario", "assumption": assumption}


def missing(reason):
    return {"value": None, "status": "missing", "missing_reason": reason}


def reviewed_source_discovery():
    quote = "The study included 100 patients in the Russian cohort."
    return {
        "cohort": {
            "nct": "NCT00000001",
            "title": "Synthetic chronic indication study",
            "phase": "Phase 2",
            "status": "COMPLETED",
            "conditions": ["Synthetic indication"],
            "eligibility": "Synthetic eligibility text.",
            "source": {
                "url": "https://clinicaltrials.gov/api/v2/studies/NCT00000001",
                "retrieved_at": "2026-12-01T10:00:00+00:00",
                "sha256": "a" * 64,
            },
        },
        "evidence_candidates": [{
            "id": "candidate-1",
            "status": "candidate",
            "usable_in_model": False,
            "parameter": "prevalence",
            "raw_value": "100 patients",
            "quote": quote,
            "url": "https://europepmc.org/article/MED/123456",
            "source": {
                "sha256": "b" * 64,
                "url": "https://www.ebi.ac.uk/europepmc/webservices/rest/MED/123456",
                "retrieved_at": "2026-12-01T10:00:00+00:00",
            },
            "article_title": "Synthetic source record",
            "publication_year": 2025,
        }],
    }


def review_decisions():
    return {
        "kind": "chronic",
        "nct": "NCT00000001",
        "reviews": {
            "existing_eligible": {
                "candidate_id": "candidate-1",
                "reviewed_at": "2026-12-01",
                "reviewer": "Synthetic reviewer",
                "population": "Adults meeting the protocol cohort definition",
                "geography": "RU",
                "period": "2025",
                "denominator": "Eligible patients",
                "unit": "persons",
                "method": "Directly transcribed after source and cohort review.",
                "source_locator": "Results paragraph 2",
                "metric_definition": "Russian eligible prevalent patients",
                "cohort_evidence": "Matches the target protocol population",
                "geography_evidence": "Russian subgroup stated in source",
                "denominator_evidence": "Explicit eligible-patient denominator",
                "period_evidence": "Study reporting period 2025",
                "source_checked": True,
                "cohort_match": True,
                "direct_eligible_count": True,
            }
        },
        "assumptions": {},
    }


def cashflow_model(*, partner=False):
    flows = [{
        "id": "clinical_development",
        "owner": "izvarino",
        "category": "clinical_development",
        "year": 0,
        "direction": "outflow",
        "amount": scenario(1000),
        "currency": "RUB",
        "conditional_on": None,
        "internal_transfer": False,
        "transaction_id": None,
    }]
    routes = {"izvarino": "license_in", "manufacturing_partner": None}
    discount = {
        "izvarino": scenario(.1),
        "manufacturing_partner": missing("No partner discount rate has been supplied."),
    }
    if partner:
        routes["manufacturing_partner"] = "contract_manufacturing"
        flows.append({
            "id": "partner_materials",
            "owner": "manufacturing_partner",
            "category": "materials",
            "year": 7,
            "direction": "outflow",
            "amount": missing("No approved bill of materials or manufacturing quote."),
            "currency": "RUB",
            "conditional_on": {"event_id": "commercial_launch", "outcome": "success"},
            "internal_transfer": False,
            "transaction_id": None,
        })
    return {
        "currency": "RUB",
        "base_year": 2026,
        "horizon_years": 9,
        "money_basis": "nominal",
        "discount_rate_basis": "nominal",
        "tax_treatment": {"izvarino": "pre_tax", "manufacturing_partner": "pre_tax"},
        "discount_rate": discount,
        "routes": routes,
        "events": [{
            "id": "commercial_launch",
            "parent_event_id": None,
            "year": 7,
            "conditional_probability": scenario(.5),
        }],
        "cash_flows": flows,
    }


def _refresh_hashes(data):
    data["candidate"]["identity_review"]["approved_evidence_sha256"] = dossier.identity_approval_digest(data)
    data["candidate"]["review"]["approved_input_sha256"] = dossier.candidate_approval_digest(data)


def payload(*, missing_price=False, partner=False):
    discovery = reviewed_source_discovery()
    coverage = {
        "izvarino": {
            "status": "complete",
            "reviewer": "Synthetic finance reviewer",
            "reviewed_at": "2026-12-02",
            "rationale": "Synthetic fixture includes every cash-flow item in its declared test scope.",
        },
        "manufacturing_partner": {
            "status": "not_modelled",
            "reviewer": "Synthetic finance reviewer",
            "reviewed_at": "2026-12-02",
            "rationale": "No manufacturing-partner economics are included in this fixture.",
        },
    }
    if partner:
        coverage["manufacturing_partner"]["status"] = "incomplete"
        coverage["manufacturing_partner"]["rationale"] = "A materials quote is still missing."
    data = {
        "schema_version": 1,
        "candidate": {
            "nct": "NCT00000001",
            "molecule_id": "M-SYNTHETIC",
            "label": "Synthetic candidate",
            "indication": "Synthetic indication",
            "ranking_provenance": {
                "schema": "pharmaradar.commercial.catboost_manifest.v1",
                "ranking_type": "catboost_phase_transition",
                "ranking_source": "phase_rank/artifacts/latest_ranking.csv",
                "ranking_sha256": "d" * 64,
                "ranking_date": "2026-09-01",
                "rank": 1,
                "molecule_id": "M-SYNTHETIC",
                "label": "Synthetic candidate",
                "catboost_score": 0.5,
                "baseline_phase": 2.0,
                "model_event": "Synthetic phase-transition event for unit tests only.",
            },
            "registry_match": {
                "nct": "NCT00000001",
                "exact_match": True,
                "matched_search_terms": ["Synthetic candidate"],
                "matched_interventions": ["Synthetic candidate"],
                "matched_intervention_types": ["DRUG"],
                "source": {
                    "url": "https://clinicaltrials.gov/api/v2/studies?query.intr=Synthetic",
                    "retrieved_at": "2026-12-01T10:00:00+00:00",
                    "sha256": "c" * 64,
                },
            },
            "identity_review": {
                "status": "approved",
                "reviewer": "Synthetic identity reviewer",
                "reviewed_at": "2026-12-02",
                "rationale": "Synthetic identity attestation for unit tests only.",
                "evidence_locator": "Synthetic registry record and protocol section.",
                "molecule_identity_confirmed": True,
                "intervention_identity_confirmed": True,
                "indication_match_confirmed": True,
                "approved_evidence_sha256": "",
            },
            "review": {
                "status": "approved",
                "reviewer": "Synthetic approver",
                "reviewed_at": "2026-12-02",
                "rationale": "Synthetic fixture approved for integration testing only.",
                "approved_input_sha256": "",
            },
            "discovery": discovery,
            "review_decisions": review_decisions(),
        },
        "patient_forecast": {
            "inputs": {
                "base_year": scenario(2033, "Synthetic first full treatment year."),
                "horizon_years": scenario(2, "Synthetic forecast horizon."),
                "new_eligible_annual": scenario(0, "No new entrants in this synthetic fixture."),
                "access_fraction": scenario(1, "Synthetic full access assumption."),
                "share_fraction": scenario(.5, "Synthetic market share assumption."),
                "units_per_month": scenario(1, "Synthetic one treatment unit per month."),
                "duration_months": scenario(24, "Synthetic treatment duration."),
                "monthly_discontinuation_fraction": scenario(0, "Synthetic no-discontinuation assumption."),
                "net_price_per_unit": missing("No synthetic net price supplied.")
                if missing_price else scenario(100, "Synthetic net price for unit tests only."),
            }
        },
        "integration": {
            "currency": "RUB",
            "treatment_unit": "vial",
            "price_basis": "per_treatment_unit",
            "launch_event_id": "commercial_launch",
        },
        "cashflow_coverage": coverage,
        "cashflow_model": cashflow_model(partner=partner),
    }
    _refresh_hashes(data)
    return data


class FinanceTest(unittest.TestCase):
    def test_real_patient_forecast(self):
        def assumption(value):
            return dict(value=value, status="scenario", assumption="Synthetic arithmetic test only")
        inputs = {k: assumption(v) for k, v in dict(
            base_year=2030, horizon_years=3, existing_eligible=100,
            new_eligible_annual=10, access_fraction=.5, share_fraction=.2,
            units_per_month=1, duration_months=12, net_price_per_unit=1000,
            monthly_discontinuation_fraction=0, variable_cost_per_unit=100,
            royalty_fraction=0, fixed_annual_cost=0).items()}
        out = calculate_forecast("chronic", inputs)
        self.assertEqual(out["status"], "complete")
        self.assertEqual(len(out["annual_schedule"]), 4)
        self.assertGreater(out["annual_schedule"][0]["gross_net_price_revenue"], 0)

    def test_patient_forecast_sales_preserve_weakest_input_provenance_and_confidence(self):
        inputs = {
            "base_year": scenario(2033),
            "horizon_years": scenario(2),
            "existing_eligible": scenario(100),
            "new_eligible_annual": scenario(10),
            "access_fraction": scenario(1),
            "share_fraction": scenario(.5),
            "units_per_month": scenario(1),
            "duration_months": scenario(24),
            "monthly_discontinuation_fraction": scenario(0),
            "net_price_per_unit": scenario(100),
            "variable_cost_per_unit": scenario(0),
            "royalty_fraction": scenario(0),
            "fixed_annual_cost": scenario(0),
        }
        ranks = {
            "existing_eligible": ("direct", "high"),
            "new_eligible_annual": ("analog", "medium"),
            "access_fraction": ("benchmark", "low"),
            "share_fraction": ("benchmark", "low"),
            "units_per_month": ("benchmark", "low"),
            "duration_months": ("benchmark", "low"),
            "net_price_per_unit": ("stress", "very_low"),
            "monthly_discontinuation_fraction": ("benchmark", "low"),
        }
        for field, (provenance_tier, confidence) in ranks.items():
            inputs[field].update(provenance_tier=provenance_tier, confidence=confidence)
        units = {
            "existing_eligible": "patients",
            "new_eligible_annual": "patients_per_year",
            "access_fraction": "fraction",
            "share_fraction": "fraction",
            "units_per_month": "packs_per_active_patient_month",
            "duration_months": "months",
            "net_price_per_unit": "RUB_per_pack",
            "monthly_discontinuation_fraction": "fraction",
        }
        for field, unit in units.items():
            inputs[field]["unit"] = unit
        forecast = calculate_forecast("chronic", inputs)
        model = attach_patient_forecast_sales(
            cashflow_model(), forecast, currency="RUB", treatment_unit="vial",
            price_basis="per_treatment_unit", launch_event_id="commercial_launch",
        )
        sales = [flow for flow in model["cash_flows"] if flow["category"] == "sales_revenue"]
        self.assertEqual(len(sales), 3)
        for flow in sales:
            amount = flow["amount"]
            self.assertEqual(amount["provenance_tier"], "stress")
            self.assertEqual(amount["confidence"], "very_low")
            self.assertTrue(all(
                "provenance_tier" in item and "confidence" in item
                for item in amount["input_trace"]
            ))
            self.assertTrue(all(
                item.get("unit") for item in amount["input_trace"]
            ))

    def test_three_cases_run_real_financial_pipeline(self):
        cases = {}
        for name, price in zip(dossier.SCENARIO_NAMES, (80, 100, 120)):
            case = payload()
            case["patient_forecast"]["inputs"]["net_price_per_unit"] = scenario(price)
            _refresh_hashes(case)
            cases[name] = case
        out = dossier.build_scenarios(dict(schema=dossier.SCENARIO_SCHEMA, cases=cases))
        self.assertEqual(out["status"], "reviewed_scenarios")
        self.assertIsNone(out["weights"])
        npvs = [out["cases"][name]["cashflow"]["perspectives"]["izvarino"]["metrics"]["expected_npv"]
                for name in dossier.SCENARIO_NAMES]
        self.assertTrue(npvs[0] < npvs[1] < npvs[2])
        for case in out["cases"].values():
            self.assertEqual(case["cashflow"]["perspectives"]["manufacturing_partner"]["status"], "not_modelled")
        cases["base"]["patient_forecast"]["inputs"]["net_price_per_unit"]["value"] = 101
        with self.assertRaisesRegex(ValueError, "approvals"):
            dossier.build_scenarios(dict(schema=dossier.SCENARIO_SCHEMA, cases=cases))

    def route_cases(self, route, engine):
        cases = {}
        for name, price in zip(dossier.SCENARIO_NAMES, (80, 100, 120)):
            case = payload()
            case["cashflow_model"]["routes"]["izvarino"] = engine
            case["commercial_scope"] = dict(territory="RU", population_id="synthetic-eligible",
                                             population_definition="Synthetic eligible cohort, no actual patient data")
            case["patient_forecast"]["inputs"]["net_price_per_unit"] = scenario(price)
            case["route_evidence"] = {field: dict(status="confirmed_positive", date="2026-01-01",
                method="Synthetic fixture only", source=dict(reference="synthetic document", locator="line 1"))
                for field in dossier.ROUTE_REQUIREMENTS[route]}
            _refresh_hashes(case)
            cases[name] = case
        return dict(cases=cases)

    def test_route_comparison_uses_real_engine_and_does_not_rank_unknown(self):
        options = dict(development=self.route_cases("development", "own_development"),
                       licensing=self.route_cases("licensing", "license_in"))
        for case in options["licensing"]["cases"].values():
            case["cashflow_model"]["cash_flows"][0]["amount"] = scenario(2000)
            _refresh_hashes(case)
        out = dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA,
                                                  routes=options))
        ranked = out["rankings"]["base"]["izvarino"]
        self.assertEqual([x["route"] for x in ranked["comparable"]], ["development", "licensing"])
        self.assertEqual(ranked["status"], "partial")
        self.assertEqual(out["routes"]["localization"]["status"], "not_modelled")
        self.assertIsNone(out["refusal"]["expected_npv"])
        self.assertFalse(out["decision"]["automatic_selection"])
        self.assertEqual(out["decision"]["first_route_to_study"], "development")
        self.assertEqual(out["decision"]["scenario_priority"]["base"], "development")
        threshold = out["decision"]["break_even"]["development"]
        self.assertEqual(threshold["status"], "lower_bound")
        self.assertIsNotNone(threshold["break_even_net_price_per_unit"])
        self.assertTrue(threshold["break_even_population_inputs"])
        raw_case = options["development"]["cases"]["base"]
        calculated_case = out["calculations"]["development"]["cases"]["base"]
        self.assertEqual(
            calculated_case["candidate"]["identity_review"]["approved_evidence_sha256"],
            dossier.identity_approval_digest(raw_case),
        )
        self.assertEqual(
            calculated_case["candidate"]["review"]["approved_input_sha256"],
            dossier.candidate_approval_digest(raw_case),
        )
        self.assertFalse(out["rankings"]["base"]["manufacturing_partner"]["comparable"])
        case = options["licensing"]["cases"]["base"]
        case["route_evidence"]["territorial_rights"]["status"] = "confirmed_negative"
        _refresh_hashes(case)
        out = dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA,
                                                  routes=options))
        self.assertEqual(out["routes"]["licensing"]["scenarios"]["base"]["feasibility"]["status"], "blocked")
        self.assertEqual(len(out["rankings"]["base"]["izvarino"]["comparable"]), 1)


    def test_route_priority_changes_with_scenario_price_and_reports_driver(self):
        options = dict(development=self.route_cases("development", "own_development"),
                       licensing=self.route_cases("licensing", "license_in"))
        optimistic = options["licensing"]["cases"]["optimistic"]
        optimistic["patient_forecast"]["inputs"]["net_price_per_unit"] = scenario(
            300, "Synthetic optimistic price sensitivity."
        )
        _refresh_hashes(optimistic)
        out = dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))
        self.assertEqual(out["decision"]["scenario_priority"]["base"], "development")
        self.assertEqual(out["decision"]["scenario_priority"]["optimistic"], "licensing")
        self.assertEqual(out["decision"]["priority_status"], "scenario_sensitive")
        self.assertIn(
            "patient_forecast.inputs.net_price_per_unit",
            out["decision"]["sensitivity_drivers"]["licensing"],
        )
        self.assertFalse(out["decision"]["automatic_selection"])

    def test_partial_route_keeps_blockers_and_does_not_invent_threshold(self):
        options = dict(development=self.route_cases("development", "own_development"))
        base = options["development"]["cases"]["base"]
        base["patient_forecast"]["inputs"]["net_price_per_unit"] = missing(
            "No reviewed net price is available."
        )
        _refresh_hashes(base)
        out = dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))
        self.assertIsNone(out["decision"]["first_route_to_study"])
        threshold = out["decision"]["break_even"]["development"]
        self.assertEqual(threshold["status"], "blocked")
        self.assertIsNone(threshold.get("break_even_net_price_per_unit"))
        self.assertTrue(threshold["blockers"])
        self.assertEqual(out["decision"]["route_blockers"]["development"]["status"], "blocked")


    def test_explicit_zero_price_and_no_project_baseline_are_preserved(self):
        options = dict(development=self.route_cases("development", "own_development"))
        for case in options["development"]["cases"].values():
            case["patient_forecast"]["inputs"]["net_price_per_unit"] = scenario(
                0, "Explicit zero net price; do not treat as missing."
            )
            _refresh_hashes(case)
        out = dossier.build_route_comparison(dict(
            schema=dossier.ROUTE_COMPARISON_SCHEMA,
            routes=options,
            refusal=dict(
                basis="incremental_no_project",
                no_incremental_obligations=True,
                rationale="No incremental commitments are confirmed in this synthetic test.",
            ),
        ))
        self.assertEqual(out["decision"]["first_route_to_study"], "no_project")
        self.assertEqual(out["decision"]["scenario_priority"]["base"], "no_project")
        self.assertEqual(out["decision"]["first_route_expected_npv_basis"], "explicit_no_project_baseline")
        threshold = out["decision"]["break_even"]["development"]
        self.assertEqual(threshold["status"], "not_calculated")
        self.assertEqual(threshold["current_net_price_per_unit"], 0)
        self.assertIsNone(threshold.get("break_even_net_price_per_unit"))
        self.assertTrue(any("explicitly zero" in blocker for blocker in threshold["blockers"]))
        self.assertEqual(out["decision"]["break_even"]["no_project"]["status"], "not_applicable")

    def test_route_comparison_rejects_label_and_incomparable_rate(self):
        options = dict(development=self.route_cases("development", "license_in"))
        with self.assertRaisesRegex(ValueError, "Route label"):
            dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))
        options = dict(development=self.route_cases("development", "own_development"),
                       licensing=self.route_cases("licensing", "license_in"))
        case = options["licensing"]["cases"]["base"]
        case["cashflow_model"]["discount_rate"]["izvarino"] = scenario(.2)
        _refresh_hashes(case)
        with self.assertRaisesRegex(ValueError, "discount rates"):
            dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))

    def test_route_comparison_requires_same_population_and_explicit_baseline(self):
        options = dict(development=self.route_cases("development", "own_development"),
                       licensing=self.route_cases("licensing", "license_in"))
        case = options["licensing"]["cases"]["base"]
        case["commercial_scope"]["population_id"] = "different"
        _refresh_hashes(case)
        with self.assertRaisesRegex(ValueError, "population"):
            dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))
        options = dict(development=self.route_cases("development", "own_development"))
        out = dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options,
            refusal=dict(basis="incremental_no_project", no_incremental_obligations=True,
                         rationale="Synthetic no-project baseline only")))
        self.assertEqual(out["refusal"]["status"], "scenario_assumption")
        self.assertEqual(out["refusal"]["expected_npv"], 0)
        rank = out["rankings"]["base"]["izvarino"]["comparable"][0]
        self.assertEqual(rank["delta_to_no_project"], rank["expected_npv"])

    def test_route_evidence_is_covered_by_existing_approval(self):
        options = dict(development=self.route_cases("development", "own_development"))
        options["development"]["cases"]["base"]["route_evidence"]["freedom_to_operate"]["status"] = "confirmed_negative"
        with self.assertRaisesRegex(ValueError, "approvals"):
            dossier.build_route_comparison(dict(schema=dossier.ROUTE_COMPARISON_SCHEMA, routes=options))

    def test_annual_profiles_reach_reviewed_financial_engine(self):
        case = payload()
        case["patient_forecast"]["inputs"]["share_fraction_by_year"] = [
            scenario(.1), scenario(.2), scenario(.3)]
        _refresh_hashes(case)
        out = dossier.build_dossier(case)
        self.assertEqual(len(out["patient_forecast"]["annual_schedule"]), 3)

    def test_envelope_does_not_bypass_gates(self):
        payload = dict(schema=dossier.SCENARIO_SCHEMA,
                       cases={name: {"schema_version": 1, "candidate": {}}
                              for name in dossier.SCENARIO_NAMES})
        with patch.object(dossier, "build_dossier") as engine:
            with self.assertRaises(ValueError):
                dossier.build_scenarios(payload)
            engine.assert_not_called()

    def test_interface_unknown_stays_unknown(self):
        row = dict(indication="synthetic", anchor_nct="NCT00000001",
                   preliminary_potential={"indication_funnel": {
                       "actual": {"first_blocked_stage": "eligible"}}})
        contract = interface_contract(row, {})
        self.assertEqual(contract["first_blocked_stage"], "eligible")
        self.assertEqual(contract["next_action"], "resolve_eligible")
        self.assertFalse(contract["usable_in_financial_model"])
        context = contract["registration_access_context"]
        self.assertEqual(context["schema"], "pharmaradar.ru_source_bundle.v1")
        self.assertIsNone(context["funded_share"])
        self.assertFalse(context["finance_ready"])
        self.assertEqual(contract["review_gates"], {"identity": "pending", "commercial": "pending"})
        self.assertTrue(all(s["cashflow"] is None for s in contract["scenarios"].values()))
        self.assertFalse(contract["route_options"]["automatic_selection"])
        self.assertIsNone(contract["route_options"]["refusal"]["expected_npv"])

    def test_label_only_interface_has_no_fake_nct_and_clear_reconsideration(self):
        row = dict(indication="synthetic label topic", anchor_nct=None,
                   evidence_basis="label_topic_only", first_blocked_stage="indication_and_cohort_review")
        contract = interface_contract(row, {})
        self.assertIsNone(contract["scope"]["anchor_nct"])
        self.assertEqual(contract["first_blocked_stage"], "indication_and_cohort_review")
        self.assertEqual(contract["next_action"], "resolve_indication_and_cohort_review")
        self.assertEqual(len(contract["reconsider_if"]), 2)
        self.assertFalse(contract["usable_in_financial_model"])


if __name__ == "__main__":
    unittest.main()

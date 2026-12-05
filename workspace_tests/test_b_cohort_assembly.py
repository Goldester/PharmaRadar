"""Generic multi-source cohort assembly, real imports and preliminary funnel."""
from copy import deepcopy
from datetime import date
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from openpyxl import load_workbook
from pharmaradar import commerce, ingest
from pharmaradar.jobs import Job
from pharmaradar.packages import Store
from pharmaradar.card_projection import project, workbook, DOSSIER
from radar.commercial.cohort_evidence import (CRITERIA, SCHEMA, normalize, DEFINITION_CHECKS,
                                                DEFINITION_REVIEW_SCHEMA, prepare_definition_import)
from radar.commercial.cohort_estimate import select_estimate
from radar.commercial.numeric_evidence import extract_numbers, prepare_import
from radar.commercial.preliminary_potential import build_potential
from radar.commercial.xlsx_export import render

TODAY=date.today()
YEAR=str(TODAY.year)
CRIT={k:"Synthetic "+k for k in CRITERIA}

def fixture(inn="Synthetic arbitrary INN", condition="Arbitrary beta condition"):
    common=dict(inn=inn,indication=condition,territory="RU",period=YEAR,status="estimate",
                source_date=YEAR,method="Synthetic only",source={"url":"https://example.invalid/synthetic","locator":"Synthetic table"})
    definition=dict(common,kind="target_definition",population_id="eligible",metric="eligible_prevalent_patients",
                    unit="patients",clinical_scope="drug_specific_market_eligibility",criteria=CRIT)
    base=dict(common,kind="population_count",population_id="disease-stock",metric="population_count",
              unit="patients",population_basis="prevalent_patient_stock",value=1000)
    def transition(parent,child,fraction):
        return dict(common,kind="clinical_filter",population_id=child,
                    denominator_population_id=parent,numerator_population_id=child,
                    metric="clinical_eligibility_filter",unit="fraction",low=fraction,high=fraction,
                    filter_basis="conditional_clinical_eligibility",criteria=CRIT)
    filters=[transition("disease-stock","severity-subgroup","0.4"),transition("severity-subgroup","eligible","0.25")]
    row=dict(indication=condition,anchor_nct="NCT00000001",discovery={"cohort":{"nct":"NCT00000001"},"evidence_candidates":[]})
    return row,[definition,base,*filters]

def estimate(row,records):
    scope,_,_,direct,chains,audit=normalize(row,[records[0]["inn"]],{"records":records},as_of=TODAY)
    value,checks=select_estimate(scope,direct,chains)
    return value,audit+checks

class CohortAssemblyTests(unittest.TestCase):
    def test_arbitrary_areas_not_whitelist(self):
        for name,condition in (("синтетический А","Arbitrary oncology condition"),("синтетический Б","Arbitrary metabolic condition"),("Synthetic C","Arbitrary rare condition")):
            with self.subTest(name=name):
                row,records=fixture(name,condition)
                result,audit=estimate(row,records)
                self.assertEqual(result["value"],100)
                self.assertEqual(len(result["steps"]),3)
                self.assertEqual(result["method"],"denominator_times_conditional_fractions")
                self.assertTrue(any(x.get("kind")=="assembled_chain" and x.get("path_count")==1 for x in audit))
    def test_reject_incompatible_scope_or_unreviewed_transition(self):
        for index,change in ((1,{"population_basis":"annual_diagnoses"}),(1,{"territory":"US"}),
              (2,{"period":str(TODAY.year-1)}),(2,{"denominator_population_id":"other"}),
              (2,{"filter_basis":"access_fraction"}),(3,{"criteria":{"age":"different"}}),
              (3,{"status":"candidate"}),(3,{"high":"1.1"}),(3,{"inn":"different"})):
            with self.subTest(change=change):
                row,records=fixture()
                records[index].update(change)
                self.assertIsNone(estimate(row,records)[0])
    def test_no_definition_and_no_midpoint(self):
        row,records=fixture()
        scope,_,definition,direct,chains,_=normalize(row,[records[0]["inn"]],{"records":records[1:]},as_of=TODAY)
        self.assertIsNone(definition);self.assertFalse(chains)
        records[3].update(low="0.2",high="0.3")
        value,_=estimate(row,records)
        self.assertIsNone(value["value"])
        self.assertEqual((value["low"],value["high"]),(80,120))
    def test_conflict_not_average_and_zero_distinct(self):
        row,records=fixture()
        records.append(dict(records[-1],low="0.5",high="0.5"))
        self.assertIsNone(estimate(row,records)[0])
        records.pop()
        records[-1].update(low="0",high="0")
        self.assertEqual(estimate(row,records)[0]["value"],0)
        records.append(dict(records[0],kind="direct",value=17))
        self.assertEqual(estimate(row,records)[0]["value"],17)
    def test_path_bound_no_partial_selection(self):
        row,records=fixture()
        records.extend(dict(records[-1],low=str(i/100),high=str(i/100)) for i in range(33))
        value,audit=estimate(row,records)
        self.assertIsNone(value)
        self.assertTrue(any("Path limit exceeded" in x.get("reason","") for x in audit))
    def test_import_separate_files_real_funnel_and_excel(self):
        row,records=fixture()
        packet = dict(
            schema=DEFINITION_REVIEW_SCHEMA, inn=records[0]["inn"], indication=row["indication"],
            territory="RU", period=YEAR, population_id="eligible",
            metric="eligible_prevalent_patients", unit="patients",
            clinical_scope="drug_specific_market_eligibility", criteria=CRIT,
            source={"url":"https://example.invalid/synthetic","locator":"Section 2, Table 1","sha256":"a"*64},
            source_date=YEAR, method="Synthetic expert transcription",
            reviewer="Synthetic reviewer", reviewed_at=TODAY.isoformat(),
            rationale="Synthetic only; exact criteria checked against the cited source.",
            checks={name:True for name in DEFINITION_CHECKS})
        definition=prepare_definition_import(packet, resolved_names=[records[0]["inn"]],
                                             indication=row["indication"], today=TODAY)["records"][0]
        records=[definition, *records[1:]]
        with TemporaryDirectory() as tmp:
            store=Store(Path(tmp))
            for i,record in enumerate(records):
                path=Path(tmp)/f"fixture-{i}.json"
                path.write_text(json.dumps({"schema":SCHEMA,"records":[record]}),encoding="utf8")
                ingest.upload(store,"europe_pmc",path,Job())
            bundle=commerce.bundle(store,store.home/"cache")
            self.assertEqual(len(bundle["import_receipts"]),4)
            row["preliminary_potential"]=build_potential(row,[],target_names=[records[0]["inn"]],cohort_bundle=bundle)
            f=row["preliminary_potential"]["indication_funnel"]
            cohort=f["cohort_estimate"]
            self.assertIsNone(cohort["eligible_patients"]["value"])
            self.assertEqual(cohort["protocol_unverified_candidate"]["value"],100)
            self.assertEqual([s["value"] for s in f["actual"]["stages"]],[None,None,None,None,None,None])
            self.assertEqual(f["actual"]["first_blocked_stage"],"eligible")
            contract=row["preliminary_potential"]["revenue_contract"]
            self.assertEqual(contract["benchmarks"]["protocol_unverified_cohort"]["value"],100)
            self.assertFalse(contract["usable_in_financial_model"])
            self.assertNotEqual(cohort["protocol_applicability"].get("status"), "verified")
            self.assertIsNone(contract["actual_estimate"]["eligible_patients"]["value"])
            self.assertIsNone(contract["actual_estimate"]["annual_manufacturer_revenue"]["value"])
            self.assertEqual([s["manufacturer_revenue"]["value"] for s in contract["revenue_scenarios"]],
                             [None, None, None])
            dossier={"schema":DOSSIER,"status":"preliminary_not_approved","molecule":records[0]["inn"],
                     "test_fixture":True,"indication_dossiers":[row]}
            p=project(dossier)
            self.assertFalse(p["usable_in_financial_model"])
            source_rows=[r for r in p["cards"][0]["rows"] if r["group"]=="Расчёт когорты · источники"]
            self.assertEqual([r["value"] for r in source_rows],[1000,"0.4","0.25"])
            self.assertTrue(all(r["status"]=="benchmark" for r in source_rows))
            self.assertTrue(all(YEAR in r["dates"] and "example.invalid" in r["links"] for r in source_rows))
            self.assertTrue(all("Synthetic table" in r["context"] for r in source_rows))
            self.assertEqual([r["path"].split("/")[-3:] for r in source_rows],
                             [["protocol_unverified_candidate", "source", str(i)] for i in range(3)])
            benchmark_rows=[r for r in p["cards"][0]["rows"] if r["group"]=="Экспертный разбор когорты"
                            and r["value"]==100 and r["status"]=="benchmark"]
            self.assertEqual(len(benchmark_rows),1)
            self.assertTrue(benchmark_rows[0]["path"].endswith("/protocol_unverified_candidate"))
            self.assertIn("protocol_applicability", benchmark_rows[0]["context"])
            book=load_workbook(BytesIO(workbook(p)))
            self.assertIsNone(book["Карточка"]["E2"].value)
            card_rows=list(book["Карточка"].iter_rows(values_only=True))
            xlsx_source_rows=[r for r in card_rows if r[2]=="Расчёт когорты · источники"]
            self.assertEqual([r[4] for r in xlsx_source_rows], [1000, "0.4", "0.25"])
            self.assertTrue(all(r[6]=="benchmark" for r in xlsx_source_rows))
            self.assertTrue(all(YEAR in str(r[7]) and "example.invalid" in str(r[8])
                                and "Synthetic table" in str(r[11]) for r in xlsx_source_rows))
            xlsx_benchmark_rows=[r for r in card_rows if r[2]=="Экспертный разбор когорты"
                                 and r[4]==100 and r[6]=="benchmark"]
            self.assertEqual(len(xlsx_benchmark_rows), 1)
            self.assertTrue(xlsx_benchmark_rows[0][10].endswith("/protocol_unverified_candidate"))
            self.assertIn("protocol_applicability", xlsx_benchmark_rows[0][11])
            eligible_rows=[r for r in card_rows if r[2]=="Фактическая / предварительная воронка"
                           and r[3]=="Подходящая когорта РФ"]
            self.assertEqual(len(eligible_rows), 1)
            self.assertIsNone(eligible_rows[0][4])
            scenario_revenue_rows=[r for r in card_rows
                                   if str(r[2]).startswith("Сценарий ") and r[3]=="Выручка производителя"]
            self.assertTrue(scenario_revenue_rows)
            self.assertTrue(all(r[4] is None for r in scenario_revenue_rows))
            self.assertNotIn("Воронка", book.sheetnames)
            book.close()
            book=load_workbook(BytesIO(render(dossier)))
            self.assertIn(("Тип выгрузки", "Досье молекулы"), list(load_workbook(BytesIO(render(dossier)), data_only=True)["Итог"].values))
            funnel_rows=list(book["Воронка"].iter_rows(values_only=True))
            self.assertTrue(any("Оценка выручки.Справочные ориентиры.Непроверенный кандидат когорты" in str(r[0])
                                and r[1]==100 and r[3]=="Ориентир · не подтверждённый факт" for r in funnel_rows))
            book.close()
    def test_replayed_numeric_candidates_prepare_only_reviewed_steps(self):
        row,records=fixture()
        common=dict(inn=records[0]["inn"],indication=row["indication"],period=YEAR,
            metric="eligible_prevalent_patients",criteria=CRIT,reviewer="Synthetic",reviewed_at=TODAY.isoformat(),
            method="Synthetic only",source_locator="Abstract",population_evidence="Synthetic stock",
            geography_evidence="Synthetic RU",denominator_evidence="Synthetic denominator",
            period_evidence="Synthetic year",metric_definition="Synthetic",source_checked=True,
            identity_confirmed=True,cohort_match=True,national_ru_scope=True,unit_confirmed=True,
            period_confirmed=True,denominator_confirmed=True)
        receipt=dict(url="https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=synthetic",
                     retrieved_at=TODAY.isoformat()+"T00:00:00Z",sha256="a"*64)
        publication=dict(url="https://europepmc.org/article/MED/123456",publication_year=YEAR)
        def prepare(text,**changes):
            hits=extract_numbers(text,publication,dict(metric="clinical_eligibility",scope="RU_SEARCH",query="synthetic"),receipt)
            hit=hits[-1]
            research=dict(indication=row["indication"],molecule_terms=[common["inn"]],
                          publications=[dict(publication,numeric_candidates=hits)])
            decision=dict(common,candidate_id=hit["id"],source_sha256=receipt["sha256"],**changes)
            return prepare_import(research,decision,today=TODAY)
        base=prepare("Russia had 1000 patients.",field="population_count",population_id="disease-stock",
                     prevalent_stock_confirmed=True,stock_definition="Synthetic prevalent stock")
        fraction=prepare("Russia reported 40%.",field="clinical_filter",population_id="severity-subgroup",
                         denominator_population_id="disease-stock",numerator_population_id="severity-subgroup",
                         conditional_clinical_eligibility_confirmed=True,not_access_or_prescribing=True)
        self.assertEqual(base["records"][0]["value"],1000)
        self.assertEqual(fraction["records"][0]["low"],"0.4")
        self.assertTrue(base["target_definition_required"])
        self.assertFalse(fraction["usable_in_financial_model"])
        self.assertEqual(estimate(row,[records[0],*base["records"],*fraction["records"],records[3]])[0]["value"],100)
        with self.assertRaises(ValueError):
            prepare("Russia had 1000 patients per year.",field="population_count",population_id="disease-stock",
                    prevalent_stock_confirmed=True,stock_definition="Synthetic")
        with self.assertRaises(ValueError):
            prepare("Russia reported 40%.",field="clinical_filter",population_id="severity-subgroup",
                    denominator_population_id="disease-stock",numerator_population_id="severity-subgroup",
                    conditional_clinical_eligibility_confirmed=True,not_access_or_prescribing=False)


    def test_expert_target_definition_review_imports_into_the_real_cohort_path(self):
        row, records = fixture()
        packet = dict(
            schema=DEFINITION_REVIEW_SCHEMA, inn=records[0]["inn"], indication=row["indication"],
            territory="RU", period=YEAR, population_id="eligible",
            metric="eligible_prevalent_patients", unit="patients",
            clinical_scope="drug_specific_market_eligibility", criteria=CRIT,
            source={"url":"https://example.invalid/synthetic","locator":"Section 2, Table 1","sha256":"a"*64},
            source_date=YEAR, method="Synthetic expert transcription",
            reviewer="Synthetic reviewer", reviewed_at=TODAY.isoformat(),
            rationale="Synthetic only; exact criteria checked against the cited source.",
            checks={name:True for name in DEFINITION_CHECKS})
        prepared = prepare_definition_import(packet, resolved_names=[records[0]["inn"]],
                                             indication=row["indication"], today=TODAY)
        definition = prepared["records"][0]
        self.assertEqual(definition["kind"], "target_definition")
        self.assertEqual(definition["status"], "verified")
        self.assertEqual(definition["review"]["reviewer"], "Synthetic reviewer")
        self.assertFalse(prepared["usable_in_financial_model"])
        self.assertFalse(prepared["target_definition_required"])
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            for i, record in enumerate([definition, *records[1:]]):
                path = Path(tmp)/f"reviewed-{i}.json"
                path.write_text(json.dumps({"schema":SCHEMA,"records":[record]}), encoding="utf8")
                ingest.upload(store, "europe_pmc", path, Job())
            bundle = commerce.bundle(store, store.home/"cache")
            self.assertEqual(len(bundle["import_receipts"]), 4)
            value, audit = estimate(row, bundle["records"])
            self.assertEqual(value["value"], 100)
            self.assertTrue(any(x.get("kind")=="target_definition" and x.get("decision")=="accepted" for x in audit))

    def test_target_definition_review_fails_closed_on_scope_or_provenance_gaps(self):
        row, records = fixture()
        base = dict(
            schema=DEFINITION_REVIEW_SCHEMA, inn=records[0]["inn"], indication=row["indication"],
            territory="RU", period=YEAR, population_id="eligible",
            metric="eligible_prevalent_patients", unit="patients",
            clinical_scope="drug_specific_market_eligibility", criteria=CRIT,
            source={"url":"https://example.invalid/synthetic","locator":"Section 2"},
            source_date=YEAR, method="Synthetic expert transcription",
            reviewer="Synthetic reviewer", reviewed_at=TODAY.isoformat(),
            rationale="Synthetic only", checks={name:True for name in DEFINITION_CHECKS})
        mutations = (
            lambda p: p["checks"].update(source_checked=False),
            lambda p: p["criteria"].update(age="unknown"),
            lambda p: p["source"].update(url="http://example.invalid/source"),
            lambda p: p.update(indication="Different indication"),
            lambda p: p.update(territory="US"),
            lambda p: p.update(period=str(TODAY.year-1)),
            lambda p: p.update(unit="patients_per_year"),
            lambda p: p.update(source_date=str(TODAY.year+1)),
            lambda p: p.update(reviewed_at=str(TODAY.year+1)+"-01-01"),
            lambda p: p.update(inn="Different molecule"),
            lambda p: p["source"].update(sha256="not-a-sha"),
            lambda p: p.update(test_fixture=True),
        )
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                packet = deepcopy(base)
                mutate(packet)
                with self.assertRaises(ValueError):
                    prepare_definition_import(packet, resolved_names=[records[0]["inn"]],
                                              indication=row["indication"], today=TODAY)

if __name__=="__main__":unittest.main()

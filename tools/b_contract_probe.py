"""Synthetic contract probes against pinned real PR1 and PR2 producer code.

Each producer is loaded from its own detached checkout; never pretend this is
a merged integration test. Only B's read-only projection is shared.
"""
import argparse
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def load(name,path):
    spec=spec_from_file_location(name,path)
    mod=module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def projection():
    return load("b_projection",ROOT/"pharmaradar/card_projection.py")


def dossier(p,indication="arbitrary disease"):
    nct="NCT00000001"
    f=dict(schema=p.SCHEMA,scope=dict(indication=indication,anchor_nct=nct),
           actual={},usable_in_financial_model=False)
    return dict(schema=p.DOSSIER,status="preliminary_not_approved",molecule="synthetic",
                test_fixture=True,indication_dossiers=[dict(indication=indication,anchor_nct=nct,
                preliminary_potential=dict(indication_funnel=f))]),f


def parity(p,d):
    from openpyxl import load_workbook
    projected=p.project(d)
    rows=projected["cards"][0]["rows"]
    book=load_workbook(BytesIO(p.workbook(projected)))
    try:
        assert list(book.active.values)[1:]==[tuple(r[k] if r[k]!="" else None for k in p.COLS) for r in rows]
        assert not any(c.data_type=="f" for sheet in book for row in sheet for c in row)
    finally:
        book.close()
    return rows


def sources(root):
    producer=load("source_contract",root/"pharmaradar/ru_sources.py")
    p=projection()
    d,_=dossier(p)
    inn="synthetic"
    date="2026-01-01"
    def normalize(s):return s.casefold().strip()
    snap=dict(status="snapshot_parsed",as_of=date,sha256="a"*64,receipt="fixture",
              coverage=dict(rows_scanned=1),products=[dict(inn=inn,receipt="fixture",snapshot_date=date,
                status="Действующий",source_row=2,registration="fixture-reg",product="fixture-product")])
    d["ru_source_bundle"]=producer.collect(inn,grls_lookup=lambda _:snap,
                                          normalize=normalize,identity_basis="fixture")
    rows=parity(p,d)
    assert [r["status"] for r in rows if r["group"]=="ГРЛС"][0]=="found"
    assert [r["status"] for r in rows if r["group"]=="Программы доступа"]==["source_unavailable"]
    assert all(r["value"] is None for r in rows[:6])
    snap["products"]=[]
    d["ru_source_bundle"]=producer.collect(inn,grls_lookup=lambda _:snap,normalize=normalize)
    assert next(r for r in parity(p,d) if r["group"]=="ГРЛС")["status"]=="not_found_in_checked_snapshot"
    print("PR1 actual producer -> card/XLSX: found, checked absence, unavailable access; no finance values")


def backend(root):
    sys.path.insert(0,str(root))
    from radar.commercial.regimen_exposure import build_regimen_exposure,augment_bundle
    from radar.commercial.indication_funnel import scoped_market_funnel,foreign_price_references
    fixtures=load("producer_fixture",root/"workspace_tests/test_regimen_exposure.py")
    r,c,price=fixtures.fixture()
    c["scope"]["unit"]="courses_per_year"
    c["eligible_estimate"]=dict(value=100,low=100,high=100,status="estimate",
                               method="Synthetic count",steps=[dict(fixtures.E)])
    common={k:r[k] for k in ("inn","indication","territory","period","population_id","criteria","basis","regimen_id","presentation_id")}
    common.update(fixtures.E,kind="commercial_input")
    access=dict(common,field="access_fraction",value=.5,unit="fraction_of_eligible",
                denominator_population_id=r["population_id"],numerator_population_id="accessible")
    share=dict(common,field="share_fraction",value=.2,unit="fraction_of_accessible",denominator_population_id="accessible")
    price_input = dict(common)
    price_input.update({
        "field": "_".join(("net", "rub", "per", "pack")),
        "value": 80,
        "unit": "_".join(("RUB", "per", "pack", "manufacturer", "net")),
        "price_basis": "_".join(("registered", "ceiling")),
    })
    reference=dict(r,kind="foreign_price_reference",comparator_inn=r["inn"],exposure_source="reviewed_regimen_pack",
                   pack_equivalence_confirmed=True,value=20,unit="currency_per_pack",country="DE",currency="EUR",
                   price_tier="list",vat_basis="ex_vat",comparability_method="Synthetic reviewed equivalence",
                   fx=dict(fixtures.E,value=100,currency="EUR",unit="RUB_per_currency_unit"))
    bundle=dict(records=[r,access,share,price_input,reference])
    p=projection();d,f=dossier(p,c["scope"]["indication"])
    f["cohort_estimate"]=c
    def project():
        exposure=build_regimen_exposure(c,bundle,[price])
        augmented=augment_bundle(bundle,exposure)
        f.update(regimen_exposure=exposure,scoped_market_funnel=scoped_market_funnel(c,augmented),
                 foreign_price_references=foreign_price_references(c,augmented))
        rows=parity(p,d)
        group=[x for x in rows if x["group"]=="Уточнённая воронка · фиксированная экспозиция"]
        assert [x["value"] for x in group[1:6]]==[100,50,10,500,50]
        assert group[5]["unit"]=="pack_equivalents_per_year"
        assert all(x["value"] is None for x in rows[:6])
        assert next(x for x in rows if x["field"]=="Стоимость сравнимой экспозиции")["value"]==10000
        return group[6]["value"]
    assert project() is None
    net["price_basis"]="manufacturer_net"
    assert project()==4000
    print("PR2 actual producer -> card/XLSX: 100,50,10,500,50; revenue null for ceiling, 4000 for explicit net; foreign reference 10000 separate")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("stream",choices=("sources","backend"))
    parser.add_argument("root",type=Path)
    args=parser.parse_args()
    (sources if args.stream=="sources" else backend)(args.root.resolve())

"""Live acceptance against a running local PharmaRadar, without preselecting NCT.

Only explicit --live permits outbound requests by the application. The report
and raw responses stay in a NEW local folder; never publish source snapshots.
"""
import argparse
from datetime import datetime, timezone
from io import BytesIO
import json
from pathlib import Path
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openpyxl import load_workbook

NAMES = ("ралинепаг", "дупилумаб")
STAGES = ("eligible","access","prescriptions","therapy_volume","packs","manufacturer_revenue")


def call(site, path, body=None, method=None):
    data = json.dumps(body,ensure_ascii=False).encode("utf8") if body is not None else None
    headers = {"X-PharmaRadar":"1","Content-Type":"application/json"} if body is not None or method in ("POST","DELETE","PUT","PATCH") else {}
    with urlopen(Request(site+"/api/v1/"+path,data=data,headers=headers,method=method),timeout=60) as response:
        return response.read()


def get(site,path,body=None):
    return json.loads(call(site,path,body))


def save(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")


def wait(site, ident, timeout):
    deadline=time.monotonic()+timeout
    trace=[]
    while time.monotonic()<deadline:
        job=get(site,"jobs/"+ident)
        stage={"status":job.get("status"),"progress":job.get("progress")}
        if not trace or trace[-1]!=stage:
            trace.append(stage)
        if job["status"] not in ("queued","running"):
            return job,trace
        time.sleep(2)
    # Stop this acceptance job, never leave an unobserved live collector running.
    try:
        call(site,"jobs/"+ident,method="DELETE")
    except Exception:
        pass
    return {"status":"timeout","progress":trace[-1]["progress"] if trace else None},trace


def summarize(dossier):
    identity=dossier.get("identity_resolution") or {}
    rows=[]
    for row in dossier.get("indication_dossiers") or []:
        p=row.get("preliminary_potential") or {}
        f=p.get("indication_funnel") or {}
        actual=f.get("actual") or {}
        stages={s.get("id"):s for s in actual.get("stages",[]) if isinstance(s,dict)}
        rows.append({"indication":row.get("indication"),"nct":row.get("anchor_nct"),
            "error":row.get("error"),"funnel_status":actual.get("status") or f.get("status"),"scope":f.get("scope"),
            "stages":[{"id":key,**{k:stages.get(key,{}).get(k) for k in ("value","low","high","unit","status","missing_reason","blocked_by")}} for key in STAGES],
            "first_blocked_stage":actual.get("first_blocked_stage"),
            "scoped_market_status":(f.get("scoped_market_funnel") or {}).get("status"),
            "scoped_first_blocker":(f.get("scoped_market_funnel") or {}).get("first_blocked_stage"),
            "regimen_status":(row.get("regimen_source_candidates") or {}).get("status"),
            "cohort_search_status":(row.get("cohort_discovery") or {}).get("status"),
            "cohort_coverage":(row.get("cohort_discovery") or {}).get("coverage_summary"),
            "market_candidate_count":(row.get("market_research") or {}).get("numeric_candidate_count"),
            "cohort_status":(f.get("cohort_estimate") or {}).get("status"),
            "cohort_first_missing":(f.get("cohort_estimate") or {}).get("first_missing"),
            "market_research_status":(row.get("market_research") or {}).get("status"),
            "scenario_groups":[{"basis":g.get("basis"),"scenarios":[s.get("scenario_id") for s in g.get("scenarios",[])]} for g in f.get("scenario_groups",[])],
            "next_action":p.get("next_action")})
    first=None
    identity_status=identity.get("status")
    if dossier.get("status")=="identity_resolution_required" or not identity.get("clinical_search_terms") or identity_status not in ("unique_source_candidate","local_catalog"):
        first={"stage":"identity","status":identity_status,"owner":"PR #2 commercial backend; verify evidence and provider coverage"}
    elif not rows:
        first={"stage":"registry/indication","owner":"PR #2 commercial backend; verify provider coverage first"}
    elif any(row["error"] for row in rows):
        first={"stage":"indication_collection","owner":"PR #2 commercial backend; inspect source failure"}
    elif any(row["first_blocked_stage"] for row in rows):
        first={"stage":"funnel","blocked":[{"indication":row["indication"],"nct":row["nct"],"stage":row["first_blocked_stage"]} for row in rows if row["first_blocked_stage"]],
               "owner":"PR #1 source evidence and PR #2 applicability/inputs; verify the missing input"}
    anchors={}
    for row in rows:
        if row["nct"]:
            anchors.setdefault(row["nct"],[]).append(row["indication"])
    return {"dossier_status":dossier.get("status"),"identity_status":identity.get("status"),
        "clinical_search_terms":identity.get("clinical_search_terms"),"first_blocker":first,
        "indications":rows,"shared_anchor_groups":[{"nct":nct,"indications":names} for nct,names in anchors.items() if len(names)>1],"access_status":(dossier.get("access") or {}).get("status"),
        "cohort_index":dossier.get("cohort_index"),
        "registration_status":((dossier.get("ru_source_bundle") or {}).get("registration") or {}).get("status"),
        "registry_coverage":dossier.get("registry_coverage"),
        "deferred_count":len(dossier.get("deferred_indications") or []),
        "label_status":(dossier.get("label_evidence") or {}).get("status"),
        "sources":[{k:s.get(k) for k in ("name","source","url","status","error","retrieved_at","checked_at")} for s in dossier.get("sources",[]) if isinstance(s,dict)]}


def parity(xlsx, projection):
    book=load_workbook(BytesIO(xlsx))
    try:
        sheet=book["Карточка"]
        actual=list(sheet.values)
        cols=actual[0]
        expected=[tuple(row[k] if row[k]!="" else None for k in cols) for card in projection["cards"] for row in card["rows"]]
        chunks={}
        if "Длинные поля" in book.sheetnames:
            for i,key,part,value in list(book["Длинные поля"].values)[1:]:
                chunks.setdefault((i,key),[]).append((part,value))
        rebuilt=[tuple("".join(t for _,t in sorted(chunks[(i,key)])) if (i,key) in chunks else val for key,val in zip(cols,row)) for i,row in enumerate(actual[1:],2)]
        if rebuilt!=expected or any(c.data_type=="f" for s in book for r in s for c in r):
            raise ValueError("Card JSON and downloaded XLSX differ")
        return len(expected)
    finally:
        book.close()


def run(site,out,timeout,names=NAMES,*,full_text=False,max_indications=3):
    if not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost):[0-9]{1,5}",site):
        raise ValueError("Use the exact local app address (loopback only).")
    out.mkdir(parents=True,exist_ok=False)
    report={"checked_at":datetime.now(timezone.utc).isoformat(),"initial_profile":get(site,"status"),"items":[]}
    for i,name in enumerate(names,1):
        item={"query":name,"status":"not_run"}
        try:
            # Do not send an international name, selected disease or NCT.
            initial=get(site,"jobs",{"kind":"commercial","query":name,"live":True,"full_text":full_text,"max_indications":max_indications})
            ident=initial["id"]
            item["job_id"]=ident
            job,trace=wait(site,ident,timeout)
            item.update(status=job["status"],trace=trace,error=job.get("error"))
            if job["status"]=="done":
                dossier=job["result"]
                save(out/f"{i}-dossier.json",dossier)
                item.update(summarize(dossier))
                if dossier.get("test_fixture"):
                    raise ValueError("Synthetic result received on live route")
                projection=get(site,f"jobs/{ident}/card")
                xlsx=call(site,f"jobs/{ident}/card.xlsx")
                item["diagnostic"]=projection.get("diagnostic",False)
                item["xlsx_rows"]=parity(xlsx,projection)
                save(out/f"{i}-card.json",projection)
                (out/f"{i}-card.xlsx").write_bytes(xlsx)
        except HTTPError as exc:
            item["http_error"]=exc.code
            item["error"]=exc.read().decode("utf8",errors="replace")[:1000]
        except Exception as exc:
            item["error"]=type(exc).__name__+": "+str(exc)
        report["items"].append(item)
        save(out/"report.json",report)
        print(name, item.get("status"),item.get("dossier_status"),item.get("xlsx_rows"),flush=True)
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("site")
    parser.add_argument("out",type=Path)
    parser.add_argument("--live",action="store_true",required=True,help="Explicit consent to the application's external requests")
    parser.add_argument("--timeout",type=int,default=1200)
    parser.add_argument("--name", action="append", help="Arbitrary INN; repeat for multiple independent queries")
    parser.add_argument("--full-text",action="store_true",help="Explicitly allow permitted OA full text processing")
    parser.add_argument("--max-indications",type=int,choices=range(1,11),default=3)
    args=parser.parse_args()
    run(args.site,args.out,args.timeout,args.name or NAMES,full_text=args.full_text,max_indications=args.max_indications)

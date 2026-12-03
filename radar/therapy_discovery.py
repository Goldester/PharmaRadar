"""US primary-source discovery; label indications are not recommendations."""
from datetime import datetime, timezone
import hashlib
import json
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from html import unescape
FDA="https://api.fda.gov/drug/label.json"
EPMC="https://www.ebi.ac.uk/europepmc/webservices/rest/search"

def get_json(url):
    with urlopen(Request(url,headers={"User-Agent":"PharmaRadar/1.0 source discovery"}),timeout=20) as f:
        raw=f.read(12_000_001)
    if len(raw)>12_000_000: raise ValueError("Response too large")
    return json.loads(raw),hashlib.sha256(raw).hexdigest()

def clean(s):
    return " ".join(unescape(re.sub(r"<[^>]*>"," ",s or "")).split())

def terms(name):
    return list(dict.fromkeys([name," ".join(re.sub(r"\bmellitus\b","",name,flags=re.I).split())]))

def contains(s,phrases):
    return any(re.search(r"(?<!\w)"+re.escape(p)+r"(?!\w)",s,re.I) for p in phrases)

def sentences(s):
    return re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])",s)

def indication(row,phrases):
    for i,section in enumerate(row.get("indications_and_usage") or []):
        for j,s in enumerate(sentences(clean(section))):
            m=re.search(r"\bindicated\s+(?:as\b[^.;]{0,180}\s+)?(?:for\s+|to\s+)(.{3,650})",s,re.I)
            if not m or re.search(r"\b(?:not indicated|not recommended|contraindicated|limitations of use)\b",s,re.I): continue
            clause=m[1]
            if not contains(clause,phrases) or len(s.split())>100: continue
            target=re.search(r"\b(?:treatment|management|control)\s+of\s+(.+)",clause,re.I)
            if target and contains(re.split(r"\b(?:in patients|in adults|in children|in pediatric|with a history|who have)\b",target[1],maxsplit=1,flags=re.I)[0],phrases):
                return s,i,j
            if re.search(r"\bimprove glycemic control\b",clause,re.I) and contains(clause,phrases):
                return s,i,j
    return None

def label_records(rows,phrases):
    docs,records=[],[]
    seen=set()
    for row in rows:
        fd=row.get("openfda") or {}
        apps=[a for a in fd.get("application_number",[]) if re.fullmatch(r"(NDA|BLA|ANDA)\d+",a)]
        generic=fd.get("generic_name") or []
        substances=fd.get("substance_name") or []
        sid,ident=row.get("set_id"),row.get("id")
        if not apps or not generic or not substances or not sid or not ident or sid in seen: continue
        hit=indication(row,phrases)
        if not hit: continue
        try: effective=datetime.strptime(row["effective_time"],"%Y%m%d").date().isoformat()
        except (KeyError,ValueError): continue
        seen.add(sid)
        fragment,i,j=hit
        url="https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="+sid
        docid="US:SPL:"+ident
        docs.append(dict(id=docid,country="US",organization="FDA SPL / "+("; ".join(fd.get("manufacturer_name") or []) or "labeler unidentified"),
            title=" / ".join(fd.get("brand_name") or generic),edition=effective,publication_date=None,updated_at=effective,url=url,language="en",
            access="public_structured_label",scope="US product labeling, not guideline",status="found",coverage="partial",applications=apps,set_id=sid,version=row.get("version")))
        records.append(dict(doc_id=docid,kind="regulatory_label_indication",country="US",source_url=url,
            section=f"SPL {ident} / indications_and_usage[{i}] / sentence {j+1}",fragment=fragment,original=" / ".join(generic),generic_names=generic,
            active_substances=substances,inns=[],cohort=dict(other=fragment,age=None,severity=None,stage=None,biomarker=None,prior_therapy=None),
            line=None,polarity="positive",review_status="machine_extracted_explicit_label_indication",
            timing=dict(status="known_label_edition",edition=effective,exact_date=None,interval=None),registration=None,actual_use=None,subtype_applicability="not_established"))
    return docs,records

def source_call(url,loader,kind):
    try:
        data,sha=loader(url)
        return data,dict(source=kind,query_url=url,status="found",sha256=sha,retrieved_at=datetime.now(timezone.utc).isoformat())
    except HTTPError as exc:
        if exc.code==404 and kind=="openFDA":
            try:
                if json.loads(exc.read()).get("error",{}).get("code")=="NOT_FOUND":
                    return {"results":[]},dict(source=kind,query_url=url,status="no_matches")
            except (ValueError,OSError): pass
        return None,dict(source=kind,query_url=url,status="source_unavailable",reason=str(exc))
    except (OSError,ValueError) as exc:
        return None,dict(source=kind,query_url=url,status="source_unavailable",reason=str(exc))

def discover(selected,*,loader=get_json):
    phrases=terms(selected["family_name_en"])
    quoted=[p.replace('"',"") for p in phrases]
    q="("+" OR ".join('indications_and_usage:"'+p+'"' for p in quoted)+") AND (openfda.application_number:NDA* OR openfda.application_number:BLA* OR openfda.application_number:ANDA*)"
    fdaurl=FDA+"?"+urlencode(dict(search=q,limit=50))
    epquery="("+" OR ".join('TITLE:"'+p+'"' for p in quoted)+') AND (PUB_TYPE:"practice guideline" OR PUB_TYPE:"guideline" OR TITLE:"clinical practice guideline" OR TITLE:"clinical guideline")'
    epurl=EPMC+"?"+urlencode(dict(query=epquery,format="json",resultType="core",pageSize=40))
    data,fc=source_call(fdaurl,loader,"openFDA")
    docs,records=label_records(data.get("results",[]),phrases) if data else ([],[])
    if data is not None:
        fc.update(total=data.get("meta",{}).get("results",{}).get("total"),checked=len(data.get("results",[])),
                  status="found" if records else "needs_manual_review" if data.get("results") else "no_matches")
    candidates=[]
    ep,ec=source_call(epurl,loader,"Europe PMC")
    if ep is not None:
        for item in ep.get("resultList",{}).get("result",[]):
            title=clean(item.get("title"))
            org=re.search(r"\b(American (?:College|Academy|Association|Society|Thoracic Society|Diabetes Association)[^:;.]{0,100}|National Asthma Education and Prevention Program[^:;.]{0,100}|U\.S\. Preventive Services Task Force|Veterans Affairs[^:;.]{0,80})",title,re.I)
            if not org or not contains(title,phrases) or not item.get("pmid"): continue
            pmid=str(item["pmid"])
            abstract=clean(item.get("abstractText"))
            fragment=next((s for s in sentences(abstract) if contains(s,phrases) and re.search(r"\brecommend",s,re.I) and len(s.split())<=70),None)
            candidates.append(dict(id="US:PMID:"+pmid,country="US",organization=org[0],title=title,edition=str(item.get("pubYear")) if item.get("pubYear") else None,
                publication_date=item.get("firstPublicationDate"),url="https://pubmed.ncbi.nlm.nih.gov/"+pmid+"/",language="en",access="publisher_abstract_index",
                scope="guideline candidate; full text and currentness not verified",status="needs_manual_review",coverage="partial",fragment=fragment,section="Author abstract" if fragment else None))
        ec.update(total=ep.get("hitCount"),checked=len(ep.get("resultList",{}).get("result",[])),status="needs_manual_review" if candidates else "no_matches")
    from radar.guideline_discovery import discover_guidelines
    gd,gr,gs=discover_guidelines(selected,loader)
    known={d["id"] for d in gd}
    candidates=[d for d in candidates if d["id"] not in known]+gd
    status="found" if records or gr else "needs_manual_review" if candidates or fc["status"]=="needs_manual_review" else "source_unavailable" if any(c["status"]=="source_unavailable" for c in (fc,ec)) else "not_found_in_checked_search"
    return dict(country="US",status=status,coverage="partial" if docs or candidates else "none",documents=docs+candidates,recommendations=[],therapy_evidence=records,guideline_evidence=gr,
        discovery=dict(status=status,sources=[fc,ec]+gs,scope="US labels and primary guideline extraction; bounded query, not exhaustive",requested_code=selected["code"],
        search_family_code=selected["family_code"],search_terms=phrases),gap_reason="Machine-extracted guideline directives require clinical review." if gr else "No verified guideline recommendation extracted; labels are separate evidence." if records or candidates else "No verified therapy evidence in checked search.")

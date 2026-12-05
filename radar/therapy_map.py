"""Independent, evidence-scoped therapy map; not clinical or market advice."""
import argparse
import copy
from datetime import date, datetime, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler

SCHEMA = "pharmaradar.therapy_map.v1"
COUNTRIES = ("RU", "US", "JP", "CN")
CATALOGS = {
    "RU": ["https://cr.minzdrav.gov.ru/"],
    "US": ["https://www.aad.org/member/clinical-quality/guidelines/atopic-dermatitis", "https://rheumatology.org/clinical-practice-guidelines"],
    "JP": ["https://minds.jcqhc.or.jp/", "https://www.tukaku.jp/en/guideline/"],
    "CN": ["https://cmab.yiigle.com/"],
}
DATA = Path(__file__).with_name("therapy_map_index.json")

def key(value):
    return " ".join(str(value).casefold().replace("ё", "е").split())

def resolve(query, index, classification=None, modification=None, release=None, selection=None):
    q = key(query)
    m = re.fullmatch(r"(?:icd[- ]?10(?:-cm)?|мкб[- ]?10)[: ]+(.+)", q)
    code = (m[1] if m else q).upper()
    if m:
        if classification and classification != "ICD-10":
            return {"status":"needs_manual_review","candidates":[],"input":query}
        classification = "ICD-10"
        if q.startswith("icd-10-cm"):
            if modification and modification != "CM":
                return {"status":"needs_manual_review","candidates":[],"input":query}
            modification = "CM"
    is_code = bool(re.fullmatch(r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?", code))
    supported = classification in (None, "ICD-10") and modification is None and release in (None, "2019")
    candidates = []
    for d in index["diseases"]:
        if is_code:
            matches = supported and code in d["codes"]
        else:
            matches = q in {key(d["name_en"]), key(d["name_ru"]), *map(key,d["aliases"])}
            matches = matches or d["id"] in index["ambiguities"].get(q, [])
        if matches:
            candidates.append(d)
    if selection:
        candidates = [d for d in candidates if d["id"] == selection]
    status = "resolved" if len(candidates)==1 else "ambiguous" if candidates else "needs_manual_review"
    return {"input":query,"status":status,"candidates":candidates,
            "classification":{"system":classification or ("ICD-10" if supported and (is_code or candidates) else None),
            "input_code":code if is_code else None,"national_modification":modification,
            "input_release":release,"reference_release":"2019" if supported and candidates else None,
            "reference_url":"https://icd.who.int/browse10/2019/en/" if supported and candidates else None},
            "selected":candidates[0] if status=="resolved" else None,
            "scope_warning":"Exact code mapped to disease family; verify subtype-specific applicability." if is_code and "." in code and candidates else None}

def _edition_precision(value):
    value = str(value or "")
    if re.fullmatch(r"\d{4}", value):
        return "year"
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return "month"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return "day"
    return None


def timing(row, docs, rows):
    doc = docs[row["doc_id"]]
    edition = doc.get("edition")
    base = {
        "status": "already_recommended_in_edition",
        "exact_date": None, "precision": None,
        "edition": edition, "edition_date": edition,
        "edition_status": ("verified" if edition and (doc.get("source_url") or doc.get("url"))
                          else "benchmark" if edition else "missing"),
        "edition_precision": _edition_precision(edition),
        "edition_unit": "calendar_date", "edition_country": doc.get("country"),
        "edition_source": {"doc_id": doc.get("id"), "url": doc.get("source_url") or doc.get("url")},
        "edition_method": "Edition metadata from the source document; not inferred from recommendation history.",
        "publication_date": doc.get("publication_date"),
        "first_documented_inclusion_date": None,
        "first_documented_inclusion_unit": "calendar_date",
        "first_documented_inclusion_country": doc.get("country"),
        "first_documented_inclusion_method": "No explicit historical inclusion evidence; exact date remains null.",
        "first_documented_inclusion_precision": None,
        "first_documented_inclusion_status": "missing",
        "first_documented_inclusion_source": None,
        "first_documented_inclusion_interval": None,
        "interval": None, "evidence_doc_ids": [doc["id"]],
    }
    if row["polarity"] == "negative":
        base["status"] = "negative_in_edition"
        base["first_documented_inclusion_method"] = "This edition records a negative recommendation; no first positive inclusion date is established."
        return base
    exact = row.get("explicit_inclusion")
    if exact and exact.get("source_url") and exact.get("section") and exact.get("precision") in ("day", "month", "year"):
        value = exact.get("date", "")
        try:
            precision = exact["precision"]
            date.fromisoformat(value + ("-01-01" if precision == "year" else "-01" if precision == "month" else ""))
            if len(value) != {"day": 10, "month": 7, "year": 4}[precision]:
                raise ValueError("invalid precision")
        except ValueError:
            return base
        return {
            **base, "status": "explicit_inclusion", "exact_date": value,
            "precision": precision, "explicit_evidence": exact,
            "first_documented_inclusion_date": value,
            "first_documented_inclusion_precision": precision,
            "first_documented_inclusion_status": "verified",
            "first_documented_inclusion_source": exact,
            "first_documented_inclusion_method": "Explicit dated first-inclusion statement in the cited source section.",
        }
    history = row.get("history", {})
    previous = docs.get(history.get("prior_doc_id"))
    if previous and history.get("verified_absence") is True and history.get("comparison_basis") and history.get("prior_section") and (
        previous["country"], previous["disease"], previous.get("series")) == (
            doc["country"], doc["disease"], doc.get("series")
        ) and doc.get("series") and previous["edition"] < doc["edition"]:
        identity = (row["inns"], row.get("class_id"), row["cohort"], row["line"])
        prior_match = any(
            r["doc_id"] == previous["id"] and r["polarity"] != "negative"
            and (r["inns"], r.get("class_id"), r["cohort"], r["line"]) == identity
            for r in rows
        )
        if not prior_match:
            interval = {"after_edition": previous["edition"], "by_edition": doc["edition"]}
            return {
                **base, "status": "interval", "precision": history["precision"],
                "first_documented_inclusion_status": "benchmark",
                "first_documented_inclusion_method": "Bounded interval between a source-verified prior absence and the first positive edition; exact date unknown.",
                "first_documented_inclusion_source": [
                    {"doc_id": previous["id"], "url": previous.get("source_url") or previous.get("url"),
                     "edition": previous["edition"], "role": "verified_absence"},
                    {"doc_id": doc["id"], "url": doc.get("source_url") or doc.get("url"),
                     "edition": doc["edition"], "role": "first_positive_edition"},
                ],
                "interval": interval, "first_documented_inclusion_interval": interval,
                "evidence_doc_ids": [previous["id"], doc["id"]],
                "comparison": history,
            }
    return base

class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts=[]
    def handle_data(self,data):
        self.parts.append(data)

def probe(url, markers, timeout=12):
    """Bounded optional HTML access check; no authentication, no paywall bypass."""
    from radar.asia_catalog_probe import rights_restricted
    class RightsRedirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if rights_restricted(newurl):
                raise ValueError("rights_permission_required")
            return super().redirect_request(req, fp, code, msg, headers, newurl)
    try:
        if rights_restricted(url):
            return {"status":"source_unavailable","reason":"rights_permission_required","attempted_at":datetime.now(timezone.utc).isoformat()}
        with build_opener(RightsRedirect()).open(Request(url,headers={"User-Agent":"PharmaRadar/1.0 (research source check)"}),timeout=timeout) as response:
            if "html" not in response.headers.get_content_type():
                return {"status":"needs_manual_review","reason":"non-HTML source"}
            raw=response.read(2_000_001)
            if len(raw)>2_000_000:
                return {"status":"needs_manual_review","reason":"size limit"}
            parser=Text()
            parser.feed(raw.decode(response.headers.get_content_charset() or "utf-8",errors="replace"))
            body=key(" ".join(parser.parts))
            matches=[m for m in markers if key(m) in body]
            return {"status":"found" if markers and len(matches)==len(markers) else "needs_manual_review",
                    "matched_markers":matches,"expected_markers":markers,
                    "sha256":hashlib.sha256(raw).hexdigest(),"final_url":response.geturl(),
                    "retrieved_at":datetime.now(timezone.utc).isoformat(),
                    "warning":"Marker presence is not re-extraction or clinical verification."}
    except (OSError,ValueError) as exc:
        return {"status":"source_unavailable","reason":str(exc),"attempted_at":datetime.now(timezone.utc).isoformat()}

def build(query, *, index=None, live=False, fetch=probe, classification=None, modification=None, release=None, selection=None, discover_missing=True, reference=None, discovery_loader=None, ru_discovery_loader=None, asia_discovery_loader=None, authorized_root=None):
    from radar.source_profile import load_therapy_index
    index, index_receipt = load_therapy_index(DATA, index)
    index = copy.deepcopy(index)
    resolution=resolve(query,index,classification,modification,release,selection)
    if resolution["status"]=="needs_manual_review" and discover_missing and classification in (None,"ICD-10") and modification is None and release in (None,"2019") and "icd-10-cm" not in key(query):
        from radar.icd_reference import resolve as independent_resolve
        try:
            from radar.ru_guideline_discovery import load as catalog_load
            resolution=independent_resolve(query,reference=reference,selection=selection,catalog_loader=ru_discovery_loader or catalog_load)
        except (OSError,ValueError) as exc:
            resolution["reference_error"]=str(exc)
    selected=resolution.get("selected")
    if selected and "family_code" not in selected:
        family=selected["codes"][0].split(".")[0]
        requested=resolution.get("classification",{}).get("input_code") or family
        selected.update(code=requested,family_code=family,family_name_en=selected["name_en"],family_name_ru=selected["name_ru"],subtype_name_en=None)
    docs={d["id"]:d for d in index["documents"]}
    result={"schema":SCHEMA,"resolution":resolution,"mode":"indexed_with_live_check" if live else "reviewed_index",
            "warning":"Partial evidence map; absence is not non-use or non-registration. Not a prescribing guide.",
            "countries":[], "index_receipt":index_receipt}
    if index_receipt["status"] in ("missing", "invalid_or_unreadable"):
        result["mode"]="discovery_without_index" if discover_missing else "index_unavailable"
    cache={}
    for country in COUNTRIES:
        country_docs=[d for d in docs.values() if selected and d["disease"]==selected["id"] and d["country"]==country]
        items=[]
        for doc in country_docs:
            source_rows=[r for r in index["rows"] if r["doc_id"]==doc["id"]]
            if live:
                markers=sorted({r.get("live_marker",r["original"]) for r in source_rows})
                k=(doc["url"],tuple(markers))
                if k not in cache:
                    try:
                        cache[k]=fetch(doc["url"],markers)
                    except (OSError,ValueError) as exc:
                        cache[k]={"status":"source_unavailable","reason":str(exc)}
                doc["live_check"]=cache[k]
            doc["status"]=("source_unavailable" if doc.get("live_check",{}).get("status")=="source_unavailable" else
                "needs_manual_review" if doc["access"]=="indexed_excerpt" or doc.get("live_check",{}).get("status")=="needs_manual_review" else
                "found" if source_rows else "not_found_in_checked_edition" if doc.get("coverage")=="complete_for_scope" else "needs_manual_review")
            for r in source_rows:
                r.update({"timing":timing(r,docs,index["rows"]),"source_url":doc["url"],
                          "review_status":r.get("review_status","indexed_verified"),
                          "registration":None,"actual_use":None,"source_status":doc["status"]})
                if live:
                    check=doc["live_check"]
                    r["live_marker_status"]=("matched" if r.get("live_marker",r["original"]) in check.get("matched_markers",[]) else "unconfirmed")
                items.append(r)
        statuses={d["status"] for d in country_docs}
        status=next((s for s in ("found","needs_manual_review","source_unavailable","not_found_in_checked_edition") if s in statuses),"needs_manual_review")
        result["countries"].append({"country":country,"status":status,"coverage":"partial" if items else "none",
            "status_counts":{s:sum(d["status"]==s for d in country_docs) for s in ("found","needs_manual_review","source_unavailable","not_found_in_checked_edition")},
            "catalogs":CATALOGS[country],"documents":country_docs,"recommendations":items,
            "gap_reason":None if items else "No checked recommendations for this input; manual source discovery required."})
    if selected and discover_missing:
        from radar.therapy_discovery import discover
        for i,c in enumerate(result["countries"]):
            if c["recommendations"]:
                c["discovery"]={"status":"not_needed_indexed"}
                continue
            if c["country"]=="RU":
                from radar.ru_guideline_discovery import discover_ru
                found=discover_ru(selected,**({"loader":ru_discovery_loader} if ru_discovery_loader else {}))
            elif c["country"]=="US":
                found=discover(selected,**({"loader":discovery_loader} if discovery_loader else {}))
            else:
                from radar.asia_catalog_probe import discover_asia
                found=discover_asia(selected,c["country"],**({"loader":asia_discovery_loader} if asia_discovery_loader else {}))
            found["catalogs"]=c["catalogs"] if c["country"] in ("RU","US") else sorted({r["query_url"].split("?")[0] for r in found["source_receipts"] if r["source"]!="Wikidata translation candidates"})
            found["documents"]=c["documents"]+found["documents"]
            found["status_counts"]={s:sum(d["status"]==s for d in found["documents"]) for s in ("found","needs_manual_review","source_unavailable","not_found_in_checked_edition")}
            result["countries"][i]=found
            if index_receipt["status"] not in ("missing","invalid_or_unreadable"):
                result["mode"]="indexed_plus_discovery"
    if selected and authorized_root is not None:
        from radar.authorized_asia import load as load_authorized
        for c in result["countries"]:
            if c["country"] not in ("JP","CN"):
                continue
            local=load_authorized(authorized_root,selected,c["country"])
            c["documents"].extend(local["documents"])
            c.setdefault("guideline_candidates",[]).extend(local["guideline_candidates"])
            receipts=local["discovery"]["sources"]
            c.setdefault("source_receipts",[]).extend(receipts)
            c.setdefault("discovery",{}).setdefault("sources",[]).extend(receipts)
            if local["documents"]:
                c["coverage"]="partial"
                if c["status"]!="found":
                    c["status"]="needs_manual_review"
                    c["gap_reason"]="Authorized local text supplied; clinical scope and extraction require review."
                c["status_counts"]={k:sum(d["status"]==k for d in c["documents"]) for k in ("found","needs_manual_review","source_unavailable","not_found_in_checked_edition")}
    return result

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("query")
    p.add_argument("--classification")
    p.add_argument("--modification")
    p.add_argument("--release")
    p.add_argument("--select",dest="selection")
    p.add_argument("--live",action="store_true",help="Check public HTML markers; preserve reviewed snapshot.")
    p.add_argument("--indexed-only",action="store_true",help="Disable new network discovery.")
    p.add_argument("--authorized-guidelines",type=Path,help="Local directory containing an authorized guideline manifest; no new document retrieval.")
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    result=build(args.query,live=args.live,classification=args.classification,modification=args.modification,release=args.release,selection=args.selection,discover_missing=not args.indexed_only,authorized_root=args.authorized_guidelines)
    payload=json.dumps(result,ensure_ascii=False,indent=2)+"\n"
    if args.out:
        args.out.write_text(payload,encoding="utf-8")
    else:
        print(payload,end="")
    return 0

if __name__=="__main__":
    raise SystemExit(main())

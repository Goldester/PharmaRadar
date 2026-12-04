"""Dated, hash-pinned RU guideline metadata discovery; official PDF candidates only."""
import csv
from datetime import datetime,timezone
from functools import lru_cache
import hashlib
import io
import re
from urllib.parse import urlsplit
from urllib.request import Request,urlopen

DATASET="https://data.mendeley.com/datasets/jcpbp85rph/1"
CSV="https://data.mendeley.com/public-files/datasets/jcpbp85rph/files/479e1f8d-2d87-40d4-b33c-133a442b8d0a/file_downloaded"
SHA="b40c9e0299ffe2d864ec6f030b74861aa7cd0a1d83acabc2c2015c1d1ca65ae1"
SNAPSHOT="2026-08-04"
HOSTS={"apicr.minzdrav.gov.ru","cr.minzdrav.gov.ru"}
ICD=re.compile(r"(?<![A-Z0-9])([A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?)(?![A-Z0-9.])")

def get(url,limit=5_000_000):
    with urlopen(Request(url,headers={"User-Agent":"PharmaRadar/1.0 source discovery"}),timeout=12) as f:
        raw=f.read(limit+1)
        final=f.geturl()
    if len(raw)>limit: raise ValueError("Response exceeds limit")
    return raw,final

def norm(s):
    return " ".join(str(s or "").casefold().replace("ё","е").split())

def official(url):
    u=urlsplit(url)
    return u.scheme=="https" and u.hostname in HOSTS and not u.username and not u.password

def parse(raw,verify=True):
    digest=hashlib.sha256(raw).hexdigest()
    if verify and digest!=SHA: raise ValueError("Published CSV checksum mismatch")
    content=raw.decode("utf-8-sig")
    dialect=csv.Sniffer().sniff(content[:10000],delimiters=",;\t")
    reader=csv.DictReader(io.StringIO(content),dialect=dialect)
    keys=reader.fieldnames or []
    rows=list(reader)
    lookup={k.casefold().strip():k for k in keys}
    def col(*options):
        return next((lookup[k] for k in options if k in lookup),None)
    identity=col("code_version","codeversion","document_id_version")
    title=col("title","name","guideline_title","document_title","clinical_recommendation_title","cr_title","title_ru")
    if not title:
        title=next((k for k in keys if "title" in k.lower() and "file" not in k.lower()),None)
    codes=[k for k in keys if re.search(r"icd|mkb|мкб",k,re.I)]
    if not identity or not title or not codes:
        raise ValueError("Unrecognized catalog schema: "+", ".join(keys))
    if verify and len(rows)!=1233: raise ValueError("Unexpected catalog row count: "+str(len(rows)))
    mapping=dict(identity=identity,title=title,codes=codes,
        publication=col("publication_date","published_at","date_publication","date_publish","publish_date","date","publication","published_date"),
        status=col("status","state","active","is_active","record_status","guideline_status","version_status","is_archive","archived","kind"),
        organization=col("organization","organizations","developers","developer_organizations","developer","professional_organizations","author_organizations","responsible_organizations"),
        approval=col("npc_approved","approval_status","approved"),
        age=col("age_group","age","target_age_group","age_category","age_groups","age_categories"),
        source_url=col("source_url","pdf_url","download_url","url","file_url","document_url"))
    return rows,mapping,digest,keys

@lru_cache(maxsize=1)
def load():
    raw,final=get(CSV)
    return parse(raw),final

def select(selected,rows,mapping):
    q=selected["code"]
    family=selected["family_code"]
    result=[]
    for row in rows:
        def field(name):
            key=mapping.get(name)
            return (row.get(key) or "").strip() if key else ""
        identity=field("identity")
        title=field("title")
        if not re.fullmatch(r"\d+_\d+",identity) or not title: continue
        codes=sorted(set(c for k in mapping["codes"] for c in ICD.findall(str(row.get(k) or "").upper())))
        if q in codes:
            basis="exact_code"
        elif family in codes:
            basis="family_code_subtype_not_established"
        elif q==family and any(c.split(".")[0]==family for c in codes):
            basis="subtype_document_not_whole_family"
        else:
            # Archived metadata often has no code. Title-only candidates never attest subtype.
            name=selected.get("family_name_ru")
            if codes or not name or len(norm(name))<4 or norm(name) not in norm(title):
                continue
            basis="title_only_code_not_verified"
        url=field("source_url")
        if not official(url):
            url="https://apicr.minzdrav.gov.ru/API.ashx?op=GetClinrecPdf&id="+identity
        status=field("status")
        # Preserve exact snapshot metadata; no inference of current status.
        families=sorted(set(c.split(".")[0] for c in codes))
        result.append(dict(id="RU:CR:"+identity,country="RU",title=title,organization=field("organization") or None,
            edition=identity.split("_")[1],publication_date=field("publication") or None,language="ru",
            url=url,catalog_status=status or None,catalog_approval=field("approval") or None,catalog_date=SNAPSHOT,age_scope=field("age") or None,
            matched_codes=codes,matched_code_families=families,match_basis=basis,scope="Dated metadata candidate; current official edition and therapy not verified",
            access="dated_metadata_candidate",status="needs_manual_review",coverage="partial",
            locator=dict(dataset_doi="10.17632/jcpbp85rph.1",code_version=identity)))
    def sort_key(doc):
        raw=norm(doc.get("catalog_status"))
        active=raw in {"active","actual","current","действующий","действует","актуальные","актуальный","активный"}
        rank={"exact_code":3,"family_code_subtype_not_established":2,"subtype_document_not_whole_family":1,"title_only_code_not_verified":0}
        family_name=norm(selected.get("family_name_ru"))
        name_match=bool(family_name and family_name in norm(doc["title"]))
        return (rank[doc["match_basis"]],active,name_match,int(doc["edition"]))
    return sorted(result,key=sort_key,reverse=True)

def pdf_check(doc):
    try:
        raw,final=get(doc["url"],limit=25_000_000)
        if not official(final) or not raw.startswith(b"%PDF-"):
            raise ValueError("Not a PDF from official host")
        access=dict(status="found_pdf",sha256=hashlib.sha256(raw).hexdigest(),size=len(raw),final_url=final,
                    checked_at=datetime.now(timezone.utc).isoformat(),
                    warning="Currentness not verified")
        from radar.ru_guideline_extract import extract_pdf
        try:
            evidence,receipt=extract_pdf(doc,raw,final)
        except (ImportError,OSError,ValueError) as exc:
            evidence,receipt=[],dict(status="needs_manual_review",reason=str(exc))
        return dict(access,extraction=receipt,evidence=evidence)
    except (OSError,ValueError) as exc:
        return dict(status="source_unavailable",reason=str(exc),checked_at=datetime.now(timezone.utc).isoformat())

def discover_ru(selected,*,loader=load,check=pdf_check):
    receipt=dict(source="Soshnikov, Russian Clinical Practice Guidelines metadata, v1",url=DATASET,
                 doi="10.17632/jcpbp85rph.1",license="CC BY 4.0",snapshot_date=SNAPSHOT,
                 checked_at=datetime.now(timezone.utc).isoformat())
    evidence=[]
    candidates=[]
    modalities=[]
    related=[]
    try:
        (rows,mapping,digest,keys),final=loader()
        docs=select(selected,rows,mapping)
        receipt.update(status="found" if docs else "no_matches",sha256=digest,total=len(rows),catalog_description_count=1235,coverage_gap="Published description: 1235; hash-verified CSV: 1233. Two unavailable records are reported by publisher; exact missing identities not established.",matched=len(docs),schema=keys)
        # First check distinct guideline series/cohorts, then historical versions.
        checked=[]
        series=set()
        for doc in docs:
            series_id=doc["locator"]["code_version"].split("_")[0]
            if series_id not in series:
                checked.append(doc); series.add(series_id)
            if len(checked)==2: break
        if len(checked)<2:
            checked.extend([doc for doc in docs if doc not in checked][:2-len(checked)])
        for doc in checked:
            checked_pdf=check(doc)
            extracted=checked_pdf.pop("evidence",[])
            # A multi-family document remains document-level evidence unless the
            # actual directive contains one explicit exact cohort code, with
            # checked PDF identity and matching source anchors. Never infer
            # clinical eligibility from this document-local scope.
            # A document with several codes in one family has the same
            # ambiguity for an individual requested code as a multi-family one.
            # A title-only/subtype-only match is also not an exact code.
            document_codes=set(doc.get("matched_codes") or [])
            if len(document_codes)!=1 or selected["code"] not in document_codes:
                from radar.ru_directive_scope import matches_query
                scoped=[]
                for x in extracted:
                    if matches_query(x,doc,selected,checked_pdf.get("extraction",{})):
                        scope_status=x["directive_scope"]["status"]
                        x.update(document_scope="multi_family_explicit_cohort_code_machine_review_required"
                                 if len(doc.get("matched_code_families",[]))>1 and scope_status=="explicit_cohort_code"
                                 else "explicit_cohort_reference_name_machine_review_required"
                                 if scope_status=="explicit_cohort_reference_name"
                                 else "explicit_cohort_code_machine_review_required",
                                 document_code_families=doc["matched_code_families"],
                                 query_scope_code=selected["code"],
                                 clinical_applicability_verified=False,
                                 consumer_drug_projection_allowed=False,redistribution_allowed=False)
                        scoped.append(x)
                        continue
                    x.update(document_polarity=x.get("polarity"),polarity=None,
                             document_timing=x.get("timing"),timing=dict(status="needs_manual_review",edition=doc["edition"],exact_date=None,precision=None,interval=None),
                             document_scope="multi_family_document_query_applicability_unverified" if len(doc.get("matched_code_families",[]))>1 else "non_exact_document_code_scope_unverified",
                             document_code_families=doc["matched_code_families"],
                             source_status="needs_manual_review",review_status="needs_manual_review",
                             consumer_drug_projection_allowed=False,redistribution_allowed=False)
                    related.append(x)
                checked_pdf["directive_scope_routing"]={"matched_query_code":len(scoped),
                    "document_only":len(extracted)-len(scoped),"requested_code":selected["code"],
                    "clinical_applicability_verified":False}
                extracted=scoped
            # Even a single-code document cannot override explicit conflicting
            # cohort evidence. Keep existing unscoped single-exact-code behavior.
            accepted=[]
            for x in extracted:
                scope=x.get("directive_scope") or {}
                heading_name=scope.get("heading_name_evidence") or {}
                scoped_codes=[*scope.get("statement_codes",[]),*scope.get("section_codes",[]),*heading_name.get("codes",[])]
                if scope.get("status")=="ambiguous" or (scope.get("cohort_code") and scope["cohort_code"]!=selected["code"]) or any(c!=selected["code"] for c in scoped_codes):
                    x.update(document_polarity=x.get("polarity"),polarity=None,
                             document_timing=x.get("timing"),timing=dict(status="needs_manual_review",edition=doc["edition"],exact_date=None,precision=None,interval=None),
                             document_scope="directive_scope_conflict",document_code_families=doc["matched_code_families"],
                             source_status="needs_manual_review",review_status="needs_manual_review",
                             consumer_drug_projection_allowed=False,redistribution_allowed=False)
                    related.append(x)
                else:
                    accepted.append(x)
            extracted=accepted
            usable=[x for x in extracted if x.get("evidence_status") in ("machine_extracted_directive","machine_extracted_class")]
            methods=[x for x in extracted if x.get("evidence_status")=="machine_extracted_modality"]
            evidence.extend(usable)
            modalities.extend(methods)
            candidates.extend(x for x in extracted if x.get("evidence_status") in ("incomplete_combination_candidate","unclassified_treatment_candidate","modality_context_candidate","class_context_candidate"))
            doc["official_pdf_check"]=checked_pdf
            if usable or methods:
                doc.update(access="official_pdf_text_checked",status="found",scope="Machine-extracted directives; currentness and clinical review not verified")
        status="found" if evidence or modalities else "needs_manual_review" if docs else "not_found_in_checked_search"
    except (OSError,ValueError,csv.Error) as exc:
        docs=[]
        evidence=[]
        candidates=[]
        modalities=[]
        related=[]
        receipt.update(status="source_unavailable",reason=str(exc))
        status="source_unavailable"
    return dict(country="RU",status=status,coverage="partial" if docs else "none",documents=docs,recommendations=[],
                guideline_evidence=evidence,guideline_candidates=candidates,modality_evidence=modalities,related_document_evidence=related,therapy_evidence=[],discovery=dict(status=status,sources=[receipt],
                requested_code=selected["code"],search_family_code=selected["family_code"],
                scope="Dated metadata and explicit graded directives from bounded official PDF text; no currentness claim"),
                gap_reason="Machine-extracted Russian directives require clinical review." if evidence or modalities else "Russian official documents need full text review." if docs else "No verified Russian guideline found in checked metadata.")

def title_candidates(query,*,loader=load):
    """Exact catalog title with explicit ICD codes; group only when family is
    uniquely identified, otherwise expose all candidate families. No fuzzy alias."""
    (rows,mapping,digest,keys),_ = loader()
    result={}
    for row in rows:
        title=str(row.get(mapping["title"]) or "").strip()
        if norm(title)!=norm(query): continue
        identity=str(row.get(mapping["identity"]) or "").strip()
        if not re.fullmatch(r"\d+_\d+",identity): continue
        codes=sorted(set(c for k in mapping["codes"] for c in ICD.findall(str(row.get(k) or "").upper())))
        for family in sorted(set(c.split(".")[0] for c in codes)):
            result.setdefault(family,[]).append(dict(title=title,code_version=identity,matched_codes=codes,
                catalog_sha256=digest,snapshot_date=SNAPSHOT,source_url=DATASET,
                scope="Exact document title, ICD family only; not subtype-specific synonym"))
    return result

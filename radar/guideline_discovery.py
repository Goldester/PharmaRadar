"""Conservative extraction of explicit named treatment statements from primary US guidelines.

No diagnosis/drug/document fixtures in production. Full text is optional, never bypass access.
Automated extraction is not clinical validation; label evidence remains separate.
"""
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

EPMC="https://www.ebi.ac.uk/europepmc/webservices/rest/"
RX="https://rxnav.nlm.nih.gov/REST/allconcepts.json?tty=IN+PIN"
RXVER="https://rxnav.nlm.nih.gov/REST/version.json"
ORG=re.compile(r"(?<![\w-])(?:American (?:College|Academy|Association|Society|Thoracic Society|Diabetes Association)(?: of [A-Za-z &-]+)?|National Asthma Education and Prevention Program|National Heart, Lung, and Blood Institute|U\.S\. Preventive Services Task Force|Infectious Diseases Society of America|American Heart Association|American Diabetes Association)(?: Professional Practice Committee)?",re.I)
GUIDE=re.compile(r"\b(?:guidelines?|recommendations?|standards of care|practice advisory)\b",re.I)
SECONDARY=re.compile(r"\b(?:commentary|editorial|systematic review|key points|perspective|summary of revisions|comparison of guidelines|survey|challenges? implementing|response to|practical clarifications|summary for patients|implications of)\b",re.I)
COMPARISON=re.compile(r"\b(?:rather than|as opposed to|instead of|compared (?:with|to)|versus|vs\.?|over)\b",re.I)
NEG=re.compile(r"\b(?:not|never|avoid|against|contraindicat\w+|discontinue|withdraw|stop)\b",re.I)
NONTHERAPY=re.compile(r"\b(?:screen(?:ing)?|monitor(?:ing)?|measure(?:ment)?|test(?:ing)?|diagnos\w+|vaccinat\w+|counsel\w+|educat\w+|adverse effects|side effects|toxicity|safety)\b",re.I)

def plain(node):
    return " ".join("".join(node.itertext()).split())

def norm(s):
    return " ".join(re.sub(r"<[^>]+>"," ",str(s or "")).split())

def has(s,phrases):
    return any(re.search(r"(?<!\w)"+re.escape(p)+r"(?!\w)",s,re.I) for p in phrases if p)

def search_terms(name):
    terms=[name," ".join(re.sub(r"\bmellitus\b","",name,flags=re.I).split())]
    # General removal of numeric type modifiers is for document retrieval only.
    broad=re.sub(r"\btype\s+\d+\s*","",terms[-1],flags=re.I).strip()
    if broad and broad not in terms: terms.append(broad)
    return list(dict.fromkeys(terms))

def get_xml(pmc):
    if not re.fullmatch(r"PMC\d+",pmc): raise ValueError("Invalid PMCID")
    urls=(EPMC+pmc+"/fullTextXML",
          "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?"+urlencode(dict(db="pmc",id=pmc[3:],retmode="xml",tool="PharmaRadar")))
    errors=[]
    for url in urls:
        try:
            with urlopen(Request(url,headers={"User-Agent":"PharmaRadar/1.0 evidence discovery"}),timeout=10) as response:
                raw=response.read(8_000_001)
            if len(raw)>8_000_000: raise ValueError("XML exceeds limit")
            parsed=ET.fromstring(raw)
            article=parsed if parsed.tag=="article" else parsed.find("./article")
            if article is None or article.find("./body") is None: raise ValueError("No public article body")
            return raw,hashlib.sha256(raw).hexdigest(),url
        except (OSError,ValueError,ET.ParseError) as exc:
            errors.append(urlsplit_name(url)+": "+str(exc))
    raise OSError("; ".join(errors))

def urlsplit_name(url):
    from urllib.parse import urlsplit
    return urlsplit(url).hostname

def rx_names(data):
    rows=data.get("minConceptGroup",{}).get("minConcept",[])
    names={}
    for item in rows:
        if item.get("tty") in ("IN","PIN") and re.fullmatch(r"\d+",str(item.get("rxcui",""))):
            name=item.get("name","").strip()
            if len(name)>=4 and re.fullmatch(r"[A-Za-z][A-Za-z0-9 ()',/-]*",name):
                names.setdefault(name.casefold(),[]).append(dict(name=name,rxcui=str(item["rxcui"]),tty=item["tty"]))
    if len(names)<1000: raise ValueError("Incomplete RxNorm ingredient vocabulary")
    return names

def matches(s,lexicon):
    # longest non-overlapping literal RxNorm ingredient spans, no fuzzy guesses
    found=[]
    # Candidate ngrams start/end at word boundaries; preserve internal punctuation.
    words=list(re.finditer(r"\b[\w]+\b",s))
    spans=[]
    for i,w in enumerate(words):
        for j in range(i,min(i+7,len(words))):
            start,end=w.start(),words[j].end()
            raw=s[start:end]
            hits=lexicon.get(raw.casefold())
            if hits and len(hits)==1:
                spans.append((start,end,hits[0],raw))
    for start,end,hit,raw in sorted(spans,key=lambda a:(a[0],-(a[1]-a[0]))):
        if not found or start>=found[-1][1]:
            found.append((start,end,hit,raw))
    return found

def action(sentence):
    """Return the recommendation's action span, excluding comparison arm.
    Only explicit affirmative treatment recommendations; ambiguous or negative remain candidates.
    """
    s=sentence.strip()
    # Guideline panel active voice, or an explicit passive treatment directive.
    active=re.search(r"\b(?:we|(?:the )?(?:expert )?(?:panel|committee|guideline(?: development group)?|task force|authors))\s+(?:strongly\s+|conditionally\s+)?(?:recommend|suggest)s?\s+(.+)",s,re.I)
    if active:
        target=active[1]
        if re.match(r"(?:that\s+)?(?:clinicians|physicians|providers|health care professionals)\s+",target,re.I):
            target=re.sub(r"^(?:that\s+)?(?:clinicians|physicians|providers|health care professionals)\s+(?:should\s+)?(?:offer|use|prescribe|consider|initiate|administer)\s+","",target,flags=re.I)
            if target==active[1]: return None
    else:
        clinician=re.search(r"\b(?:clinicians|physicians|providers|health care professionals)\s+should\s+(?:offer|use|prescribe|consider|initiate|administer)\s+(.+)",s,re.I)
        imperative=re.search(r"^(?:recommendation\s+)?\d+(?:\.\d+)*[a-z]?[.):]?\s+(?:in [^,]+,\s+|for [^,]+,\s+)?(?:consider|use|offer|initiate|administer)\s+(.+)",s,re.I)
        if clinician or imperative:
            target=(clinician or imperative)[1]
            if NEG.search(s): return None
            target=COMPARISON.split(target,maxsplit=1)[0]
            target=re.split(r"\b(?:in (?:patients|people|adults|children|individuals|persons)|(?:for|to) (?:patients|people|adults|children|individuals|persons)|who (?:have|are|receive|use|take)|when|if|because|to (?:reduce|prevent|treat|improve|maintain|avoid|achieve))\b",target,maxsplit=1,flags=re.I)[0]
            if not target or NONTHERAPY.search(target) or len(target.split())>50: return None
            return exclude_background(target)
        passive=re.search(r"\b(?:is|are|should be)\s+(?:strongly\s+|conditionally\s+)?(?:recommended|considered|used|offered)\b",s,re.I)
        if passive:
            target=s[:passive.start()]
            # Ignore passive statements with long multi-clause preceding context.
            if "," in target:
                target=target.rsplit(",",1)[-1].strip()
        elif re.match(r"^(?:\d+(?:\.\d+)*[a-z]?[.)]?\s+)?(?:consider|use|offer|initiate|administer)\s+",s,re.I):
            target=re.sub(r"^(?:\d+(?:\.\d+)*[a-z]?[.)]?\s+)?(?:consider|use|offer|initiate|administer)\s+","",s,flags=re.I)
        else: return None
    if NEG.search(s): return None
    target=COMPARISON.split(target,maxsplit=1)[0].strip()
    # Restrict drug target to initial clause, never an adjunct already used or condition.
    target=re.split(r"\b(?:in (?:patients|people|adults|children|individuals|persons)|(?:for|to) (?:patients|people|adults|children|individuals|persons)|who (?:have|are|receive|use|take)|when|if|because|to (?:reduce|prevent|treat|improve|maintain|avoid|achieve))\b",target,maxsplit=1,flags=re.I)[0]
    if not target or NONTHERAPY.search(target) or len(target.split())>50: return None
    return exclude_background(target)

def exclude_background(target):
    target=re.split(r"\b(?:in addition to|on top of|added to|as add-on to)\b",target,maxsplit=1,flags=re.I)[0]
    if re.match(r"(?:adding|add|addition of)\b",target,re.I):
        target=re.split(r"\bto\b",target,maxsplit=1,flags=re.I)[0]
    return target.strip()

def cohort_explicit(s):
    return bool(re.search(r"\b(?:patients?|people|adults?|children|adolescents?|individuals?|persons?|women|men|aged|age[sd]?|pediatric|pregnan\w+)\b",s,re.I))

def extract(sentence,context,phrases,lexicon):
    # Family disease must be explicit in sentence or actual document/section title.
    if not has(sentence+" "+context,phrases) or not cohort_explicit(sentence): return None
    target=action(sentence)
    if not target: return None
    hits=matches(target,lexicon)
    if not hits: return None
    # A drug in a preexisting treatment clause cannot be taken as a new recommendation.
    # Keep full named regimen and original scope, never split combination into monotherapy.
    drugs=[{**h[2],"literal":h[3]} for h in hits]
    return dict(target=target,drug_mentions=drugs,statement=sentence)

def primary(item):
    title=norm(item.get("title"))
    author=norm(item.get("authorString"))
    org=ORG.search(author) or ORG.search(title)
    if not org and "standards of care" in title.lower():
        # Candidate only until full-text collective author confirms identity.
        org=ORG.search(norm(item.get("abstractText"))[:280])
    if not org or not GUIDE.search(title) or SECONDARY.search(title): return None
    return org[0].strip()

def paragraphs(root):
    body=root.find(".//body")
    if body is None: return
    def walk(sec,parents):
        title=sec.find("title")
        path=parents+([plain(title)] if title is not None else [])
        for child in sec:
            if child.tag=="sec":
                yield from walk(child,path)
            elif child.tag in ("p","list","table-wrap"):
                # Only recommendation sections or explicit recommendation-marked
                # paragraphs (including formal numbered lists/tables).
                heading=" / ".join(path)
                if re.search(r"\b(?:recommendations?|guidance)\b",heading,re.I):
                    nodes=[child] if child.tag=="p" else list(child.iter("p"))+list(child.iter("td"))
                elif child.tag=="p" and (re.match(r"^(?:recommendation\s+)?\d+(?:\.\d+)*[a-z]?[.)]?\s+",plain(child),re.I) or re.match(r"^(?:in |for )?.{0,160}\b(?:we|the expert panel)\s+(?:recommend|suggest)",plain(child),re.I)):
                    nodes=[child]
                else: nodes=[]
                for node in nodes:
                    yield heading, node.get("id") or child.get("id") or sec.get("id"),plain(node)
    yield from walk(body,[])

def display_fields(sentence,target,mentions,license_url):
    # Conservative consumer-facing text policy: public accessibility is not
    # blanket commercial reuse permission. Retain source URL/hash for review.
    allowed=bool(re.fullmatch(r"https?://creativecommons\.org/(?:licenses/by/4\.0|publicdomain/zero/1\.0)/?",license_url or "",re.I))
    excerpt=" ".join(sentence.split()[:24]) if allowed else None
    age=re.search(r"\b(?:aged|ages?)\s+(\d+\s+(?:years?|months?)\s+(?:and older|or older|and above|or above))\b",sentence,re.I)
    severity=re.search(r"\b(?:mild|moderate|severe)(?:\s+to\s+(?:mild|moderate|severe))?(?:\s+persistent)?\b",sentence,re.I)
    compounds=[m.group() for m in re.finditer(r"\b[A-Z]{2,10}[-/][a-zA-Z][a-zA-Z0-9-]*\b",target) if any(x["literal"].casefold() in m.group().casefold() for x in mentions)]
    return dict(fragment=excerpt,fragment_truncated=bool(allowed and len(sentence.split())>24),
        fragment_status="short_excerpt_attribution_required" if allowed else "link_only_reuse_not_cleared",
        regimen_mentions=compounds,cohort=dict(age=age[1] if age else None,severity=severity[0] if severity else None,
        stage=None,biomarker=None,prior_therapy=None,other=excerpt))

def discover_guidelines(selected,loader,xml_loader=get_xml,*,checked_xml_loader=None):
    phrases=search_terms(selected["family_name_en"])
    titleq="("+" OR ".join('TITLE:"'+p.replace('"','')+'"' for p in phrases)+")"
    common=titleq+' AND (TITLE:guideline* OR TITLE:recommendation* OR TITLE:"standards of care" OR TITLE:"practice advisory")'
    # Separate treatment-focused public full text from body/author-specific discovery.
    queries=[
        common+' AND (TITLE:management OR TITLE:treatment OR TITLE:therap* OR TITLE:pharmacolog* OR TITLE:drug*) AND IN_PMC:y',
        common+' AND (TITLE:American OR AUTH:American OR TITLE:National OR AUTH:National OR TITLE:"United States")'
    ]
    items_by_id={}
    receipts=[]
    for q in queries:
        url=EPMC+"search?"+urlencode(dict(query=q,format="json",resultType="core",pageSize=80))
        receipt=dict(source="Europe PMC primary guideline search",query_url=url,checked_at=datetime.now(timezone.utc).isoformat())
        try:
            data,sha=loader(url)
            items=data.get("resultList",{}).get("result",[])
            receipt.update(status="found" if items else "no_matches",sha256=sha,total=data.get("hitCount"),checked=len(items))
            for item in items:
                if item.get("pmid"): items_by_id[str(item["pmid"])]=item
        except (OSError,ValueError) as exc:
            receipt.update(status="source_unavailable",reason=str(exc))
        receipts.append(receipt)
    candidates=[]
    for item in items_by_id.values():
        org=primary(item)
        if org and has(norm(item.get("title")),phrases):
            candidates.append((item,org))
    if not candidates:
        return [],[],receipts+[dict(source="primary US title/author filter",status="no_matches" if items_by_id else "source_unavailable" if any(x["status"]=="source_unavailable" for x in receipts) else "no_matches")]
    receipt=dict(source="primary US guideline extraction",status="needs_manual_review",
                  reason="Primary candidates require source and clinical review.",
                  primary_candidates=len(candidates))
    receipts.append(receipt)
    # RxNorm vocabulary is independent of indication and label hits.
    try:
        raw,sha=loader(RX)
        lexicon=rx_names(raw)
        ver,vsha=loader(RXVER)
        receipts.append(dict(source="RxNorm ingredient vocabulary",status="found",query_url=RX,sha256=sha,version=ver.get("version"),version_sha256=vsha,count=len(lexicon)))
    except (OSError,ValueError) as exc:
        lexicon={}
        receipts.append(dict(source="RxNorm ingredient vocabulary",status="source_unavailable",query_url=RX,reason=str(exc)))
    docs,rows=[],[]
    # Prefer public full-text candidates and newer editions; bounded at eight requests.
    def priority(pair):
        item,org=pair
        title=norm(item.get("title"))
        # Relevance first: treatment chapters before incidental standards chapters.
        drug_focus=bool(re.search(r"\b(?:pharmacolog\w*|drug therap\w*|disease.modifying|biologic\w*)\b",title,re.I))
        therapy_focus=bool(re.search(r"\b(?:management|treatment|therap\w*)\b",title,re.I))
        return (drug_focus,therapy_focus,bool(item.get("pmcid")),has(title,terms_for_scope(selected)),str(item.get("pubYear","")))
    candidates.sort(key=priority,reverse=True)
    for item,org in candidates[:8]:
        pmid=str(item["pmid"]); pmc=item.get("pmcid")
        title=norm(item["title"])
        year=str(item.get("pubYear") or "") or None
        doc=dict(id="US:PMID:"+pmid,country="US",organization=org,title=title,edition=year,
                 publication_date=item.get("firstPublicationDate"),url="https://pubmed.ncbi.nlm.nih.gov/"+pmid+"/",language="en",
                 access="publisher_abstract_index",scope="primary guideline candidate",status="needs_manual_review",coverage="partial",
                 pmcid=pmc,full_text_status="not_available",license=None)
        docs.append(doc)
        if not pmc or not lexicon: continue
        try:
            raw,sha,xmlurl=checked_xml_loader(pmc,pmid) if checked_xml_loader is not None else xml_loader(pmc)
            if checked_xml_loader is not None:
                from .oa_guideline_rights import checked_article
                root,approved=checked_article(raw,pmid)
            else:
                root=ET.fromstring(raw)
                if root.tag!="article": root=root.find("./article")
            if root is None or root.find("./body") is None: raise ValueError("No article body")
            ids={n.get("pub-id-type"):plain(n) for n in root.findall(".//front//article-id")}
            if ids.get("pmid")!=pmid and ids.get("pmc") not in (pmc,pmc[3:]) and ids.get("pmcid") not in (pmc,pmc[3:]):
                raise ValueError("Full text identity not matched")
            actual_title=plain(root.find(".//front//article-title")) if root.find(".//front//article-title") is not None else ""
            if not has(actual_title,phrases) or not GUIDE.search(actual_title) or SECONDARY.search(actual_title):
                raise ValueError("Full text title not primary disease guideline")
            # Organization attestation in title or collective author, not affiliation.
            auth=" ".join(plain(n) for n in root.findall(".//front//contrib-group//collab"))
            verified_org=ORG.search(actual_title) or ORG.search(auth) or ORG.search(norm(item.get("authorString")))
            if not verified_org: raise ValueError("Primary organization not attested in title/author")
            doc["organization"]=verified_org[0]
            license_node=root.find(".//front//permissions/license")
            lic=plain(license_node) if license_node is not None else ""
            href=license_node.get("{http://www.w3.org/1999/xlink}href","") if license_node is not None else ""
            doc.update(full_text_status="found",full_text_url=xmlurl,full_text_sha256=sha,license=approved if checked_xml_loader is not None else href or lic[:250] or None,access="public_full_text_xml",license_review_required=checked_xml_loader is None)
            # No verbatim redistribution beyond short evidence from any publication;
            # the complete statement is retrieved locally by locator/hash.
            seen=set()
            for number,(heading,section_id,p) in enumerate(paragraphs(root),1):
                for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])",p):
                    if len(sentence.split())>120: continue
                    hit=extract(sentence,actual_title+" "+heading,terms_for_scope(selected),lexicon)
                    if not hit: continue
                    sig=(heading,sentence)
                    if sig in seen: continue
                    seen.add(sig)
                    mentions=hit["drug_mentions"]
                    # Full paragraph isn't redistributed: short literal span + source hash/locator.
                    # Capture the explicit cohort via a short source excerpt only when unambiguous;
                    # rest remains at the document. Machine extracted, clinical review required.
                    display=display_fields(sentence,hit["target"],mentions,href or lic)
                    rows.append(dict(doc_id=doc["id"],kind="regimen",inns=[],drug_mentions=mentions,
                        original=" / ".join(x["literal"] for x in mentions),class_id=None,route=None,form=None,
                        **display,
                        line=None,polarity="positive",strength=None,statement="Explicit named treatment directive; verify full regimen and cohort in source.",
                        section=heading or "Body",
                        locator=dict(section_id=section_id,recommendation_block=number,sentence_sha256=hashlib.sha256(sentence.encode()).hexdigest()),
                        source_url="https://europepmc.org/articles/"+pmc+("#"+section_id if section_id else ""),
                        review_status="machine_extracted_needs_clinical_review",source_status="found",registration=None,actual_use=None,
                        timing=dict(status="already_recommended_in_edition",edition=year,exact_date=None,precision=None,interval=None,evidence_doc_ids=[doc["id"]]),
                        subtype_applicability="not_established",complete_regimen_verified=False))
                    if len(seen)>=12: break
                if len(seen)>=12: break
            if seen: doc.update(status="found",scope="explicit treatment directives extracted; clinical review required")
        except (OSError,ValueError,ET.ParseError) as exc:
            doc.update(full_text_status="source_unavailable" if isinstance(exc,OSError) else "needs_manual_review",full_text_error=str(exc))
    receipt.update(primary_candidates=len(candidates),checked_candidates=len(docs),status="found" if rows else "needs_manual_review")
    return docs,rows,receipts

def terms_for_scope(selected):
    # No broader diabetes-only match in the actual treatment evidence.
    name=selected["family_name_en"]
    return list(dict.fromkeys([name," ".join(re.sub(r"\bmellitus\b","",name,flags=re.I).split())]))

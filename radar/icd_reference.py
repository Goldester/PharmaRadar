"""Independent WHO ICD-10 2019 reference and Russian NSI 2.27 mirror."""
import csv
import hashlib
import io
import os
from functools import lru_cache
from pathlib import Path
import re
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
import zipfile

WHO="https://icdcdn.who.int/icd10/claml/icd102019en.xml.zip"
RU="https://raw.githubusercontent.com/ak4nv/mkb10/a11e17030f3f2ced3a575232f1e4ca9689cc9ad5/resources/1.2.643.5.1.13.13.11.1005_2.27.csv"
CACHE=Path(os.environ.get("PHARMARADAR_ICD_CACHE",".radar/icd-reference"))
CODE=re.compile(r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?")

def key(s):
    text = str(s).casefold().replace("ё", "е").replace("’", "'")
    # Common English disease names use possessive eponyms (Parkinson's, Crohn's).
    # Normalize those to the ICD preferred-label form without the apostrophe-s token.
    text = re.sub(r"(?<=\w)'s\b", "", text)
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def download(url,limit=20_000_000):
    with urlopen(Request(url,headers={"User-Agent":"PharmaRadar/1.0 source discovery"}),timeout=20) as f:
        raw=f.read(limit+1)
    if len(raw)>limit: raise ValueError("Reference exceeds size limit")
    return raw

def parse_who(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        members=[m for m in z.infolist() if m.filename.lower().endswith(".xml")]
        if len(members)!=1 or members[0].file_size>80_000_000: raise ValueError("Unexpected WHO archive")
        root=ET.fromstring(z.read(members[0]))
    result={}
    for cls in root.findall(".//Class"):
        code=cls.get("code","")
        labels=[" ".join(" ".join(n.itertext()).split()) for n in cls.findall("./Rubric[@kind='preferred']/Label")]
        if CODE.fullmatch(code) and labels: result[code]=labels[0]
    if len(result)<10000: raise ValueError("WHO reference incomplete")
    return result

def parse_ru(raw):
    if hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()!="0f15ca440d1555e6ea630d6ac5916d898d7d162b":
        raise ValueError("Pinned NSI blob mismatch")
    data={}
    reader=csv.reader(io.StringIO(raw.decode("utf-8-sig")),delimiter=";")
    next(reader)
    for row in reader:
        _,_,code,name,_,_,active,_=row
        if CODE.fullmatch(code) and active.lower() in ("1","true","t","да"):
            data.setdefault(code,[]).append(name)
    if len(data)<10000: raise ValueError("NSI reference incomplete")
    return data

def cached(name,url,parser):
    CACHE.mkdir(parents=True,exist_ok=True)
    path=CACHE/name
    raw=path.read_bytes() if path.exists() else download(url)
    parsed=parser(raw)
    if not path.exists():
        import tempfile
        with tempfile.NamedTemporaryFile(dir=CACHE,delete=False) as f:
            f.write(raw)
            temp=Path(f.name)
        temp.replace(path)
    return parsed,dict(url=url,sha256=hashlib.sha256(raw).hexdigest())

@lru_cache(maxsize=1)
def load():
    en,who=cached("who2019.zip",WHO,parse_who)
    try:
        ru,rus=cached("nsi227.csv",RU,parse_ru)
        rus.update(version="2.27",status="found",provenance="pinned third-party copy of Russian NSI, not current official download")
    except (OSError,ValueError) as exc:
        ru={}
        rus=dict(url=RU,version="2.27",status="source_unavailable",reason=str(exc))
    return en,ru,dict(who=dict(who,version="2019 including COVID updates"),ru=rus)

def resolve(query,*,reference=None,selection=None,catalog_loader=None):
    en,ru,sources=reference if reference is not None else load()
    q=key(query)
    raw=re.sub(r"^(?:icd[- ]?10|мкб[- ]?10)[: ]+","",query.strip(),flags=re.I).upper()
    exact=True
    if CODE.fullmatch(raw):
        matches=[raw] if raw in en or (raw in ru and raw.split(".")[0] in en) else []
    else:
        # Prefer an exact preferred-label/alias match over descendant ICD
        # subcategories whose labels merely contain the same disease phrase.
        # E.g. "Crohn's disease" is the exact family label K50, even though
        # K50.0/K50.1/K50.9 have more specific labels containing that phrase.
        exact_matches = [
            c for c in set(en) | set(ru)
            if c in en and (
                q == key(en[c])
                or q == key(re.sub(r"\s*\[[^]]+\]\s*", "", en[c]))
                or q == key(re.sub(r"\bmellitus\b", "", en[c], flags=re.I))
            ) or any(q == key(r) for r in ru.get(c, []))
        ]
        if exact_matches:
            matches = exact_matches
        else:
            exact = False
            matches = [
                c for c in set(en) | set(ru)
                if c in en and (
                    q in key(en[c])
                    or q in key(re.sub(r"\bmellitus\b", "", en[c], flags=re.I))
                ) or any(q in key(r) for r in ru.get(c, []))
            ]
            if not matches and len(q) >= 4:
                matches = [
                    c for c, n in en.items()
                    if key(n).startswith(q + " ")
                    or any(key(r).startswith(q + " ") for r in ru.get(c, []))
                ]
    catalog_evidence={}
    # Exact source-title aliases, independent of local therapy index.
    # Catalog codes must also exist in the versioned ICD dictionary.
    if not matches and not CODE.fullmatch(raw) and len(q)>=4:
        if catalog_loader is not None:
            try:
                from radar.ru_guideline_discovery import title_candidates
                catalog_evidence=title_candidates(query,loader=catalog_loader)
                matches=[c for c in catalog_evidence if c in en]
                exact=True
            except (OSError,ValueError):
                pass
    candidates=[]
    for c in sorted(set(matches)):
        parent=c.split(".")[0]
        if parent not in en: continue
        candidates.append(dict(id="icd10:"+c,code=c,codes=[c],name_en=en.get(c),name_ru=(ru.get(c) or [None])[0],
            code_reference="WHO ICD-10 2019" if c in en else "Russian NSI 2.27; family verified in WHO 2019",
            family_code=parent,family_name_en=en[parent],family_name_ru=(ru.get(parent) or [None])[0],
            subtype_name_en=en.get(c) if parent!=c else None,subtype_name_ru=(ru.get(c) or [None])[0] if parent!=c else None,
            name_match_basis=("dated_guideline_title" if c in catalog_evidence else
                              "ICD_reference_exact" if exact else "ICD_reference_prefix"),
            name_match_sources=catalog_evidence.get(c,[])))
    chosen=[c for c in candidates if selection in (c["id"],c["code"])] if selection else candidates
    status="resolved" if len(chosen)==1 else "ambiguous" if len(candidates)>1 else "needs_manual_review"
    return dict(input=query,status=status,candidates=candidates[:100],candidate_count=len(candidates),selected=chosen[0] if status=="resolved" else None,
        classification=dict(system="ICD-10",reference_release="2019",input_code=raw if CODE.fullmatch(raw) else None,reference_url=WHO,sources=sources,code_reference=chosen[0]["code_reference"] if status=="resolved" else None),
        scope_warning="Family-level evidence does not establish subtype applicability." if status=="resolved" and "." in chosen[0]["code"] else None)

"""Conservative machine extraction from official Russian guideline PDFs.
No manual disease/drug lists. Grading and named target must co-occur in treatment
chapter. An extracted row is not a clinically reviewed recommendation.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime,timezone
from functools import lru_cache
import hashlib
import io
import json
import re
import unicodedata

# Imports of optional runtime libraries are lazy for the indexed-only CLI.
HEADER=re.compile(r"^\s*(?:[3З]\s*[.]\s*)Лечение\b",re.I)
STOP=re.compile(r"^\s*(?:[4-9]\s*[.]\s*(?:Медицинская|Реабилитация|Профилактика|Организация|Дополнительная|Критерии)|Список литературы|Приложение\s+[А-ЯA-Z])",re.I)
SUB=re.compile(r"^\s*(3(?:\.\d+){1,3})[.\s]+\s*([А-ЯЁA-Z].{2,160})$",re.I)
GRADE=re.compile(r"(?:Уровень\s+убедительности\s+рекомендаций|УУР)\s*[-–—: ]*\(?\s*([ABCАВС])\s*\)?(?:\s*\(?\s*[,;]?\s*(?:уровень\s+достоверности\s+доказательств|УДД)\s*[-–—: ]*\(?\s*([1-5])\s*\)?)?",re.I)
REC=re.compile(r"(?im)(?:^|\n)\s*[•●▪·*–—-]?\s*(?P<start>(?:не\s+)?рекоменду(?:ется|ются|ем)\b|(?:всем\s+)?(?:пациентам|детям|взрослым|больным|подросткам|женщинам)\b[^\n]{0,220}?\b(?:не\s+)?рекоменду(?:ется|ются|ем)\b)")
COMMENT=re.compile(r"\b(?:комментар(?:ий|ии|иев)|обоснование|примечание)\s*:",re.I)
NEG=re.compile(r"\b(?:не\s+рекоменду\w+|не\s+следует|противопоказан\w+|не\s+показан\w+|воздержаться|избегать|отменить|прекратить)\b",re.I)
THERAPY=re.compile(r"\b(?:назнач\w+|примен\w+|использ\w+|лечен\w+|терапи\w+|ингаляц\w+|введен\w+|при[её]м\w+|перевод\w+|начат\w+|добав\w+|рассмотр\w+)\b",re.I)
NONTHERAPY=re.compile(r"\b(?:мониторинг\w*|контролировать|измер\w+|определ\w+|исследован\w+|обследован\w+|скрининг\w*|анализ\w*|диагност\w+|тестирован\w+|вакцинац\w+|вакциниров\w+|оценк\w+)\b",re.I)
BACKGROUND=re.compile(r"\b(?:после|на\s+фоне|в\s+дополнение\s+к|при\s+(?:неэффективности|непереносимости|отсутствии\s+эффекта|применении|при[её]ме|лечении)|вместо|по\s+сравнению\s+с|в\s+сравнении\s+с|в\s+отличие\s+от|по\s+отношению\s+к)\b",re.I)
GRADE_MAP={"А":"A","В":"B","С":"C","A":"A","B":"B","C":"C"}
WORD=re.compile(r"[а-яёa-z0-9]+",re.I)

def norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().replace("ё","е").split())

def clean(s):
    # Remove soft hyphens; preserve line breaks for source block anchors.
    return unicodedata.normalize("NFKC",s).replace("\xad","").replace("\u00a0"," ").replace("\x00","")

def match_norm(s):
    s=norm(s)
    s=re.sub(r"(?<=\w)\*{1,3}(?=\s|\+|$|[),.;])","",s)
    return re.sub(r"\s*\+\s*","+",s)

def variants(name):
    canonical=match_norm(name)
    yield canonical,"exact"
    # Restricted single-word Russian noun inflections. No fuzzy OCR correction
    # or automatic decomposition of salts/combination products.
    if re.fullmatch(r"[а-я]{6,}",canonical) and canonical[-1] not in "аеёиоуыэюяьй":
        for end in ("а","у","ом","е","ы","ов","ами","ах"):
            yield canonical+end,"regular_inflection"
    elif re.fullmatch(r"[а-я]{6,}",canonical) and canonical.endswith("а"):
        for end in ("ы","е","у","ой"):
            yield canonical[:-1]+end,"regular_inflection"

def lexicon_from_names(names):
    entries=defaultdict(dict)
    for name,locator in names.items():
        canonical=match_norm(name)
        if len(canonical)<5 or not re.search(r"[а-я]",canonical) or len(canonical.split())>8:
            continue
        # Keep full registry fields. Trade names are not dictionary entries.
        spellings=list(variants(name))
        if "+" in canonical:
            parts=canonical.split("+")
            if 2<=len(parts)<=3 and all(parts):
                from itertools import permutations
                spellings.extend(("+".join(p),"explicit_combination_reordered") for p in permutations(parts) if tuple(parts)!=p)
        for spelling,basis in spellings:
            entries[spelling][canonical]=dict(name_ru=name,basis=basis,registry_locator=locator)
    # Ambiguous inflection collisions do not resolve automatically.
    return {k:next(iter(v.values())) for k,v in entries.items() if len(v)==1}

@lru_cache(maxsize=1)
def grls_lexicon():
    from openpyxl import load_workbook
    from radar.ru_registration import DEFAULT, MANIFEST, PINNED_COLUMNS, find_columns, value_at
    raw=DEFAULT.read_bytes()
    manifest=json.loads(MANIFEST.read_text(encoding="utf-8"))
    source=manifest["sources"][DEFAULT.name]
    digest=hashlib.sha256(raw).hexdigest()
    if digest!=source["sha256"]: raise ValueError("GRLS checksum mismatch")
    snapshot=manifest["retrieved_utc"]
    wb=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
    names={}
    try:
        ws=wb["Действующий"]
        top=[]
        it=enumerate(ws.values,1)
        for _ in range(20):
            entry=next(it,None)
            if entry is None: break
            top.append(entry)
        expected=datetime.fromisoformat(snapshot).strftime("%d.%m.%Y")
        if expected not in (value_at(dict(top).get(3,()),3) or ""):
            raise ValueError("GRLS date marker mismatch")
        cols=find_columns(top)
        if any(cols.get(k,v)!=v for k,v in PINNED_COLUMNS.items()):
            raise ValueError("GRLS known header changed")
        from itertools import chain
        for i,row in chain(top,it):
            name=value_at(row,PINNED_COLUMNS["inn"])
            certificate=value_at(row,PINNED_COLUMNS["certificate"])
            trade=value_at(row,PINNED_COLUMNS["trade_name"])
            if not name or not certificate or not trade or i<4: continue
            names.setdefault(name,dict(sheet=ws.title,row=i,registration_number=certificate))
    finally:
        wb.close()
    lex=lexicon_from_names(names)
    if len(names)<500 or len(lex)<500: raise ValueError("GRLS vocabulary incomplete")
    return lex,dict(source="GRLS",snapshot_date=snapshot,sha256=digest,url=source["url"],archive_url=source.get("archive_url"),
                    unique_full_names=len(names),unambiguous_surface_forms=len(lex),scope="Name identity only; not current registration or indication.")

def matches(target,lex):
    text=match_norm(target)
    words=list(WORD.finditer(text))
    spans=[]
    for i,w in enumerate(words):
        for j in range(i,min(i+8,len(words))):
            start,end=w.start(),words[j].end()
            hit=lex.get(text[start:end])
            if hit:
                spans.append((start,end,hit,text[start:end]))
    selected=[]
    for start,end,hit,literal in sorted(spans,key=lambda x:(x[0],-(x[1]-x[0]))):
        if selected and start<selected[-1][1]: continue
        selected.append((start,end,hit,literal))
    # Reject overlapping combo components and deduplicate canonical spelling.
    seen=set()
    result=[]
    for start,end,hit,literal in selected:
        if norm(hit["name_ru"]) in seen: continue
        seen.add(norm(hit["name_ru"]))
        result.append({**hit,"literal":literal,"matched_span":[start,end]})
    return result

def title_identity(doc,pages):
    """Exact title with whitespace/line-break normalization; no fuzzy disease match."""
    title=norm(doc["title"])
    def compact(s):
        return re.sub(r"[\s\u00ad\-‐‑–]+","",norm(s))
    key=compact(title)
    for i,p in enumerate(pages[:5],1):
        if key and key in compact(p):
            # Require cover markers or co-located title, not table of contents.
            if re.search(r"клиническ\w+\s+рекомендац|кодирован|код\s+по\s+мкб|год\s+утверждения",norm(p),re.I):
                return dict(status="found",basis="normalized_exact_title_on_front_page",pdf_page=i)
    return dict(status="needs_manual_review",reason="Catalog title not confirmed on front pages",
                front_text_lengths=[len(p) for p in pages[:5]])

def edition_fields(pages):
    s=norm(" ".join(pages[:3]))
    approved=re.search(r"г\s*од\s+утверждения\s*[:\-–]?\s*(20\d{2})",s,re.I)
    until=re.search(r"г\s*од\s+окончания\s+действия\s*[:\-–]?\s*(20\d{2})",s,re.I)
    return dict(approval_year=int(approved[1]) if approved else None,
                stated_end_year=int(until[1]) if until else None,
                currentness_verified=False)

# Extensible categories, NOT a whitelist of therapies or diseases. Unclassified
# positive graded directives are retained as candidates rather than discarded.
MODALITIES=(
    ("surgery",r"\b(?:хирургическ\w+|оперативн\w+)\s+(?:лечен\w+|вмешательств\w+)|\b(?:резекци\w+|трансплантаци\w+|эндопротезирован\w+|ампутаци\w+)\b"),
    ("radiotherapy",r"\b(?:лучев\w+\s+терапи\w+|радиотерапи\w+|брахитерапи\w+|облучени\w+)\b"),
    ("rehabilitation",r"\b(?:реабилитаци\w+|лечебн\w+\s+физкультур\w+|физиотерапи\w+|кинезотерапи\w+)\b"),
    ("psychological",r"\b(?:психотерапи\w+|когнитивно[\s-]+поведенческ\w+\s+терапи\w+)\b"),
    ("nutrition_lifestyle",r"\b(?:диетотерапи\w+|диет\w+|физическ\w+\s+активност\w+|лечебн\w+\s+питани\w+|коррекци\w+\s+образа\s+жизни)\b"),
    ("device_procedure",r"\b(?:гемодиализ\w*|диализ\w*|плазмаферез\w*|стентирован\w+|абляци\w+|вентиляци\w+\s+легких|вентиляци\w+\s+лёгких|ортезирован\w+|имплантаци\w+)\b"),
    ("cell_gene",r"\b(?:клеточн\w+\s+терапи\w+|генн\w+\s+терапи\w+|CAR[\s-]*T|трансплантаци\w+\s+гемопоэтическ\w+)\b"),
    ("supportive_palliative",r"\b(?:паллиативн\w+\s+(?:помощ\w+|лечен\w+)|поддерживающ\w+\s+терапи\w+)\b"),
    ("drug_class_or_regimen",r"\b(?:антибактериальн\w+\s+терапи\w+|химиотерапи\w+|иммунотерапи\w+|таргетн\w+\s+терапи\w+|гормональн\w+\s+терапи\w+|лекарственн\w+\s+терапи\w+|фармакотерапи\w+)\b"),
)
# A method mentioned in a condition/context is not automatically the action.
ACTION=re.compile(r"\b(?:провод\w+|проведен\w+|выполн\w+|назнач\w+|примен\w+|использ\w+|осуществ\w+|начин\w+|начат\w+|предлаг\w+|включ\w+)\b",re.I)
CONTEXT=re.compile(r"\b(?:при|после|перед|до|для|во\s+время|в\s+ходе|на\s+фоне|с\s+учетом|противопоказани\w+|в\s+рамках)\b",re.I)
def modality_relation(target,start):
    prefix=target[:start]
    actions=list(ACTION.finditer(prefix))
    if actions:
        tail=prefix[actions[-1].end():]
        if len(tail.split())<=5 and not CONTEXT.search(tail) and not re.search(r"[.;:]",tail):
            return "explicit_action_target"
    # A grammatical method immediately after the recommendation verb.
    if len(prefix.split())<=2 and not CONTEXT.search(prefix) and not prefix.strip().endswith((",",":",";")):
        return "direct_method_phrase"
    return "context_or_unresolved"

def modality_mentions(target):
    result=[]
    for kind,pattern in MODALITIES:
        for m in re.finditer(pattern,target,re.I):
            result.append(dict(category=kind,mention=m[0],span=[m.start(),m.end()],basis="explicit_named_method",relation=modality_relation(target,m.start()),identity_verified=False))
    return sorted(result,key=lambda x:x["span"])

def regimen_scope(statement,target,hit):
    """Do not assign shared ages to each drug in an alternative or incomplete combination."""
    t=match_norm(target)
    plus="+" in t
    alternatives=bool(re.search(r"\b(?:или|либо)\b",t))
    # Only a full registry combination match can resolve the combination identity.
    if plus and any("+" not in h["literal"] for h in hit):
        return "unresolved_combination_or_context"
    if alternatives and len(hit)>1:
        return "alternative_regimens_unresolved"
    if len(hit)>1:
        return "multiple_medicines_relationship_unresolved"
    if plus and len(hit)==1 and "+" in hit[0]["literal"]:
        return "explicit_registry_combination_mention"
    if re.search(r"\b(?:комбин\w+|сочетан\w+|совместно)\b",t):
        return "unresolved_combination_or_context"
    return "single_named_medicine_not_monotherapy_claim"

def treatment_target(statement,lex=None):
    # Strip explicit previous/comparison arms before matching. The directive
    # remains a regimen-level observation; never assert independent monotherapy.
    if NEG.search(statement): return None
    if not (THERAPY.search(statement) or modality_mentions(statement)):
        m0=re.search(r"\bрекоменду(?:ется|ются|ем)\b",statement,re.I)
        if not (m0 and lex and match_norm(statement[:m0.start()].strip(" \t•●▪·*–—-")) in lex): return None
    s=re.sub(r"\[[0-9,\s;–-]+\]"," ",statement)
    s=re.sub(r"\([^)]{0,160}\b(?:код\s+)?АТХ\b[^)]*\)"," ",s,flags=re.I)
    m=re.search(r"\bрекоменду(?:ется|ются|ем)\b",s,re.I)
    if not m: return None
    target=s[m.end():]
    # A named ingredient can be the grammatical subject ("X рекомендуется").
    # Accept only the whole prefix as one lexicon entry, not a previous-treatment clause.
    prefix=match_norm(s[:m.start()].strip(" \t•●▪·*–—-"))
    if lex and prefix in lex:
        target=s[:m.start()].strip(" \t•●▪·*–—-")+" "+target
    target=BACKGROUND.split(target,maxsplit=1)[0]
    # Exclude parenthetical context (including previous named treatment).
    target=re.sub(r"\([^)]{0,600}\)"," ",target)
    if NONTHERAPY.search(target) and not re.search(r"\b(?:назнач\w+|примен\w+|ингаляц\w+|введен\w+|при[её]м\w+)\b",target,re.I):
        return None
    if len(target.split())>100: return None
    return target

def treatment_pages(pages):
    active=False
    section=None
    result=[]
    for n,page in enumerate(pages,1):
        lines=clean(page).splitlines()
        # A contents page is not the treatment chapter.
        toc=sum(bool(re.search(r"\.{4,}\s*\d+\s*$",l)) for l in lines)>=2 or any(re.fullmatch(r"\s*(?:Оглавление|Содержание)\s*",l,re.I) for l in lines)
        if toc and not active: continue
        kept=[]
        for line in lines:
            if HEADER.match(line):
                active=True
                section="3. Лечение"
            elif active and STOP.match(line):
                # Section heading is short or has formal numbered chapter wording.
                active=False
            if not active: continue
            if re.fullmatch(r"\s*\d{1,3}\s*",line): continue
            sub=SUB.match(line)
            if sub and not re.search(r"\.{3,}",line):
                section=sub[1]+" "+sub[2].strip()
            kept.append((section,line))
        if kept: result.append((n,kept))
    return result

def age_mentions(s):
    pattern=r"(?:\b(?:от|с|до|старше|младше|не\s+младше|не\s+старше)\s+|(?:[<>≤≥]|&gt;|&lt;)\s*)\d+(?:\s*[-–]\s*\d+)?\s*(?:лет|года|год|месяц\w*|мес\.?)"
    return [" ".join(m[0].split()) for m in re.finditer(pattern,s,re.I)]

def explicit_alternatives(target,hit):
    """Only explicit plus-combination names separated by 'или/либо', with a
    unique following age mention before the next alternative. No severity
    or other eligibility propagation; options remain under the shared block.
    """
    if len(hit)<2 or any("+" not in h["literal"] for h in hit):
        return []
    t=match_norm(target)
    options=[]
    for i,h in enumerate(hit):
        start,end=h["matched_span"]
        tail=t[end:hit[i+1]["matched_span"][0] if i+1<len(hit) else len(t)]
        if i+1<len(hit):
            separators=list(re.finditer(r"\b(?:или|либо)\b",tail,re.I))
            if not separators:
                return []
            tail=tail[:separators[-1].start()]
        ages=age_mentions(tail)
        if len(ages)!=1:
            return []
        options.append(dict(name_ru=h["name_ru"],literal=h["literal"],
            age_mention=ages[0],age_basis="explicit_following_clause",
            complete_eligibility_verified=False,source_span=h["matched_span"]))
    return options

def cohort_fields(s,doc):
    ages=age_mentions(s)
    population=[]
    for p,pattern in (("children",r"\b(?:детям|детей|дети|ребен\w+|ребён\w+)\b"),("adults",r"\bвзросл\w+\b"),("adolescents",r"\bподрост\w+\b"),("pregnancy",r"\bберемен\w+\b")):
        if re.search(pattern,s,re.I): population.append(p)
    sev=re.search(r"\b(?:легк\w*|лёгк\w*|средн\w*|тяж[её]л\w*)\s+(?:степен\w+|течени\w+|форм\w+)\b",s,re.I)
    stage=re.search(r"\b(?:[1-5]|[IVX]{1,4})\s*[-–]?(?:й|ой|я|ая)?\s+(?:ступен\w+|стади\w+)\b",s,re.I)
    return dict(age="; ".join(ages) or None,age_scope_document=doc.get("age_scope"),population=population,
                severity=sev[0] if sev else None,stage=stage[0] if stage else None,biomarker=None,prior_therapy=None,other=None)

BULLET=re.compile(r"(?m)^[ \t]*[•●▪·\uf0b7\u2022\u25cf][ \t]*")
VERB=re.compile(r"\b(?:не\s+)?рекоменду(?:ется|ются|ем)\b",re.I)
def recommendation_starts(text,lex):
    """Add bullet/subject-led starts; no reuse across adjacent grading blocks."""
    starts={m.start("start") for m in REC.finditer(text)}
    bullets=list(BULLET.finditer(text))
    for i,b in enumerate(bullets):
        end=min(b.end()+450,bullets[i+1].start() if i+1<len(bullets) else len(text))
        prefix=text[b.end():end]
        v=VERB.search(prefix)
        if v and not GRADE.search(prefix[:v.start()]) and not COMMENT.search(prefix[:v.start()]):
            starts.add(b.end())
            # An inner line starting with the verb is continuation, not a new directive.
            starts.difference_update(x for x in list(starts) if b.end()<x<=b.end()+v.start())
    # Some PDFs omit bullet glyphs. Exact ingredient subject + directive verb only.
    for m in re.finditer(r"(?m)^[ \t]*(?P<prefix>[^\n]{1,100}?)\s+рекоменду(?:ется|ются|ем)\b",text,re.I):
        if match_norm(m["prefix"].strip(" \t•●▪·*–—-")) in lex:
            starts.add(m.start("prefix"))
    return sorted(starts)

def clinical_role(section,statement):
    # Explicit phrases only; no inference from medicine identity.
    s=norm((section or "")+" "+statement)
    roles=[]
    for role,pattern in (("symptomatic",r"\b(?:симптоматическ\w+\s+терапи\w+|контрол\w+\s+(?:сильн\w+\s+)?боли|обезболиван\w+)\b"),
                         ("disease_modifying",r"\b(?:изменяющ\w+\s+течени\w+\s+заболевани\w+|болезньмодифицирующ\w+|патогенетическ\w+\s+терапи\w+)\b"),
                         ("adjuvant",r"\bадъювантн\w+\b"),("neoadjuvant",r"\bнеоадъювантн\w+\b"),
                         ("palliative",r"\bпаллиативн\w+\b"),("supportive",r"\bподдерживающ\w+\s+терапи\w+\b")):
        if re.search(pattern,s,re.I): roles.append(role)
    return dict(explicit_role_mentions=roles,role_verified=False)

def extract_pages(pages,doc,lex,receipt,*,name_index=None):
    if name_index is not None:
        receipt["directive_name_reference"]=name_index.receipt
    blocks=treatment_pages(pages)
    text_parts=[]; offsets=[]; locations=[]; pos=0
    for n,lines in blocks:
        for section,line in lines:
            offsets.append(pos); locations.append((n,section))
            text_parts.append(line+"\n"); pos+=len(line)+1
    text="".join(text_parts)
    stats=dict(pages_with_treatment=len(blocks),grade_anchors=0,explicit_blocks=0,matched_blocks=0,unmatched_blocks=0,modality_blocks=0,unclassified_blocks=0,class_blocks=0,class_directives=0)
    rows=[]
    if not text: return rows,stats
    from radar.ru_directive_scope import assess as assess_scope
    starts=recommendation_starts(text,lex)
    seen=set()
    previous_grade_end=0
    for grade in GRADE.finditer(text):
        boundary=previous_grade_end
        previous_grade_end=grade.end()
        stats["grade_anchors"]+=1
        j=bisect_right(starts,grade.start())-1
        if j<0: continue
        start=starts[j]
        if start<boundary: continue
        raw=text[start:grade.start()]
        if len(raw)>2200 or COMMENT.search(raw): continue
        statement=" ".join(raw.split())
        if len(statement.split())<3: continue
        stats["explicit_blocks"]+=1
        target=treatment_target(statement,lex)
        # Preserve an explicit but unclassified directive, unless clearly negative/diagnostic.
        if not target and (NEG.search(statement) or NONTHERAPY.search(statement)):
            stats["unmatched_blocks"]+=1
            continue
        hit=matches(target,lex) if target else []
        methods=modality_mentions(target) if target else []
        target=target or ""
        if hit: stats["matched_blocks"]+=1
        elif methods: stats["modality_blocks"]+=1
        else: stats["unclassified_blocks"]+=1
        p1,section=locations[bisect_right(offsets,start)-1]
        p2,grade_section=locations[bisect_right(offsets,grade.end()-1)-1]
        # Never infer an exact date of introduction from one document edition.
        sha=hashlib.sha256(statement.encode()).hexdigest()
        anchor=(sha,section,p1)
        if anchor in seen: continue
        seen.add(anchor)
        level=GRADE_MAP[grade[1].upper()]
        names=[m["name_ru"] for m in hit]
        scope=regimen_scope(statement,target,hit) if hit else "named_modality" if methods else "unclassified_treatment_candidate"
        options=explicit_alternatives(target,hit) if scope=="alternative_regimens_unresolved" else []
        if options: scope="explicit_alternative_combinations_partial_cohorts"
        incomplete=scope=="unresolved_combination_or_context"
        unclassified=not hit and not methods
        modality_only=not hit and bool(methods)
        context_only=modality_only and not any(x["relation"]!="context_or_unresolved" for x in methods)
        candidate=incomplete or unclassified or context_only
        evidence_status="incomplete_combination_candidate" if incomplete else "unclassified_treatment_candidate" if unclassified else "modality_context_candidate" if context_only else "machine_extracted_modality" if modality_only else "machine_extracted_directive"
        cohort=cohort_fields(statement,doc)
        cohort["age_mentions_in_directive"]=cohort["age"]
        if scope.endswith("unresolved") or scope=="unresolved_combination_or_context" or options:
            cohort.update(age=None,severity=None,stage=None,population=[])
        cohort["individual_drug_applicability_verified"]=False
        line=re.search(r"\b(?:первой|второй|третьей|четвертой|четвёртой|1-й|2-й|3-й)\s+линии\b",statement,re.I)
        rows.append(dict(doc_id=doc["id"],country="RU",kind="regimen" if hit else "therapy_modality" if methods else "unclassified",inns=[],drug_mentions=hit,
                         original=" / ".join(names) if hit else " / ".join(dict.fromkeys(x["mention"] for x in methods)) if methods else None,
                         modality_mentions=methods,clinical_role=clinical_role(section,statement),class_id=None,route=None,form=None,
                         regimen_mentions=names,regimen_scope=scope,regimen_options=options,complete_regimen_verified=False,
                         evidence_status=evidence_status,
                         consumer_drug_projection_allowed=False,document_catalog_status=doc.get("catalog_status"),
                         document_publication_date=doc.get("publication_date"),document_edition_metadata=receipt.get("edition_metadata"),
                         cohort=cohort,line=line[0] if line else None,polarity=None if candidate else "positive",
                         strength=dict(system="RU_UUR_UDD",uur=level,udd=int(grade[2]) if grade[2] else None),
                         statement="Explicit graded treatment directive; review complete source, identity and cohort.",
                         fragment=None,fragment_status="link_only_reuse_not_cleared",
                         section=section,source_url=doc["url"]+"#page="+str(p1),
                         locator=dict(pdf_page=p1,pdf_page_end=p2,statement_sha256=sha,document_sha256=receipt["sha256"],code_version=doc["locator"]["code_version"]),
                         review_status="needs_manual_review" if candidate else "machine_extracted_needs_clinical_review",source_status="needs_manual_review" if candidate else "found",
                         disease_match_basis=doc["match_basis"],subtype_applicability="not_established",
                         timing=dict(status="needs_manual_review" if candidate else "already_recommended_in_edition",edition=doc["edition"],exact_date=None,precision=None,interval=None,evidence_doc_ids=[doc["id"]]),
                         registration=None,actual_use=None,grls_name_reference=receipt["grls"]))
        if grade_section==section and p2-p1<=2:
            rows[-1]["directive_scope"]=assess_scope(statement,section,doc,receipt,rows[-1]["locator"],name_index=name_index)
    from radar.ru_class_directives import extract_rows as class_rows
    # Reuse the same validated chapter and source locator, even with empty GRLS.
    def block_key(r):
        return (r["locator"]["statement_sha256"],r["section"],r["locator"]["pdf_page"])
    by_hash={block_key(r):i for i,r in enumerate(rows)}
    classes=class_rows(blocks,doc,receipt,cohort_fields,name_index=name_index)
    stats["class_blocks"]=len(classes)
    stats["class_directives"]=sum(r["evidence_status"]=="machine_extracted_class" for r in classes)
    for r in classes:
        i=by_hash.get(block_key(r))
        if i is None:
            rows.append(r)
        elif rows[i]["evidence_status"]=="unclassified_treatment_candidate":
            rows[i]=r
        else:
            # Same source block: keep the existing regimen/modality record, add
            # lexical context only. Never make a second independently usable item.
            rows[i]["class_mentions"]=r["class_mentions"]
            rows[i]["class_context_status"]=r["evidence_status"]
            rows[i]["class_mapping_basis"]=r["class_mapping_basis"]
            rows[i]["class_span_basis"]=r["class_span_basis"]
            rows[i]["class_context_reason"]=r["class_context_reason"]
            rows[i]["redistribution_allowed"]=False
            if "directive_scope" in r and "directive_scope" not in rows[i]:
                rows[i]["directive_scope"]=r["directive_scope"]
    return rows,stats

def extract_pdf(doc,raw,final,*,dictionary=grls_lexicon):
    """Document bytes come from the same official GET as the access receipt."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    digest=hashlib.sha256(raw).hexdigest()
    receipt=dict(sha256=digest,final_url=final,checked_at=datetime.now(timezone.utc).isoformat())
    try:
        reader=PdfReader(io.BytesIO(raw))
        if reader.is_encrypted or len(reader.pages)>600: raise ValueError("Encrypted PDF or page limit")
        pages=[p.extract_text() or "" for p in reader.pages]
        chars=sum(len(p) for p in pages)
        receipt.update(page_count=len(pages),text_characters=chars,text_pages=sum(bool(p.strip()) for p in pages),parser="pypdf")
        if chars<1000: raise ValueError("No usable text layer; manual review required (no OCR)")
        # Check title on cover/initial pages; refuse wrong document.
        from radar.ru_pdf_identity import recover_title
        identity,cover_pages=recover_title(doc,raw,pages,title_identity)
        receipt["title_identity"]=identity
        receipt["edition_metadata"]=edition_fields(cover_pages)
        if identity["status"]!="found":
            raise ValueError(identity["reason"])
        # Complication/subtype scope is never equated to entire disease.
        try:
            lex,grls=dictionary()
        except (OSError,ValueError,KeyError,ImportError,TypeError) as exc:
            lex,grls={},dict(source="GRLS",status="not_installed" if isinstance(exc,FileNotFoundError) else "source_unavailable",
                             reason=type(exc).__name__,scope="Class and modality extraction remain independent.")
        receipt["grls"]=grls
        rows,stats=extract_pages(pages,doc,lex,receipt)
        receipt.update(stats,status="found" if rows else "needs_manual_review",reason=None if rows else "No eligible explicit graded treatment directive in checked text")
        return rows,receipt
    except (OSError,ValueError,KeyError,ImportError,PdfReadError) as exc:
        receipt.update(status="needs_manual_review",reason=str(exc))
        return [],receipt

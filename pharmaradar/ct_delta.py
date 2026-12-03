"""Experimental ClinicalTrials.gov v2 update of a dated AACT projection.

No scores are returned. These inputs must use a separate series from AACT.
"""
import calendar
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlencode

from radar.commercial.sources import SourceClient
from .packages import Problem, digest

API = "https://clinicaltrials.gov/api/v2/"
SERIES = "ctgov-overlay-v1"
SCOPE = ("AREA[StudyType]INTERVENTIONAL AND (AREA[InterventionType]DRUG OR "
         "AREA[InterventionType]BIOLOGICAL OR AREA[InterventionType]COMBINATION_PRODUCT)")
# LocationCountry retains one object per facility. Never request contacts,
# detailedDescription, outcome text in results, or complete study records.
FIELDS = ("NCTId,BriefTitle,StudyType,StudyFirstPostDate,LastUpdatePostDate,ResultsFirstPostDate,"
          "Phase,OverallStatus,EnrollmentCount,EnrollmentType,PrimaryCompletionDateStruct,"
          "StartDateStruct,WhyStopped,OversightHasDMC,IsFDARegulatedDrug,DesignAllocation,"
          "DesignInterventionModel,DesignPrimaryPurpose,DesignMasking,MinimumAge,MaximumAge,"
          "LeadSponsorName,LeadSponsorClass,CollaboratorName,LocationCountry,Condition,"
          "ArmGroupLabel,ArmGroupType,ArmGroupInterventionName,InterventionName,InterventionType,"
          "InterventionDescription,InterventionOtherName,InterventionArmGroupLabel,"
          "PrimaryOutcomeMeasure,SecondaryOutcomeMeasure,OutcomeMeasureType,OutcomeAnalysisPValue,"
          "EventGroupSeriousNumAffected,SeriousEventStatsNumAffected")
BACKGROUND_DESCRIPTION = re.compile(
    r"^(?:given as |used as |administered as )?(?:background therapy|concomitant medication|rescue medication|premedication)\b",re.I)


def key(data):
    return sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()


def nct(item):
    value=item["protocolSection"]["identificationModule"]["nctId"]
    if not re.fullmatch(r"NCT[0-9]{8}",value):
        raise Problem("Неверный идентификатор ClinicalTrials.gov.")
    return value


def full_date(value):
    if value and re.fullmatch(r"\d{4}-\d{2}",value):
        year,month=map(int,value.split("-"))
        value+=f"-{calendar.monthrange(year,month)[1]}"
    return date.fromisoformat(value).isoformat() if value else None


def number(value):
    return str(value) if value is not None else None


def boolean(value):
    if value not in (None,False,True):
        raise Problem("Неизвестное значение логического поля в реестре.")
    return None if value is None else ("t" if value else "f")


def arms(module,ident):
    from phase_rank.extract import BACKGROUND,TYPED
    groups=defaultdict(list)
    for i,g in enumerate(module.get("armGroups",[])):
        groups[g["label"]].append((f"{ident}:g{i}",g.get("type")))
    rows,names=[],[]
    for i,intervention in enumerate(module.get("interventions",[])):
        name=intervention.get("name")
        if not name or intervention.get("type") not in TYPED:
            continue
        common=dict(nct_id=ident, intervention_id=f"{ident}:i{i}")
        bg=bool(re.search(BACKGROUND,name) or BACKGROUND_DESCRIPTION.search(intervention.get("description") or ""))
        linked = [pair for label in set(intervention.get("armGroupLabels",[])) for pair in groups[label]]
        for group,role in linked or [(None,None)]:
            rows.append(dict(**common,name=name,design_group_id=group,group_type=role,background=bg))
        for alias in sorted(set(intervention.get("otherNames",[]))):
            if alias.strip():
                names.append(dict(**common,name=alias))
    return rows,names


def adapt(item,cutoff):
    """Convert one record into the exact column types of phase_rank.extract."""
    ident=nct(item)
    p=item["protocolSection"]
    status=p["statusModule"]
    design=p.get("designModule",{})
    if design.get("studyType")!="INTERVENTIONAL":
        return None
    module=p.get("armsInterventionsModule",{})
    rows,aliases=arms(module,ident)
    if not rows:
        return None
    d=design.get("designInfo",{})
    enrollment=design.get("enrollmentInfo",{})
    oversight=p.get("oversightModule",{})
    org=p.get("sponsorCollaboratorsModule",{})
    lead=org.get("leadSponsor",{})
    locations=p.get("contactsLocationsModule",{}).get("locations",[])
    planned=p.get("outcomesModule",{})
    results=item.get("resultsSection",{})
    outcomes=results.get("outcomeMeasuresModule",{}).get("outcomeMeasures",[])
    analyses=[a for o in outcomes for a in o.get("analyses",[])]
    sae=[v["numAffected"] for e in results.get("adverseEventsModule",{}).get("seriousEvents",[])
         for v in e.get("stats",[]) if "numAffected" in v]
    s=dict(nct_id=ident,study_type="INTERVENTIONAL",phase="/".join(design.get("phases",[])) or None,
           overall_status=status.get("overallStatus"),why_stopped=status.get("whyStopped"),
           enrollment=number(enrollment.get("count")),enrollment_type=enrollment.get("type"),
           has_dmc=boolean(oversight.get("oversightHasDmc")),is_fda_regulated_drug=boolean(oversight.get("isFdaRegulatedDrug")),
           number_of_arms=number(len(module.get("armGroups",[])) or None),
           allocation=d.get("allocation"),masking=d.get("maskingInfo",{}).get("masking"),
           primary_purpose=d.get("primaryPurpose"),intervention_model=d.get("interventionModel"),
           number_of_facilities=str(len(locations)),
           number_of_primary_outcomes_to_measure=number(len(planned.get("primaryOutcomes",[])) or None),
           number_of_secondary_outcomes_to_measure=number(len(planned.get("secondaryOutcomes",[])) or None),
           number_of_sae_subjects=str(sum(sae)) if sae else None,
           leads=[lead["name"].lower()] if lead.get("name") else [],
           lead_classes=[lead["class"]] if lead.get("class") else [],
           collaborators=sorted({x["name"].lower() for x in org.get("collaborators",[]) if x.get("name")}),
           countries=sorted({x["country"] for x in locations if x.get("country")}) or None,
           conditions=sorted({x.lower() for x in p.get("conditionsModule",{}).get("conditions",[])}) or None,
           n_analyses=len(analyses) or None,n_p_values=sum(bool(a.get("pValue")) for a in analyses) if analyses else None,
           reported_primary=sum(y.get("type")=="PRIMARY" for y in outcomes) if outcomes else None)
    for key_,src in (("study_first_posted_date","studyFirstPost"),("last_update_posted_date","lastUpdatePost"),
                     ("results_first_posted_date","resultsFirstPost"),("start_date","start"),
                     ("primary_completion_date","primaryCompletion")):
        v=status.get(src+"DateStruct",{})
        s[key_]=full_date(v.get("date"))
        if src in ("start","primaryCompletion"):
            s[key_+"_type"]=v.get("type")
        elif s[key_] and s[key_]>cutoff:
            raise Problem("Реестр вернул протокол с датой публикации позже даты данных.")
    if not s["study_first_posted_date"] or not s["last_update_posted_date"]:
        raise Problem("Протокол без даты публикации.")
    for term in ("minimum","maximum"):
        age=p.get("eligibilityModule",{}).get(term+"Age") or ""
        m=re.fullmatch(r"(\d+)\s+([a-z]+)",age.lower())
        s[term+"_age_num"]=m[1] if m else None
        s[term+"_age_unit"]=m[2].removesuffix("s") if m else None
    return s,rows,aliases,p["identificationModule"]["briefTitle"]


INDEX_FIELDS = "NCTId,LastUpdatePostDate,OverallStatus,LeadSponsorName,LeadSponsorClass,CollaboratorName"


def version():
    with TemporaryDirectory() as tmp:
        meta=SourceClient(tmp, timeout=60).get(API+"version").payload
    stamp=meta["dataTimestamp"]
    if datetime.fromisoformat(stamp).date() > date.today():
        raise Problem("Реестр сообщает дату в будущем. Проверь системные часы.")
    return stamp


class Pages:
    """Sequential, bounded official API requests. Cache keys include timestamp and URL."""
    def __init__(self,home,stamp,emit):
        self.cache=Path(home)/"ct-delta-cache"/key(stamp)
        self.client=SourceClient(self.cache,timeout=60)
        self.emit=emit
        self.digests=[]
        self.bytes=0

    def get(self,**params):
        uri=API+"studies?"+urlencode(params)
        file=self.cache/sha256(uri.encode()).hexdigest()/"response.json"
        if not file.exists():
            time.sleep(.4)
        result=self.client.get(uri)
        self.digests.append(result.sha256)
        self.bytes+=file.stat().st_size
        if self.bytes>1024**3:
            raise Problem("Превышен объём одного обновления. Импортируй более свежий снимок AACT.")
        return result.payload

    def listing(self,query,fields,stage):
        params={"fields":fields,"pageSize":1000,"countTotal":"true","filter.advanced":query}
        seen=set()
        count=None
        while True:
            self.emit(f"{stage} · {len(seen)} / {count or '?'} · {self.bytes//1024**2} МиБ")
            page=self.get(**params)
            if count is None:
                count=page["totalCount"]
            if count!=page.get("totalCount",count) or count>2_000_000:
                raise Problem("Реестр изменил размер ответа во время загрузки.")
            for item in page["studies"]:
                ident=nct(item)
                if ident in seen:
                    raise Problem("Повтор NCT при загрузке описи.")
                seen.add(ident)
                yield item
            token=page.get("nextPageToken")
            if not token or len(seen)==count:
                break
            if not page["studies"] or len(seen)>=count:
                raise Problem("Неверная пагинация ClinicalTrials.gov.")
            params["pageToken"]=token
        if len(seen)!=count:
            raise Problem("Неполный список протоколов ClinicalTrials.gov.")

    def records(self,ids):
        ids=sorted(ids)
        for first in range(0,len(ids),100):
            todo=ids[first:first+100]
            self.emit(f"Изменённые протоколы · {first} / {len(ids)} · {self.bytes//1024**2} МиБ")
            page=self.get(fields=FIELDS,pageSize=100,**{"filter.ids":",".join(todo)})
            items=page["studies"]
            # A full final page may still carry a cursor. Check exact ID membership.
            if sorted(nct(r) for r in items)!=todo:
                raise Problem("Состав изменённых протоколов не совпал с описью.")
            yield from items


def signature(item):
    p=item["protocolSection"]
    status=p["statusModule"]
    org=p.get("sponsorCollaboratorsModule",{})
    lead=org.get("leadSponsor",{})
    return (status["lastUpdatePostDateStruct"]["date"], status.get("overallStatus"),
            [lead["name"].lower()] if lead.get("name") else [],
            [lead["class"]] if lead.get("class") else [],
            sorted({x["name"].lower() for x in org.get("collaborators",[]) if x.get("name")}))


def changes(pages,baseline,start,day):
    """Enumerate all edits, then reconcile scope membership including silent status changes."""
    dated=f"AREA[LastUpdatePostDate]RANGE[{start}, {day}]"
    changed={nct(x) for x in pages.listing(dated,"NCTId","Все обновления реестра")}
    current=set()
    fetch={}
    silent=set()
    for item in pages.listing(SCOPE,INDEX_FIELDS,"Полная сверка лекарственных исследований"):
        ident=nct(item)
        current.add(ident)
        values=signature(item)
        if values[0]>day:
            raise Problem("Версия протокола новее даты обновления.")
        if ident in changed or baseline.get(ident)!=values:
            fetch[ident]=values
            if ident not in changed and ident in baseline:
                silent.add(ident)
    removed=baseline.keys()-current
    if not current or len(removed)>max(len(baseline)//20, 5) or len(fetch)>80_000:
        raise Problem("Слишком большое расхождение с исходным срезом. Нужен новый архив AACT.")
    return fetch,removed,dict(changed=len(changed),scope=len(current),silent_changes=len(silent),
                              removed=len(removed),removed_ids=sorted(removed),new=len(current-baseline.keys()),
                              requested=len(fetch),change_filter=dated,scope_filter=SCOPE)


def inventory(studies):
    fields=["nct_id","last_update_posted_date","overall_status","leads","lead_classes","collaborators"]
    return {ident:tuple(values) for ident,*values in studies.select(fields).iter_rows()}


def verified(raw,aliases,day):
    meta=json.loads((raw/"receipt.json").read_bytes())
    if meta["date"]!=day:
        raise Problem("Дата исходного среза не совпала с квитанцией.")
    names=["studies.parquet","arms.parquet"]
    if meta.get("series"):
        if meta["series"]!=SERIES or meta.get("adapter_sha256")!=digest(Path(__file__)):
            raise Problem("Версия адаптера изменилась. Пересобери обновление от снимка AACT.")
        if key({k:v for k,v in meta.items() if k!="sha256"})!=meta["sha256"]:
            raise Problem("Повреждена квитанция ClinicalTrials.gov.")
        names.extend(["aliases.parquet","titles.parquet"])
    for name in names:
        if digest(raw/name)!=meta["outputs"][name]:
            raise Problem("Контрольная сумма исходного среза не совпала.")
    alias_sha=digest(aliases)
    if meta.get("series") and alias_sha!=meta["outputs"]["aliases.parquet"]:
        raise Problem("Повреждён исходный словарь названий вмешательств.")
    return meta,alias_sha


def merge(raw,aliases,out,day,pages,baseline):
    import polars as pl
    s=pl.read_parquet(raw/"studies.parquet")
    index=inventory(s)
    if len(index)!=len(s) or not index:
        raise Problem("В исходном срезе нет уникального списка протоколов.")
    fetch,removed,meta=changes(pages,index,baseline["date"],day)
    records,groups,names,titles=[],[],[],[]
    excluded=[]
    for item in pages.records(fetch):
        ident=nct(item)
        if signature(item)!=fetch[ident]:
            raise Problem("Опись и данные реестра относятся к разным версиям.")
        converted=adapt(item,day)
        if not converted:
            # A record can match the search by type but lack a named intervention.
            excluded.append(ident)
            continue
        row,arms_,aliases_,title=converted
        if set(row)!=set(s.columns):
            raise Problem("Схема исходного среза не совпала со схемой адаптера.")
        records.append(row)
        groups.extend(arms_)
        names.extend(aliases_)
        titles.append(dict(nct_id=ident,brief_title=title))
    if len(excluded)>max(5,len(fetch)//100):
        raise Problem("Слишком много исследований без подходящего вмешательства.")
    changed=pl.DataFrame({"nct_id":sorted(set(fetch)|removed)},schema={"nct_id":pl.String})
    def write(frame,rows,name):
        pages.emit("Сборка таблицы · "+name)
        remaining=frame.join(changed,on="nct_id",how="anti")
        merged=pl.concat([remaining,pl.DataFrame(rows,schema=frame.schema)])
        sort=[x for x in ("nct_id","intervention_id","design_group_id","name") if x in merged.columns]
        merged.sort(sort).write_parquet(out/(name+".parquet"))
        return merged.height
    count=write(s,records,"studies")
    if count!=meta["scope"]-len(excluded):
        raise Problem("При сборке потеряны записи реестра.")
    write(pl.read_parquet(raw/"arms.parquet"),groups,"arms")
    write(pl.read_parquet(aliases),names,"aliases")
    prior=(pl.read_parquet(raw/"titles.parquet") if baseline.get("series")
           else pl.DataFrame(schema={"nct_id":pl.String,"brief_title":pl.String}))
    write(prior,titles,"titles")
    return dict(meta,excluded=len(excluded),excluded_ids=sorted(excluded),records=count)


def update(store,raw,aliases,as_of,emit):
    """Called after explicit source consent. Returns immutable raw, aliases, receipt."""
    raw,aliases=Path(raw),Path(aliases)
    start=date.fromisoformat(str(as_of)).isoformat()
    emit("Проверяю исходный срез и текущую дату ClinicalTrials.gov")
    stamp=version()
    day=stamp[:10]
    if day<start:
        raise Problem("ClinicalTrials.gov сообщает дату раньше исходного среза.")
    baseline,alias_sha=verified(raw,aliases,start)
    if baseline.get("source_timestamp")==stamp:
        return raw,aliases,baseline
    anchor=baseline.get("anchor",baseline["sha256"])
    inputs=dict(previous=baseline["sha256"],previous_aliases=alias_sha,base_date=start,
                adapter_sha256=digest(Path(__file__)),anchor=anchor,source_timestamp=stamp,series=SERIES,
                experimental=True,date=day,source="ClinicalTrials.gov",fields=FIELDS)
    root=store.home/"ct-delta"
    root.mkdir(exist_ok=True)
    dest=root/key(inputs)
    if (dest/"receipt.json").is_file():
        result,_=verified(dest,dest/"aliases.parquet",day)
        if any(result.get(k)!=v for k,v in inputs.items()):
            raise Problem("Кеш обновления относится к другой версии.")
        return dest,dest/"aliases.parquet",result
    store.space(2*1024**3)
    pages=Pages(store.home,stamp,emit)
    with TemporaryDirectory(dir=root) as tmp:
        out=Path(tmp)/"snapshot"
        out.mkdir()
        updates=merge(raw,aliases,out,day,pages,baseline)
        if version()!=stamp:
            raise Problem("Реестр обновился во время загрузки. Повтори запрос для новой даты.")
        outputs={p.name:digest(p) for p in sorted(out.glob("*.parquet"))}
        result=dict(inputs,**updates,outputs=outputs,bytes=pages.bytes,
                    pages=len(pages.digests),page_hashes=pages.digests,
                    warning="Экспериментальный срез ClinicalTrials.gov поверх AACT. "
                    "Изменения иных полей без смены даты, статуса и спонсора могут быть пропущены. "
                    "Рейтинги этого источника сравниваются только внутри отдельной серии.")
        result["sha256"]=key(result)
        (out/"receipt.json").write_text(json.dumps(result,ensure_ascii=False),encoding="utf8")
        emit(f"Проверено {result['records']} протоколов. Сохраняю отдельный срез.")
        out.rename(dest)
    return dest,dest/"aliases.parquet",result

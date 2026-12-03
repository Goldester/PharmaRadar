"""Make a private, unranked metadata snapshot directly from ClinicalTrials.gov."""

from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from uuid import uuid4

from radar.commercial.sources import SourceClient
from . import catalog
from .packages import digest, Problem


def add(db, studies, molecules):
    for item in studies:
        p = item["protocolSection"]
        identity = p["identificationModule"]
        nct = identity["nctId"]
        if not re.fullmatch("NCT[0-9]{8}", nct):
            raise Problem("Недопустимый NCT в ответе реестра.")
        status = p["statusModule"]
        phases = p.get("designModule", {}).get("phases", [])
        sponsor = p.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name", "")
        conditions = p.get("conditionsModule", {}).get("conditions", [])
        arms = p.get("armsInterventionsModule", {})
        role = {g["label"]: g.get("type", "UNKNOWN") for g in arms.get("armGroups", [])}
        interventions = arms.get("interventions", [])
        links = defaultdict(set)
        for drug in interventions:
            name, kind = drug.get("name"), drug.get("type")
            if not name or kind not in {"DRUG", "BIOLOGICAL"}:
                continue
            # Literal labels can describe products or mixtures. Never join on otherNames.
            mid = "ct-" + sha256((kind + "|" + name).encode()).hexdigest()[:32]
            links[mid].update(role.get(a, "UNKNOWN") for a in drug.get("armGroupLabels", []))
            entry = molecules.setdefault(
                mid, dict(name=name, sponsors=set(), conditions=set(), trials=set(), phases=set())
            )
            entry["sponsors"].add(sponsor)
            entry["conditions"].update(conditions)
            entry["trials"].add(nct)
            entry["phases"].update(phases)
        for mid, roles in links.items():
            db.execute(
                "INSERT INTO link VALUES(?,?,?)",
                (mid, nct, catalog.dump(dict(role=", ".join(sorted(roles)) or "UNKNOWN"))),
            )
        row = dict(
            nct_id=nct,
            title=identity["briefTitle"],
            phase="/".join(phases),
            sponsor=sponsor,
            status=status.get("overallStatus", ""),
            conditions=conditions,
            interventions=[d["name"] for d in interventions],
            posted=status.get("studyFirstPostDateStruct", {}).get("date", ""),
            url="https://clinicaltrials.gov/study/" + nct,
            record={
                "arms": arms,
                "last_update_posted_date": status.get("lastUpdatePostDateStruct", {}).get("date"),
                "results_first_posted_date": status.get("resultsFirstPostDateStruct", {}).get("date"),
                "hasResults": item.get("hasResults"),
            },
        )
        catalog.insert_study(db, row)


FIELDS = (
    "NCTId,BriefTitle,OverallStatus,StudyFirstPostDate,LastUpdatePostDate,ResultsFirstPostDate,"
    "Phase,LeadSponsorName,Condition,InterventionName,InterventionType,InterventionOtherName,InterventionDescription,InterventionArmGroupLabel,"
    "ArmGroupLabel,ArmGroupType,HasResults"
)
API = "https://clinicaltrials.gov/api/v2/"
FILTER = "(AREA[InterventionType]DRUG OR AREA[InterventionType]BIOLOGICAL)"


def name_references(store, terms, stamp, job):
    """Match only aliases retained by the V2 ownership check. Never reassign CT IDs."""
    path = store.active()
    if not path:
        return {}
    meta = json.loads((path / "installed.json").read_bytes())
    day = meta.get("score_date")
    if meta.get("normalizer_version") != 2 or not day or day > stamp[:10]:
        return {}
    wanted = {t.casefold() for t in terms}
    owners, candidates = defaultdict(set), {}
    with catalog.read(path) as db:
        for n, (mid, display, raw) in enumerate(
            db.execute("SELECT id,display,identity_data FROM molecule"), 1
        ):
            aliases = json.loads(raw).get("aliases", {})
            for value in (display, *aliases):
                folded = value.casefold()
                if folded in wanted:
                    owners[folded].add(mid)
            for value in terms.intersection(aliases):
                evidence = aliases[value]
                if (
                    isinstance(evidence, list)
                    and len(evidence) == 2
                    and isinstance(evidence[1], str)
                    and re.fullmatch(r"AACT NCT[0-9]{8}", evidence[1])
                ):
                    candidates[value] = dict(
                        molecule_id=mid, display=display, as_of=day, version=path.name, evidence=evidence[1]
                    )
            if n % 5000 == 0:
                job.progress(f"Справочная сверка названий с V2 · {n} карточек")
    return {k: v for k, v in candidates.items() if len(owners[k.casefold()]) == 1}


def aggregate(db, previous, fresh, job, references):
    """Rebuild from surviving links, so corrections also remove obsolete sponsors and names."""
    levels = {"EARLY_PHASE1": 0.5, **{"PHASE" + str(i): i for i in range(1, 5)}}
    identity = {
        "source": "ClinicalTrials.gov · точная запись вмешательства без нормализации. "
        "Фаза и число исследований учитывают все роли."
    }
    rows = db.execute("SELECT l.molecule,s.data FROM link l JOIN study s ON s.id=l.study ORDER BY l.molecule")
    for n, (mid, group) in enumerate(groupby(rows, key=lambda r: r[0]), 1):
        sponsors, conditions, phases = set(), set(), set()
        for count, (_, raw) in enumerate(group, 1):
            record = json.loads(raw)
            sponsors.add(record["sponsor"])
            conditions.update(record["conditions"])
            phases.update(record["phase"].split("/"))
        name = fresh[mid]["name"] if mid in fresh else previous[mid]
        phase = max((levels[p] for p in phases if p in levels), default=None)
        card = dict(identity)
        if "v2" in fresh.get(mid,{}):
            card=fresh[mid]["v2"]
        if name in references:
            card["name_reference"] = references[name]
        catalog.insert_molecule(db, mid, name, phase, count, sponsors, conditions, card)
        if n % 1000 == 0:
            job.progress(f"Индексация · {n} наименований вмешательств")


def baseline(store, query):
    path = store.active()
    if not path or not path.name.startswith("ct-"):
        raise Problem("Для дополнения выбери локальный выпуск ClinicalTrials.gov без рейтингов.")
    previous = json.loads((path / "installed.json").read_bytes())
    if (
        previous["schema"] != catalog.SCHEMA
        or previous.get("models")
        or previous["sources"] != ["ClinicalTrials.gov"]
        or previous.get("query") is None
        or query
        and query != previous["query"]
    ):
        raise Problem("Дополнение возможно только с исходным запросом этой выборки.")
    if digest(path / "catalog.sqlite") != previous["files"]["catalog.sqlite"]["sha256"]:
        raise Problem("Контрольная сумма активной базы не совпала.")
    return path, previous


def timestamp(folder):
    stamp = SourceClient(folder).get(API + "version").payload["dataTimestamp"]
    datetime.fromisoformat(stamp)
    return stamp


def refresh(store, query, job, *, incremental=False, resume=True):
    parent, previous = baseline(store, query) if incremental else (None, {})
    query = previous.get("query", query)
    store.space(200 * 1024**2 + previous.get("installed_bytes", 0) * 2)
    with TemporaryDirectory(dir=store.home) as work:
        folder = Path(work) / "data"
        folder.mkdir()
        file = folder / "catalog.sqlite"
        now = datetime.now(timezone.utc)
        version = "ct-" + now.strftime("%Y%m%d") + "-" + uuid4().hex[:8]
        job.progress("Проверка версии ClinicalTrials.gov")
        stamp = timestamp(Path(work) / "before")
        advanced = FILTER
        if parent:
            old = previous["data_timestamp"]
            if stamp < old:
                raise Problem("Реестр вернул дату раньше активной версии. Обновление отменено.")
            # Use an inclusive lower bound so edits on the previous snapshot day are captured.
            advanced += f" AND AREA[LastUpdatePostDate]RANGE[{old[:10]}, MAX]"
        params = {
            "pageSize": 100,
            "sort": "LastUpdatePostDate:desc",
            "filter.advanced": advanced,
            "fields": FIELDS,
        }
        if query:
            params["query.term"] = query
        cache_key = sha256(stamp.encode()).hexdigest()
        cache = store.home / "ct-cache" / cache_key if resume else Path(work) / "fetch"
        client = SourceClient(cache)
        receipts, seen, received = [], set(), 0
        cap = 200 if parent else 10
        with closing(catalog.create(file)) as db:
            old_names, molecules, references = {}, {}, {}
            if parent:
                job.progress("Копирование предыдущего выпуска")
                with catalog.read(parent) as prior:
                    if catalog.models(prior):
                        raise Problem("Нельзя пересчитать рейтинги на сокращённой выборке.")
                    for mid, label, raw in prior.execute("SELECT id,display,identity_data FROM molecule"):
                        old_names[mid] = label
                        ref = json.loads(raw).get("name_reference")
                        if ref:
                            references[label] = ref
                    db.executemany(
                        "INSERT INTO study VALUES (?,?,?,?,?,?,?)", prior.execute("SELECT * FROM study")
                    )
                    db.executemany("INSERT INTO link VALUES (?,?,?)", prior.execute("SELECT * FROM link"))
            token = None
            for n in range(cap):
                job.progress(
                    f"ClinicalTrials.gov · страница {n + 1} · {len(seen)} протоколов · "
                    f"{received / 1024**2:.1f} МиБ"
                )
                url = API + "studies?" + urlencode(params)
                snap = client.get(url)
                if snap.sha256 in receipts:
                    raise Problem("Реестр повторил страницу. Выпуск не заменён.")
                receipts.append(snap.sha256)
                raw = cache / sha256(url.encode()).hexdigest() / "response.json"
                received += raw.stat().st_size if raw.exists() else len(catalog.dump(snap.payload).encode())
                items = snap.payload["studies"]
                token = snap.payload.get("nextPageToken")
                if not items and (token or n):
                    raise Problem("Реестр вернул неполную выборку.")
                for study in items:
                    section = study["protocolSection"]
                    nct = section["identificationModule"]["nctId"]
                    latest = section["statusModule"].get("lastUpdatePostDateStruct", {}).get("date")
                    if nct in seen or latest and latest > stamp[:10]:
                        raise Problem("Несогласованные страницы ClinicalTrials.gov. Обнови выборку позже.")
                    seen.add(nct)
                    if parent:
                        db.execute("DELETE FROM link WHERE study=?", (nct,))
                        db.execute("DELETE FROM study WHERE id=?", (nct,))
                add(db, items, molecules)
                if not token:
                    break
                params["pageToken"] = token
            if parent and token:
                raise Problem(
                    "Больше 20 000 обновлений. База сохранена. Создай новую выборку или сузь запрос."
                )
            if not db.execute("SELECT 1 FROM link LIMIT 1").fetchone():
                raise Problem("В ответе нет лекарственных вмешательств. База осталась прежней.")
            if not parent:
                references = name_references(store, {r["name"] for r in molecules.values()}, stamp, job)
            from . import modelpack,analysis
            if analysis.shap_available() and stamp[:10]>=modelpack.manifest()["score_date"]:
                from .full_identity import sample
                sample(store,db,molecules,Path(work),stamp[:10],job.progress)
            aggregate(db, old_names, molecules, job, references)
            count = db.execute("SELECT count(*) FROM study").fetchone()[0]
            db.commit()
        if timestamp(Path(work) / "after") != stamp:
            raise Problem("ClinicalTrials.gov обновился во время загрузки. Повтори запрос для новой даты.")
        spec = dict(bytes=file.stat().st_size, sha256=digest(file))
        meta = dict(
            version=version,
            schema=catalog.SCHEMA,
            score_date=stamp[:10],
            data_timestamp=stamp,
            fetched_at=now.isoformat(),
            query=query,
            page_digests=receipts,
            sources=["ClinicalTrials.gov"],
            previous_version=previous.get("version"),
            filter=advanced,
            fields=FIELDS,
            incremental=incremental,
            changed_records=len(seen),
            records=count,
            reference_versions=sorted({v["version"] for v in references.values()}),
            truncated=previous.get("truncated", bool(parent or token)),
            license="Личная выборка · условия ClinicalTrials.gov. Исходно до 1 000 протоколов, "
            "без рейтингов. При дополнении сохраняются старые записи, вышедшие из поисковой выдачи. "
            "Для справочных соответствий V2 действуют условия источников связанного каталога.",
            bytes=received,
            installed_bytes=spec["bytes"],
            sha256=spec["sha256"],
            models=[],
            dependencies=[],
            files={file.name: spec},
        )
        return store.finish(folder, meta, job)

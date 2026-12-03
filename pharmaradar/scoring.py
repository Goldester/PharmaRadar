"""Inference from normalized local rows, without training or reading ranking CSVs."""
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3

import polars as pl
import numpy as np
from catboost import CatBoostClassifier
from phase_rank.features import aggregate,prepare_trials,ID,META
from phase_rank.multitarget.targets import phase_risk
from phase_rank.multitarget.registry_targets import ACTIVE,THERAPY,NEW,norm_status,categories
from phase_rank.multitarget.train_population import classify_displays,EXCLUDED_KINDS
from phase_rank.extract import NCT,RESULT
from . import catalog
from .training import TITLES,LEGACY,load
from .packages import Problem,digest
from .engine import weights


def fingerprint(value):
    return sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def classify(pairs,vocabulary):
    frame=pairs.filter(pl.col("primary_purpose").str.to_uppercase().is_in(THERAPY)).with_columns(norm_status())
    return frame,{kind:categories(frame,kind,vocabulary).select(ID).unique() for kind in NEW[2:]}


def features(folder,day):
    studies=pl.read_parquet(folder/"studies.parquet")
    links=pl.read_parquet(folder/"links.parquet")
    maximum=pl.read_parquet(folder/"maximum.parquet")
    matrix,_=aggregate(prepare_trials(studies,day),links,maximum,day)
    pairs=links.select(ID,NCT).join(studies,on=NCT,validate="m:1")
    frame,known=classify(pairs,pl.read_parquet(folder/"vocabulary.parquet"))
    prior=pl.read_parquet(folder/"categories.parquet")
    sets={k:pl.concat([known[k],prior.filter(pl.col("kind")==k).select(ID)]).unique() for k in NEW[2:]}
    sets["new_trial"]=sets["program_expansion"]=frame.select(ID).unique()
    sets["trial_stopped"]=frame.filter(pl.col("status").is_in(ACTIVE)).select(ID).unique()
    sets["results_posted"]=frame.filter(pl.col(RESULT).is_null() | (pl.col(RESULT)>day.isoformat())).select(ID).unique()
    eligible=classify_displays(matrix).filter(~pl.col("entity_kind").is_in(EXCLUDED_KINDS)).drop("entity_kind")
    return matrix,eligible,sets


def select(key,matrix,eligible,sets):
    if key==LEGACY:
        return matrix
    target=key.rsplit("_",1)[0]
    if target in sets:
        return eligible.join(sets[target],on=ID,how="semi")
    return eligible.filter(phase_risk(target))


def passport(folder,key,binding):
    meta=load(folder/"model.json")
    valid=load(folder/"validated.json")
    if (valid["passport"]!=digest(folder/"model.json") or valid["metrics"]!=digest(folder/"metrics.json")
           or meta.get("normalizer_version")!=2 or meta["source_sha256"]["cohort"]!=binding
           or key!=meta["target"]+"_"+str(meta["horizon_months"])+"m"):
        raise Problem("Каталог, целевое событие или версия весов не совместимы с данными.")
    meta["model_issued_on"]=valid["issued_on"]
    meta["training_date"]=meta["score_date"]
    meta["validation_sha256"]=valid["metrics"]
    return meta,folder/("molecule_phase_24m.cbm" if key==LEGACY else "model.cbm")


def predict(meta,cbm,rows,day):
    columns=meta["features"]
    if (meta["normalizer_version"]!=2 or meta["training_date"]>day.isoformat()
            or cbm.stat().st_size>32*1024**2 or digest(cbm)!=meta["model_sha256"]
            or [c for c in rows.columns if c not in META]!=columns
            or not all(rows.schema[k].is_numeric() for k in columns)
            or not len(rows) or rows[ID].n_unique()!=len(rows) or rows["as_of"].unique().to_list()!=[day]):
        raise Problem("Нарушена схема признаков, дата, набор ID или целостность модели.")
    model=CatBoostClassifier().load_model(str(cbm))
    if model.feature_names_!=columns:
        raise Problem("Порядок признаков в весах отличается от панели.")
    x=rows.select(columns).to_numpy().astype(np.float32)
    values=model.predict_proba(x,thread_count=4)[:,1]
    if not np.isfinite(values).all():
        raise Problem("Модель вернула некорректные значения.")
    return rows.select(ID,"display").with_columns(pl.Series("score",values)).sort(
        ["score",ID],descending=[True,False]).with_row_index("rank",offset=1)


def score(base,folder,info,keys,emit):
    day=date.fromisoformat(info["score_date"])
    emit("Пересчитываю признаки из локальных протоколов и связей V2")
    matrix,eligible,sets=features(folder,day)
    if list(matrix.columns)[len(META):]!=info["features"]:
        raise Problem("Несовместимая схема панели.")
    folders=weights(base)
    db=sqlite3.connect(folder/"catalog.sqlite")
    try:
        original={m["artifact"]:m for m in catalog.models(db)}
        for i,key in enumerate(keys):
            emit(f"{i+1}/{len(keys)} · {TITLES[key]} · {len(matrix):,} веществ до отбора")
            if (folders[key]/"validated.json").exists():
                meta,cbm=passport(folders[key],key,info["cohort"])
            elif key in original:
                meta,cbm=original[key].copy(),folder/(key+".cbm")
            else:
                raise Problem("Нет проверенных локальных весов для выбранной модели.")
            rows=select(key,matrix,eligible,sets)
            ranked=predict(meta,cbm,rows,day)
            target=meta["target"]
            series=fingerprint([key,meta["model_sha256"],info["cohort"],meta["features"],info["pipeline"]])
            ident=f"catboost_{key}_v2_{series[:16]}"
            if key in original:
                for table,col in (("score","model"),("model","id")):
                    db.execute(f"DELETE FROM {table} WHERE {col}=?",(original[key]["model_id"],))
            if cbm!=folder/(key+".cbm"):
                shutil.copyfile(cbm,folder/(key+".cbm"))
            rows.write_parquet(folder/(key+".parquet"))
            meta={k:meta[k] for k in ("score_kind","score_interpretation","horizon_months","target",
                "target_definition","risk_set","model_issued_on","training_date","model_sha256",
                "validation_sha256","features","source_sha256")}
            meta.update(schema="pharmaradar.target_ranking.v1",series_kind="local_inference",series=series,
                model_id=ident,identity_namespace="pharmaradar.mira.v2",artifact=key,score_date=str(day),
                issued_on=date.today().isoformat(),normalizer="MIRA 26.09 + V2",normalizer_version=2,
                financial_input_eligible=False,ranking_rows=len(ranked),title=TITLES[key],risk=target=="trial_stopped",
                experimental=target in {"new_mesh_condition","new_therapy_area"},
                sha256=dict(model=meta["model_sha256"],features=digest(folder/(key+".parquet")),
                            ranking=sha256(ranked.write_csv().encode()).hexdigest()))
            db.execute("INSERT INTO model VALUES(?,?)",(ident,catalog.dump(meta)))
            db.executemany("INSERT INTO score VALUES(?,?,?,?,?)",((ident,*r) for r in ranked.iter_rows()))
        if db.execute("SELECT 1 FROM score s LEFT JOIN molecule m ON m.id=s.molecule WHERE m.id IS NULL LIMIT 1").fetchone():
            raise Problem("Рейтинг содержит неизвестный ID.")
        db.commit()
        return [m["model_id"] for m in catalog.models(db)]
    finally:
        db.close()

"""Pre-specified expanding-window evaluation, final model and reproducible inference."""
import argparse
from collections import defaultdict
from datetime import date
import importlib.metadata
import json
import os
from pathlib import Path

os.environ.setdefault("POLARS_MAX_THREADS","3")
os.environ.setdefault("OPENBLAS_NUM_THREADS","1")
os.environ.setdefault("OMP_NUM_THREADS","4")
from catboost import CatBoostClassifier, Pool
import numpy as np
import polars as pl
from sklearn.metrics import average_precision_score, roc_auc_score

from .extract import PACKAGE, sha, write_json


OUT = PACKAGE / "artifacts"
PARAMS = dict(iterations=300,depth=5,learning_rate=0.055,l2_leaf_reg=6,loss_function="Logloss",
              random_seed=4281,thread_count=4,verbose=False,allow_writing_files=False,task_type="CPU")
METHODS = ["catboost","phase_recency","recency","activity","constant"]


def matrix(frame, features):
    return frame.select(features).to_numpy().astype(np.float32,copy=False)


def fit(frame, features):
    model = CatBoostClassifier(**PARAMS)
    model.fit(Pool(matrix(frame,features),label=frame["y"].to_numpy(),feature_names=features))
    return model


def phase_cells(df):
    age = df["days_since_last_post"].to_numpy()
    return list(zip(df["baseline_phase"].to_numpy(),np.searchsorted([180,365,730,1825],age),
                    (df["posts_730d"].to_numpy()>1).astype(int)))


def baselines(train,test):
    y = train["y"].to_numpy()
    prior = float(y.mean())
    cells = defaultdict(lambda:[0,0])
    for k,t in zip(phase_cells(train),y):
        cells[k][0] += int(t)
        cells[k][1] += 1
    rates = [(cells[k][0]+20*prior)/(cells[k][1]+20) for k in phase_cells(test)]
    return dict(phase_recency=np.array(rates), recency=-test["days_since_last_post"].to_numpy().astype(float),
                activity=test["posts_730d"].to_numpy().astype(float), constant=np.full(len(test),prior))


def top_hits(y, score, k):
    # Expected hits when the last slot cuts a tied group, including the constant/random queue.
    k=min(k,len(y))
    threshold=np.partition(score,-k)[-k]
    above=score>threshold
    return float(y[above].sum()+(k-above.sum())*y[score==threshold].mean())


def metrics(y, score):
    y,score = np.asarray(y),np.asarray(score)
    pos=int(y.sum())
    return dict(n=len(y),positive=pos,prevalence=float(y.mean()),
                ap=float(average_precision_score(y,score)) if pos else None,
                roc_auc=float(roc_auc_score(y,score)) if 0<pos<len(y) else None,
                hits20=top_hits(y,score,20),hits100=top_hits(y,score,100),
                recall100=top_hits(y,score,100)/pos if pos else None)


def family(name):
    if name in {"phase_early1","phase_1","phase_2","phase_3","unknown_phase","mixed_phase",
                "current_max_phase","baseline_phase","unknown_phase_fraction"}:
        return "phase"
    if any(x in name for x in ["sponsor","lead","collaborat"]):
        return "sponsors"
    if any(x in name for x in ["countr","sites","multinational","geography","us_trials","china_trials","japan_trials"]):
        return "geography"
    if any(x in name for x in ["indication","healthy_volunteer","oncology","metabolic","cardiovascular","neurology","infection"]):
        return "indications"
    if any(x in name for x in ["results","result_delay","reported_","sae_","statistical_analysis"]):
        return "results"
    if any(x in name for x in ["enrollment","patients","largest_trial","age_years","pediatric","older_adults"]):
        return "patients"
    if name.startswith("stop") or name in {"withdrawn","terminated","suspended"}:
        return "discontinuation"
    if name in {"completed","completed_fraction","recruiting","recruiting_fraction","not_yet_recruiting",
                "active_not_recruiting","enrolling_by_invitation"}:
        return "status"
    if name=="trials" or any(x in name for x in ["days_","_post","posts_","study_age","updates_","duration","primary_completed"]):
        return "time_and_volume"
    return "design"


def permutation(model,test,features):
    x,y=matrix(test,features),test["y"].to_numpy()
    base=average_precision_score(y,model.predict_proba(x,thread_count=4)[:,1])
    result=[]
    for group in sorted({family(k) for k in features}):
        cols=[i for i,k in enumerate(features) if family(k)==group]
        drops=[]
        for seed in range(5):
            order=np.random.default_rng(608+seed).permutation(len(y))
            changed=x.copy()
            changed[:,cols]=x[order][:,cols]
            pred=model.predict_proba(changed,thread_count=4)[:,1]
            drops.append(base-average_precision_score(y,pred))
        result.append(dict(family=group,mean_ap_drop=float(np.mean(drops)),sd=float(np.std(drops)),features=len(cols)))
    return sorted(result,key=lambda r:-r["mean_ap_drop"])


def bootstrap(test):
    # A single locked date contains one row per molecule. Resample the same rows for both methods.
    y,a,b=(test[k].to_numpy() for k in ["y","catboost","phase_recency"])
    rng=np.random.default_rng(7601)
    ap,deltas=[],[]
    for _ in range(400):
        idx=rng.integers(len(y),size=len(y))
        if not y[idx].any():
            continue
        a1=average_precision_score(y[idx],a[idx])
        ap.append(a1)
        deltas.append(a1-average_precision_score(y[idx],b[idx]))
    return {"unit":"molecule at the last holdout date","n":len(ap),
            "catboost_ap_ci95":np.quantile(ap,[0.025,0.975]).tolist(),
            "paired_ap_delta_vs_phase_recency_ci95":np.quantile(deltas,[0.025,0.975]).tolist()}


def rank(model,frame,features):
    scores=model.predict_proba(matrix(frame,features),thread_count=4)[:,1]
    return (frame.select("as_of","molecule_id","display","baseline_phase","trials","days_since_last_post")
            .with_columns(pl.Series("score",scores)).sort(["score","molecule_id"],descending=[True,False])
            .with_row_index("rank",offset=1))


def run(folder, sensitivity_only=False):
    registry=json.loads((folder/"cohort.json").read_bytes())
    if registry["panel_sha256"]!=sha(folder/"panel.parquet"):
        raise ValueError("Panel checksum mismatch")
    frame=pl.read_parquet(folder/"panel.parquet")
    features=registry["features"]
    excluded={"as_of","display","molecule_id","horizon_end","mature","event_nct","event_posted","event_phase","original_version_hit","y"}
    if (set(features)!=set(frame.columns)-excluded or len(features)!=len(set(features))
            or any(not frame.schema[k].is_numeric() for k in features)):
        raise ValueError("Feature contract mismatch")
    observed=frame.filter(pl.col("mature"))
    dates=sorted(observed["as_of"].unique())
    folds,predictions=[],[]
    for d in dates:
        train=observed.filter(pl.col("horizon_end")<=d)
        if train.is_empty():
            continue
        if train["as_of"].max()>=d or train["horizon_end"].max()>d:
            raise ValueError("Immature training labels")
        test=observed.filter(pl.col("as_of")==d)
        model=fit(train,features)
        scores=baselines(train,test)
        scores["catboost"]=model.predict_proba(matrix(test,features),thread_count=4)[:,1]
        preds=(test.select("molecule_id","as_of","baseline_phase","trials","days_since_last_post","y",
                           "original_version_hit","event_nct","event_posted")
               .with_columns(*[pl.Series(k,v) for k,v in scores.items()],
                             pl.col("molecule_id").is_in(train["molecule_id"].unique().implode()).alias("in_train")))
        predictions.append(preds)
        y=test["y"].to_numpy()
        entry=dict(as_of=d.isoformat(),train_n=len(train),train_molecules=train["molecule_id"].n_unique(),
            train_positive=int(train["y"].sum()),train_cutoffs=[x.isoformat() for x in sorted(train["as_of"].unique())],
            train_labels_through=train["horizon_end"].max().isoformat(),
            methods={k:metrics(y,scores[k]) for k in METHODS})
        folds.append(entry)
        print(d, "train", len(train),"test",len(y),"positive",int(y.sum()),"AP",round(entry["methods"]["catboost"]["ap"],4),flush=True)
    if not predictions:
        raise ValueError("No validation date with fully matured training labels")
    preds=pl.concat(predictions)
    last=predictions[-1]
    macro={method:{met:float(np.mean([f["methods"][method][met] for f in folds])) for met in
                        ["ap","roc_auc","hits20","hits100","recall100"]} for method in METHODS}
    slices={}
    masks={"unseen_molecule":~pl.col("in_train"),"seen_molecule":pl.col("in_train"),
           "recent_2y":pl.col("days_since_last_post")<=730,"dormant_2y":pl.col("days_since_last_post")>730}
    if not sensitivity_only:
        evidence=pl.read_parquet(folder/"identity_coverage_by_date.parquet").filter(pl.col("as_of")==dates[-1])
        last=last.join(evidence,on=["as_of","molecule_id"],how="left",validate="1:1")
        if last["mira_protocols"].null_count():
            raise ValueError("Missing dated identity audit")
        masks.update({"chembl":pl.col("molecule_id").str.starts_with("CHEMBL"),
                      "legacy_id":pl.col("molecule_id").str.starts_with("M-"),
                      "primary_only":pl.col("fallback_protocols")==0,
                      "fallback_only":pl.col("mira_protocols")==0,
                      "mixed_identity":(pl.col("mira_protocols")>0)&(pl.col("fallback_protocols")>0)})
    masks.update({f"phase_{p}":pl.col("baseline_phase")==p for p in (0.5,1.,2.,3.)})
    for name,mask in masks.items():
        sample=last.filter(mask)
        if sample.height:
            slices[name]={k:metrics(sample["y"],sample[k]) for k in ["catboost","phase_recency"]}
    metrics_doc=dict(parameters=PARAMS,folds=folds,macro=macro,locked_slices=slices,
        strict_first_version={k:metrics(last["original_version_hit"],last[k]) for k in METHODS},
        locked_date=folds[-1]["as_of"], bootstrap=bootstrap(last))
    if sensitivity_only:
        write_json(folder/"metrics.json",metrics_doc)
        return
    importance=permutation(model,test,features)
    locked_importance=model.get_feature_importance().tolist()
    latest=frame["as_of"].max()
    train=observed.filter(pl.col("horizon_end")<=latest)
    model=fit(train,features)
    model.save_model(str(folder/"molecule_phase_24m.cbm"))
    schema=dict(features=features,feature_families={k:family(k) for k in features},
                training_labels_through=train["horizon_end"].max().isoformat(),score_date=latest.isoformat(),
                training_rows=len(train),training_molecules=train["molecule_id"].n_unique(),training_positive=int(train["y"].sum()),
                model_sha256=sha(folder/"molecule_phase_24m.cbm"),panel_sha256=registry["panel_sha256"],
                packages={k:importlib.metadata.version(k) for k in ["catboost","scikit-learn","numpy","polars","pyarrow","pandas"]})
    write_json(folder/"model.json",schema)
    ranks=rank(model,frame.filter(pl.col("as_of")==latest),features)
    ranks.write_csv(folder/"latest_ranking.csv",include_bom=True)
    preds.write_parquet(folder/"validation_predictions.parquet")
    by_feature=pl.DataFrame({"feature":features,"family":[family(k) for k in features],
        "locked_model_importance":locked_importance,"final_model_importance":model.get_feature_importance().tolist()})
    by_feature.sort("locked_model_importance",descending=True).write_csv(folder/"feature_importance.csv")
    write_json(folder/"metrics.json",{**metrics_doc,"permutation_locked":importance})


def score(folder,panel,day,out):
    info=json.loads((folder/"model.json").read_bytes())
    if day<date.fromisoformat(info["training_labels_through"]):
        raise ValueError("Date precedes maturity of this model's training labels; use saved walk-forward predictions")
    if sha(folder/"molecule_phase_24m.cbm")!=info["model_sha256"]:
        raise ValueError("Model checksum mismatch")
    rows=pl.scan_parquet(panel).filter(pl.col("as_of")==day).collect()
    if rows.is_empty() or rows["molecule_id"].n_unique()!=rows.height:
        raise ValueError("Missing date or duplicate molecule/date")
    model=CatBoostClassifier()
    model.load_model(str(folder/"molecule_phase_24m.cbm"))
    if model.feature_names_!=info["features"]:
        raise ValueError("Model feature order differs from schema")
    rank(model,rows,info["features"]).write_csv(out,include_bom=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=["fit","score"])
    cli.add_argument("--folder",type=Path,default=OUT)
    cli.add_argument("--sensitivity-only",action="store_true")
    cli.add_argument("--panel",type=Path)
    cli.add_argument("--date",type=date.fromisoformat)
    cli.add_argument("--out",type=Path)
    a=cli.parse_args()
    if a.action=="fit":
        run(a.folder,a.sensitivity_only)
    elif a.date and a.out:
        score(a.folder,a.panel or a.folder/"panel.parquet",a.date,a.out)
    else:
        cli.error("score requires --date and --out")

"""Run the published MIRA spelling mapper for new registry inputs outside the dated AACT vocabulary."""
import hashlib
import json


def extra_decisions(labels, engine, root):
    from radar.editions.locking import exclusive_run
    labels=sorted(set(labels))
    if not labels:
        return {}
    stamp=hashlib.sha256(json.dumps([engine,labels],ensure_ascii=False).encode()).hexdigest()
    work=root/"tmp/registry-alias-mira"/stamp
    with exclusive_run(work):
        return map_batch(labels,engine,root,work)


def map_batch(labels, engine, root, work):
    import polars as pl
    from phase_rank.extract import sha, write_json
    import os
    import sys

    decisions=work/"historical_mira.parquet"
    report=work/"historical_mira.json"
    if report.is_file() and decisions.is_file():
        receipt=json.loads(report.read_bytes())
        ner=work/"historical_mira_ner.parquet"
        if (receipt.get("engine")==engine and sha(decisions)==receipt.get("decisions_sha256") and ner.is_file() and
                receipt.get("ner_evidence",{}).get("artifact_sha256")==sha(ner)):
            data=pl.read_parquet(decisions,columns=["label","typed_ids"])
            if data["label"].to_list()==labels and not data["typed_ids"].null_count():
                return dict(data.iter_rows())
    # Spark on Windows requires a usable local temp directory, including in profiles with non-ASCII names.
    temp=work/"temp"
    temp.mkdir(exist_ok=True)
    sys.path.insert(0,str(root/"Mira"))
    from run import identity
    from runtime import config
    from phase_rank.historical_mira import map_all
    if identity(config())!=engine:
        raise ValueError("Supplementary decisions must use the pinned MIRA engine")
    spelling=work/"mira_spellings.parquet"
    if not spelling.exists():
        pl.DataFrame({"label":labels}).write_parquet(spelling)
    if pl.read_parquet(spelling)["label"].to_list()!=labels:
        raise ValueError("Supplementary spelling inventory mismatch")
    write_json(work/"mira_inventory.json",dict(queries=len(labels),spellings_sha256=sha(spelling)))
    previous={k:os.environ.get(k) for k in ("TEMP","TMP","TMPDIR")}
    try:
        os.environ.update({k:str(temp) for k in previous})
        map_all(work,work,assets=root)
    finally:
        for k,value in previous.items():
            if value is None:
                os.environ.pop(k,None)
            else:
                os.environ[k]=value
    receipt=json.loads((work/"historical_mira.json").read_bytes())
    decisions=work/"historical_mira.parquet"
    if receipt["engine"]!=engine or sha(decisions)!=receipt["decisions_sha256"]:
        raise ValueError("Unverified supplementary MIRA output")
    return dict(pl.read_parquet(decisions,columns=["label","typed_ids"]).iter_rows())

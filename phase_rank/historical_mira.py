"""Run the pinned primary MIRA entity mapper on the complete dated AACT medication vocabulary."""
import argparse
import json
from pathlib import Path
import sys
import uuid
from unittest.mock import patch
import zipfile

from .extract import ARCHIVES, CACHE, NCT, PACKAGE, ROOT, TYPED, check_unique, sha, table, tag, write_json
import polars as pl


def inventory(archives,cache,out):
    manifest=json.loads((PACKAGE/"archives.json").read_bytes())
    out.mkdir(parents=True,exist_ok=True)
    forms=[]
    sources=[]
    for spec in manifest:
        stamp=spec["date"].replace("-","")
        path=archives/(stamp+"_flat.zip")
        if path.stat().st_size!=spec["size_bytes"] or sha(path)!=spec["sha256"]:
            raise ValueError(f"Source archive mismatch: {stamp}")
        with zipfile.ZipFile(path) as z:
            meds=table(z,"interventions","id intervention_type name").filter(tag("intervention_type").is_in(TYPED))
            meds=meds.rename({"id":"intervention_id"})
            aliases=table(z,"intervention_other_names","intervention_id name").drop_nulls("name").join(
                meds.select(NCT,"intervention_id"),on=[NCT,"intervention_id"],how="semi")
            aliases=aliases.filter(pl.col("name").str.strip_chars()!="").unique().sort(NCT,"intervention_id","name")
            alias_dir=cache/"aliases"
            alias_dir.mkdir(parents=True,exist_ok=True)
            alias_path=alias_dir/(stamp+".parquet")
            aliases.write_parquet(alias_path)
            counts={}
            for field,df in [("primary",meds),("alias",aliases)]:
                raw=(df.select(pl.col("name").alias("raw")).drop_nulls()
                     .filter(pl.col("raw").str.strip_chars()!="").unique())
                counts[field]=raw.height
                forms.append(raw.with_columns(pl.lit(spec["date"]).alias("snapshot"),pl.lit(field).alias("field")))
            sources.append(dict(date=spec["date"],sha256=spec["sha256"],alias_sha256=sha(alias_path),**counts))
    spellings=(pl.concat(forms).group_by("raw","field").agg(pl.col("snapshot").min().alias("first_seen"),
               pl.col("snapshot").max().alias("last_seen"),pl.len().alias("snapshots"))
               .with_columns(pl.col("raw").str.to_lowercase().alias("label")).sort("raw","field"))
    spellings.write_parquet(out/"mira_spellings.parquet")
    labels=spellings["label"].unique().sort()
    write_json(cache/"mira_inventory.json",dict(snapshots=sources,queries=len(labels),
        raw_spellings=spellings["raw"].n_unique(),primary=spellings.filter(pl.col("field")=="primary")["label"].n_unique(),
        alias=spellings.filter(pl.col("field")=="alias")["label"].n_unique(),spellings_sha256=sha(out/"mira_spellings.parquet")))
    print(f"AACT: {len(labels):,} unique primary and alias inputs from {len(sources)} verified archives",flush=True)


def attach_ner_evidence(out,cache_file):
    """Publish the engine's actual extracted mentions for dictionary misses, with their original query keys."""
    meta=json.loads((out/"historical_mira.json").read_bytes())
    if not cache_file or not cache_file.is_file():
        raise ValueError("A cache written by this historical NER run is required")
    expected="historical_ner_"+meta["engine"][:16]+"_"+meta["spellings_sha256"][:16]
    if not cache_file.stem.startswith(expected):
        raise ValueError("NER cache belongs to a different engine/input generation")
    received=pl.read_parquet(cache_file,columns=["query_label","extracted_drugs"]).rename({"query_label":"label"}).sort("label")
    check_unique(received,["label"])
    decisions=pl.read_parquet(out/"historical_mira.parquet",columns=["label","raw_ids","typed_ids"])
    if received.join(decisions,on="label",how="anti").height:
        raise ValueError("Unexpected NER input")
    dictionary=decisions.join(received.select("label"),on="label",how="anti")
    if dictionary.filter(pl.col("raw_ids").list.len()==0).height:
        raise ValueError("Unresolved dictionary label skipped by NER")
    received.write_parquet(out/"historical_mira_ner.parquet")
    meta["ner_evidence"]=dict(attempted=received.height,dictionary_resolved=dictionary.height,
        source_sha256=sha(cache_file),artifact_sha256=sha(out/"historical_mira_ner.parquet"))
    write_json(out/"historical_mira.json",meta)
    print("Verified MIRA dictionary/NER partition:",meta["ner_evidence"],flush=True)


def map_all(cache,out,fresh=False,*,assets=None):
    root = assets or ROOT
    sys.path.insert(0,str(root/"Mira"))
    from runtime import config, configure_hashing, inference, spark_session
    from run import identity
    from validate_entities import vocabulary
    cfg=config()
    configure_hashing(cfg)
    from mira.utils.mapping import map_entities
    from ontoma import OnToma
    from ontoma.ner import drug
    inv=json.loads((cache/"mira_inventory.json").read_bytes())
    if sha(out/"mira_spellings.parquet")!=inv["spellings_sha256"] or cfg["chembl_curation"]:
        raise ValueError("Unverified input or a study-specific curation configuration")
    arg=(pl.read_parquet(out/"mira_spellings.parquet",columns=["label"]).unique().sort("label")
         .with_columns(pl.col("label").alias("drugFromSource"),pl.lit(None,pl.String).alias("diseaseFromSource")))
    check_unique(arg,["label"])
    if arg.height!=inv["queries"]:
        raise ValueError("Inventory lost names")
    signature=identity(cfg)
    previous=out/"historical_mira.json"
    target=out/"historical_mira.parquet"
    if not fresh and previous.is_file() and target.is_file():
        receipt=json.loads(previous.read_bytes())
        ner_artifact=out/"historical_mira_ner.parquet"
        if (receipt.get("engine")==signature and receipt.get("spellings_sha256")==inv["spellings_sha256"]
                and receipt.get("decisions_sha256")==sha(target) and receipt.get("queries")==arg.height
                and ner_artifact.is_file() and receipt.get("ner_evidence",{}).get("artifact_sha256")==sha(ner_artifact)):
            labels=pl.read_parquet(target,columns=["label"])["label"]
            if labels.to_list()==arg["label"].to_list():
                print(f"All {len(labels):,} completed MIRA decisions verified from the existing run",flush=True)
                return
    ref=root/"Mira/data"/cfg["release"]
    cache=cache.resolve()
    ner_cache=cache/("historical_ner_"+signature[:16]+"_"+inv["spellings_sha256"][:16]+"_"+uuid.uuid4().hex[:8]+".parquet")
    print(f"Submitting all {arg.height:,} inputs to mira.utils.mapping.map_entities; engine {signature}",flush=True)
    # Small incremental batches should not reserve the historical 8 GiB heap
    # alongside CUDA. This changes scheduling only, not the pinned mapper.
    if assets is not None and arg.height <= 10000:
        cfg={**cfg, "spark_driver_memory":"2g", "spark_threads":min(2,cfg["spark_threads"])}
        if identity(cfg)!=signature:
            raise ValueError("Resource configuration changed the mapper identity")
    spark=spark_session(cfg)
    try:
        def reference(name):
            return spark.read.parquet(*(p.as_uri() for p in sorted((ref/name).glob("*.parquet"))))
        disease_index,drug_index=reference("disease"),reference("drug_molecule")
        original_map=OnToma.map_entities
        def persist(owner,*args,**kwargs):
            return original_map(owner,*args,**kwargs).cache()
        with inference(cfg) as hardware, patch.object(OnToma,"map_entities",persist):
            factory=drug.create_ner_pipeline
            def windowed(*args,**kwargs):
                ner=factory(*args,**kwargs)
                ner.tokenizer.model_max_length=min(512,ner.tokenizer.model_max_length)
                options,_,_=ner._sanitize_parameters(stride=64,aggregation_strategy="max")
                ner._preprocess_params.update(options)
                return ner
            with patch.object(drug,"create_ner_pipeline",windowed):
                result=map_entities(spark,arg,disease_index,drug_index,ner_extract_drug=True,
                                    ner_batch_size=cfg["ner_batch_size"],ner_cache_path=ner_cache.as_posix())
    finally:
        spark.stop()
    decisions=result.group_by("label").agg(pl.col("drugId").drop_nulls().unique().sort().alias("raw_ids"))
    valid=vocabulary(cfg,"drug")
    decisions=decisions.with_columns(pl.col("raw_ids").list.eval(pl.element().filter(pl.element().is_in(valid))).alias("typed_ids"),
                          pl.col("raw_ids").list.eval(pl.element().filter(~pl.element().is_in(valid))).alias("invalid_ids")).sort("label")
    all_dictionary=(not decisions.filter(pl.col("raw_ids").list.len()==0).height and
                    (not ner_cache.exists() or pl.scan_parquet(ner_cache).select(pl.len()).collect().item()==0))
    if (decisions["label"].to_list()!=arg["label"].to_list() or decisions["typed_ids"].null_count()
            or not hardware.get("models") and not all_dictionary):
        raise ValueError("Incomplete MIRA run")
    if all_dictionary and not ner_cache.exists():
        pl.DataFrame(schema={"query_label":pl.String,"extracted_drugs":pl.List(pl.String)}).write_parquet(ner_cache)
    tmp=target.with_suffix(".partial.parquet")
    decisions.write_parquet(tmp)
    tmp.replace(target)
    write_json(out/"historical_mira.json",dict(**inv,engine=signature,release=cfg["release"],mira_commit=cfg["mira_commit"],
        ontoma_commit=cfg["ontoma_commit"],adapter="mira.utils.mapping.map_entities",inference=hardware,
        confirmed=decisions.filter(pl.col("typed_ids").list.len()>0).height,
        empty_after_validation=decisions.filter(pl.col("typed_ids").list.len()==0).height,
        multiple_typed_ids=decisions.filter(pl.col("typed_ids").list.len()>1).height,
        invalid_assignments=int(decisions["invalid_ids"].list.len().sum()),decisions_sha256=sha(target)))
    attach_ner_evidence(out,ner_cache)
    print(f"Published {len(decisions):,} explicit MIRA decisions; {target}",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action",choices=["inventory","map","all","ner-evidence"])
    cli.add_argument("--archives",type=Path,default=ARCHIVES)
    cli.add_argument("--cache",type=Path,default=CACHE)
    cli.add_argument("--out",type=Path,default=PACKAGE/"artifacts")
    cli.add_argument("--fresh",action="store_true",help="Force a new original MIRA run, including fresh NER inference")
    cli.add_argument("--ner-cache",type=Path,help="Exact engine-written file for recovering the NER audit after interruption")
    a=cli.parse_args()
    if a.action in {"inventory","all"}:
        inventory(a.archives,a.cache,a.out)
    if a.action in {"map","all"}:
        map_all(a.cache,a.out,a.fresh)
    if a.action=="ner-evidence":
        attach_ner_evidence(a.out,a.ner_cache)

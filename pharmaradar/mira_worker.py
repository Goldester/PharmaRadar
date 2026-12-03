"""Isolated runner for the pinned open-source MIRA drug mapper."""
import contextlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

def spark_session(cfg):
    import jdk4py
    import pyspark
    from pyspark.sql import SparkSession
    from ontoma import OnToma

    jar = next((ROOT).glob("spark-nlp-assembly-*.jar"))
    java = Path(jdk4py.JAVA_HOME)
    os.environ.update(JAVA_HOME=str(java), SPARK_LOCAL_IP="127.0.0.1",
                      SPARK_HOME=str(Path(pyspark.__file__).parent), PYSPARK_PYTHON=sys.executable)
    os.environ["PATH"] = str(java / "bin") + os.pathsep + os.environ["PATH"]
    scratch = ROOT / "work" / "spark"
    scratch.mkdir(parents=True, exist_ok=True)
    builder = SparkSession.builder.master(f"local[{cfg['spark_threads']}]").appName("PharmaRadar MIRA")
    options = {"spark.driver.memory": cfg["spark_driver_memory"],
               "spark.driver.host": "127.0.0.1", "spark.driver.bindAddress": "127.0.0.1",
               "spark.driver.extraClassPath": str(jar), "spark.executor.extraClassPath": str(jar),
               "spark.local.dir": scratch.as_posix(), "spark.sql.warehouse.dir": (scratch / "warehouse").as_uri(),
               "spark.ui.enabled": "false", "spark.ui.showConsoleProgress": "false",
               "spark.sql.shuffle.partitions": "24", "spark.sql.execution.arrow.pyspark.enabled": "true",
               "spark.sql.execution.arrow.pyspark.fallback.enabled": "false"}
    for key, value in options.items():
        builder = builder.config(key, value)
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("ERROR")
    if not OnToma._spark_nlp_available(spark):
        raise RuntimeError("Spark NLP assembly did not load")
    return spark


@contextlib.contextmanager
def inference(cfg):
    """Select CUDA through OnToma's existing device branch and measure real forward passes."""
    import torch
    from ontoma.ner import _pipelines, drug
    from unittest.mock import patch

    mode = cfg["device"]
    if mode not in {"auto", "cpu", "cuda"}:
        raise ValueError(f"Unknown device {mode}")
    if mode == "cuda" and not torch.cuda.is_available():
        raise RuntimeError("CUDA was requested but is unavailable in this PyTorch installation")
    native = _pipelines.get_device()
    device = {"auto": native, "cuda": 0, "cpu": -1}[mode]
    stats = {"upstream_auto_device": native, "configured_device": mode, "torch": str(torch.__version__),
             "cuda_runtime": torch.version.cuda, "models": {}}
    if device == 0:
        stats["gpu"] = torch.cuda.get_device_name(0)
        torch.cuda.reset_peak_memory_stats()
    original = drug.create_ner_pipeline

    def measured(*args, **kwargs):
        ner = original(*args, **kwargs)
        ner._batch_size = cfg["ner_batch_size"]
        name = kwargs["model_name"]
        metrics = stats["models"].setdefault(name, {"forward_batches": 0, "inputs": 0})

        def observe(module, inputs, output):
            logits = output.logits
            metrics["logits_device"] = str(logits.device)
            metrics["forward_batches"] += 1
            metrics["inputs"] += int(logits.shape[0])
            if mode == "cuda" and logits.device.type != "cuda":
                raise RuntimeError(f"{name} ran on {logits.device}")
        ner.model.register_forward_hook(observe)
        return ner

    class CheckedOutput:
        def write(self, value):
            if "NER batch failed:" in value:
                raise RuntimeError(value)
            return sys.__stdout__.write(value)

        def flush(self):
            sys.__stdout__.flush()

    old = Path.cwd()
    try:
        os.chdir(ROOT / "models")
        with (patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                                      "TOKENIZERS_PARALLELISM": "false"}),
              patch.object(_pipelines, "get_device", lambda: device),
              patch.object(drug, "create_ner_pipeline", measured),
              contextlib.redirect_stdout(CheckedOutput())):
            yield stats
    finally:
        if device == 0:
            stats["peak_allocated_bytes"] = torch.cuda.max_memory_allocated()
        os.chdir(old)


def main(root, dictionary, request):
    global ROOT
    ROOT = root
    # Only the two SHA-pinned source trees. No user plugins or network models.
    for name in ("mira", "OnToma"):
        tree, = root.glob(name + "-*/src")
        sys.path.insert(0, str(tree))
    import polars as pl
    from mira.utils.mapping import map_entities
    from ontoma import OnToma
    from ontoma.ner import drug

    cfg = dict(device="cpu", spark_threads=2, spark_driver_memory="2g", ner_batch_size=8)
    data = json.loads(request.read_bytes())
    arg = pl.DataFrame({"label": data["labels"]}).with_columns(
        pl.col("label").alias("drugFromSource"), pl.lit(None, pl.String).alias("diseaseFromSource"))
    spark = spark_session(cfg)
    nerfile = request.with_suffix(".parquet")
    try:
        def reference(name):
            return spark.read.parquet((dictionary / name / "00000000.parquet").as_uri())
        original = OnToma.map_entities
        def persist(owner, *a, **kw):
            return original(owner, *a, **kw).cache()
        with inference(cfg) as stats, patch.object(OnToma, "map_entities", persist):
            factory = drug.create_ner_pipeline
            def window(*a, **kw):
                ner = factory(*a, **kw)
                ner.tokenizer.model_max_length = min(512, ner.tokenizer.model_max_length)
                opts, _, _ = ner._sanitize_parameters(stride=64, aggregation_strategy="max")
                ner._preprocess_params.update(opts)
                return ner
            with patch.object(drug, "create_ner_pipeline", window):
                if data.get("probe"):
                    for make in (drug.create_biobert_drug_ner, drug.create_drugtemist_drug_ner):
                        make()(["aspirin tablet"])
                frame = map_entities(spark, arg, reference("disease"), reference("drug_molecule"),
                                     ner_extract_drug=True, ner_batch_size=8, ner_cache_path=nerfile.as_posix())
    finally:
        spark.stop()
    ids = set(pl.read_parquet(dictionary / "drug_molecule/00000000.parquet", columns=["id"])["id"])
    mentions = dict(pl.read_parquet(nerfile).select("query_label","extracted_drugs").iter_rows()) if nerfile.exists() else {}
    raw = frame.group_by("label").agg(pl.col("drugId").drop_nulls().unique().sort())
    result = {}
    for label, hits in raw.iter_rows():
        if not hits and label not in mentions:
            raise ValueError("Missing NER decision")
        result[label] = dict(ids=[i for i in hits if i in ids], excluded=[i for i in hits if i not in ids],
                             mentions=mentions.get(label))
    if set(result) != set(data["labels"]) or (mentions and not stats["models"]):
        raise ValueError("Incomplete MIRA response")
    request.with_suffix(".out").write_text(json.dumps(dict(rows=result, inference=stats)), "utf-8")


if __name__ == "__main__":
    main(*(Path(a).resolve() for a in sys.argv[1:]))



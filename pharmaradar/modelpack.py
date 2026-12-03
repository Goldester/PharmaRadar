"""Pinned inference release. No accounts, training archives or ranking files."""

from pathlib import Path

from .packages import Problem, digest
from .training import TITLES, LEGACY, load

ROOT = Path(__file__).parent / "v2"
SHA256 = "769222098be0332373bb4869a71ab8191823a6455c682784aac63b3194c13db5"


def members():
    names = {"encoder.json.gz", "results.json"}
    for key in TITLES:
        cbm = "molecule_phase_24m.cbm" if key == LEGACY else "model.cbm"
        names.update(key + "/" + f for f in (cbm, "model.json", "validated.json", "metrics.json"))
    return names


def manifest(root=ROOT, verify=False):
    file = root / "manifest.json"
    if not file.is_file() or digest(file) != SHA256:
        raise Problem("Повреждён паспорт пакета моделей. Распакуй PharmaRadar заново.")
    spec = load(file)
    if spec["files"].keys() != members() or spec["normalizer_version"] != 2:
        raise Problem("Неверный состав пакета моделей.")
    for name, sha in spec["files"].items():
        path = root / name
        if not path.is_file() or (verify and digest(path) != sha):
            raise Problem("Повреждён файл пакета V2 · " + name)
    return spec


def inference_weights(base, stage, folder, info, keys):
    """Prefer personal validated weights, then those in a restored snapshot.

    Only fill gaps with bundled weights bound to this exact cohort.
    Never rewrite personal weight mappings or imported snapshots.
    """
    from . import catalog, engine

    local = engine.weights(base)
    with catalog.read(folder) as db:
        saved = {m["artifact"] for m in catalog.models(db)}
    missing = {k for k in keys if k not in saved and not (local[k] / "validated.json").is_file()}
    if not missing:
        return base
    spec = manifest(verify=True)
    if any(spec[k] != info.get(k) for k in ("cohort", "pipeline", "identity", "features")):
        raise Problem("Комплект V2 не соответствует локальной панели или схеме признаков.")
    mapping = {k: str(ROOT if k in missing else local[k].parent) for k in keys}
    (stage / "weights.json").write_text(catalog.dump(mapping), encoding="utf8")
    return stage

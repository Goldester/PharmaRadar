"""CLI: python -m radar.commercial discover NCT... --cache ... --out ..."""
import argparse
import json
import sys
from pathlib import Path

from .discovery import discover
from .market import calculate
from .cashflow_engine import calculate as calculate_cashflow
from .sources import SourceClient
from .workflow import run_batch, load_manifest
from .report import render
from .manifest import from_shortlist
from .prices import search_prices, search_prices_all
from .competitors import build_competitor_report, render_competitors
from .review import reviewed_inputs
from .source_catalog import catalog
from .catboost import from_catboost, run_catboost_batch, render_catboost
from .dossier import (
    build_dossier, render_dossier, identity_approval_digest, candidate_approval_digest,
)
from .catboost_dossier import prepare_dossier_packet
from .evidence_triage import triage
from .molecule_dossier import auto_collect_molecule, collect_molecule, render_molecule
from .identity_resolution import resolve_molecule
from .ranking_views import load_series, ranking_view, rank_history
from .direct_review import prepare_direct_review


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("discover")
    d.add_argument("nct")
    d.add_argument("--cache", type=Path, required=True)
    d.add_argument("--offline", action="store_true")
    d.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    d.add_argument("--max-queries", type=int, default=10, choices=range(1, 17))
    d.add_argument("--focus-condition", help="Exact registered condition for a focused search")
    d.add_argument("--focus-alias", action="append", default=[], help="Explicit synonym; repeat for multiple aliases")
    d.add_argument("--out", type=Path, required=True)
    md = sub.add_parser("molecule-dossier", help="Collect a preliminary dossier by molecule, independent of rankings")
    md.add_argument("molecule")
    md.add_argument("--alias", action="append", default=[])
    md.add_argument("--indication")
    md.add_argument("--indication-alias", action="append", default=[])
    md.add_argument("--nct")
    md.add_argument("--ru-inn")
    md.add_argument("--comparator-inn", action="append", default=[])
    md.add_argument("--cache", type=Path, required=True)
    md.add_argument("--offline", action="store_true")
    md.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    md.add_argument("--max-indications", type=int, default=3, choices=range(1, 11))
    md.add_argument("--out", type=Path, required=True)
    md.add_argument("--html", type=Path, required=True)
    md.add_argument("--progress", action="store_true", help="Emit stage events as JSON lines on stderr")
    auto = sub.add_parser("auto-dossier", help="Resolve a name or identifier and collect a preliminary dossier")
    auto.add_argument("query")
    auto.add_argument("--cache", type=Path, required=True)
    auto.add_argument("--offline", action="store_true")
    auto.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    auto.add_argument("--max-indications", type=int, default=3, choices=range(1, 11))
    auto.add_argument("--out", type=Path, required=True)
    auto.add_argument("--html", type=Path, required=True)
    auto.add_argument("--progress", action="store_true")
    ident = sub.add_parser("resolve-molecule", help="Resolve names from ChEMBL and Russian registration evidence")
    ident.add_argument("query")
    ident.add_argument("--cache", type=Path, required=True)
    ident.add_argument("--offline", action="store_true")
    ident.add_argument("--out", type=Path, required=True)
    rv = sub.add_parser("ranking-view", help="Read the latest available dated ranking without refreshing it")
    rv.add_argument("--index", type=Path, help="Optional explicit dated ranking series index")
    rv.add_argument("--as-of", help="Requested date YYYY-MM-DD; defaults to today")
    rv.add_argument("--top", type=int, default=10)
    rv.add_argument("--out", type=Path, required=True)
    rh = sub.add_parser("ranking-history", help="Compare ranks on observed dates in a selected series")
    rh.add_argument("--index", type=Path, help="Optional explicit dated ranking series index")
    rh.add_argument("--start", required=True)
    rh.add_argument("--end", required=True)
    rh.add_argument("--top", type=int, default=10)
    rh.add_argument("--out", type=Path, required=True)
    dr = sub.add_parser("prepare-molecule-review", help="Replay a direct draft from its original cache; prepare pending financial review")
    dr.add_argument("draft", type=Path)
    dr.add_argument("--indication", required=True)
    dr.add_argument("--nct", required=True)
    dr.add_argument("--cache", type=Path, required=True)
    dr.add_argument("--page-size", type=int, choices=range(1, 51))
    dr.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("calculate")
    c.add_argument("inputs", type=Path)
    c.add_argument("--out", type=Path, required=True)
    cf = sub.add_parser("cashflow")
    cf.add_argument("model", type=Path)
    cf.add_argument("--out", type=Path, required=True)
    b = sub.add_parser("batch")
    b.add_argument("manifest", type=Path)
    b.add_argument("--cache", type=Path, required=True)
    b.add_argument("--offline", action="store_true")
    b.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    b.add_argument("--max-queries", type=int, default=10, choices=range(1, 16))
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--html", type=Path)
    m = sub.add_parser("manifest")
    m.add_argument("shortlist", type=Path)
    m.add_argument("--limit", type=int, default=10, choices=range(1, 11))
    m.add_argument("--out", type=Path, required=True)
    cm = sub.add_parser("catboost-manifest")
    cm.add_argument("ranking", type=Path)
    cm.add_argument("--limit", type=int, default=10, choices=range(1, 11))
    cm.add_argument("--out", type=Path, required=True)
    cb = sub.add_parser("catboost-batch")
    cb.add_argument("manifest", type=Path)
    cb.add_argument("--cache", type=Path, required=True)
    cb.add_argument("--offline", action="store_true")
    cb.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    cb.add_argument("--max-queries", type=int, default=5, choices=range(1, 16))
    cb.add_argument("--max-trials-per-molecule", type=int, default=2, choices=range(1, 6))
    cb.add_argument("--timeout", type=int, default=8, choices=range(1, 31))
    cb.add_argument("--workers", type=int, default=4, choices=range(1, 5))
    cb.add_argument("--out", type=Path, required=True)
    cb.add_argument("--html", type=Path)
    p = sub.add_parser("prices")
    p.add_argument("inn")
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    x = sub.add_parser("competitors")
    x.add_argument("inn")
    x.add_argument("--cache", type=Path, required=True)
    x.add_argument("--grls", type=Path)
    x.add_argument("--grls-manifest", type=Path)
    x.add_argument("--procurement-dir", type=Path)
    x.add_argument("--offline", action="store_true")
    x.add_argument("--out", type=Path, required=True)
    x.add_argument("--html", type=Path)
    s = sub.add_parser("sources")
    s.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("review")
    r.add_argument("discovery", type=Path)
    r.add_argument("decisions", type=Path)
    r.add_argument("--out", type=Path, required=True)
    ds = sub.add_parser("dossier")
    ds.add_argument("inputs", type=Path)
    ds.add_argument("--out", type=Path, required=True)
    ds.add_argument("--html", type=Path, required=True)
    pd = sub.add_parser("prepare-dossier")
    pd.add_argument("ranking", type=Path)
    pd.add_argument("batch", type=Path)
    pd.add_argument("--molecule-id", required=True)
    pd.add_argument("--nct", required=True)
    pd.add_argument("--cache", type=Path, required=True,
                    help="Use the same cache root as catboost-batch for snapshot replay")
    pd.add_argument("--offline", action="store_true")
    pd.add_argument("--page-size", type=int, default=20, choices=range(1, 51))
    pd.add_argument("--max-queries", type=int, default=16, choices=range(1, 17))
    pd.add_argument("--focus-condition", help="Exact registered condition for a focused search")
    pd.add_argument("--focus-alias", action="append", default=[])
    pd.add_argument("--out", type=Path, required=True)
    tr = sub.add_parser("triage-discovery", help="Index pending source candidates without changing the packet")
    tr.add_argument("inputs", type=Path)
    tr.add_argument("--focus-condition", required=True)
    tr.add_argument("--focus-alias", action="append", default=[])
    tr.add_argument("--out", type=Path, required=True)
    ig = sub.add_parser("identity-digest")
    ig.add_argument("inputs", type=Path)
    ig.add_argument("--out", type=Path, required=True)
    ag = sub.add_parser("approval-digest")
    ag.add_argument("inputs", type=Path)
    ag.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    def progress(event):
        if getattr(args, "progress", False):
            print(json.dumps(event, ensure_ascii=False, allow_nan=False), file=sys.stderr, flush=True)

    if args.command == "discover":
        result = discover(SourceClient(args.cache, args.offline),
                          args.nct.upper().strip(), args.page_size, args.max_queries,
                          **({"focus_condition": args.focus_condition, "focus_aliases": args.focus_alias}
                             if args.focus_condition is not None or args.focus_alias else {}))
    elif args.command == "molecule-dossier":
        result = collect_molecule(
            SourceClient(args.cache / "clinicaltrials", offline=args.offline),
            args.molecule, aliases=args.alias, indication=args.indication,
            indication_aliases=args.indication_alias, nct=args.nct, ru_inn=args.ru_inn,
            comparator_inns=args.comparator_inn, cache=args.cache, offline=args.offline,
            page_size=args.page_size, max_indications=args.max_indications, progress=progress,
        )
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_molecule(result), encoding="utf-8")
    elif args.command == "ranking-view":
        result = ranking_view(load_series(args.index), args.top, requested_date=args.as_of)
    elif args.command == "ranking-history":
        result = rank_history(load_series(args.index), args.start, args.end, args.top)
    elif args.command == "resolve-molecule":
        result = resolve_molecule(SourceClient(args.cache / "clinicaltrials", offline=args.offline), args.query)
    elif args.command == "auto-dossier":
        result = auto_collect_molecule(
            SourceClient(args.cache / "clinicaltrials", offline=args.offline),
            args.query, cache=args.cache, offline=args.offline, page_size=args.page_size,
            max_indications=args.max_indications, progress=progress,
        )
        progress({"stage": "render", "status": "started"})
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_molecule(result), encoding="utf-8")
        progress({"stage": "render", "status": "finished"})
    elif args.command == "prepare-molecule-review":
        draft = json.loads(args.draft.read_text(encoding="utf-8"))
        result = prepare_direct_review(
            draft, SourceClient(args.cache / "clinicaltrials", offline=True),
            args.indication, args.nct.upper().strip(), page_size=args.page_size,
        )
    elif args.command == "manifest":
        result = from_shortlist(args.shortlist, args.limit)
    elif args.command == "catboost-manifest":
        result = from_catboost(args.ranking, args.limit)
    elif args.command == "catboost-batch":
        payload = json.loads(args.manifest.read_text(encoding="utf-8"))
        result = run_catboost_batch(payload, args.cache, args.offline, args.page_size,
                                    args.max_queries, args.max_trials_per_molecule,
                                    timeout=args.timeout, workers=args.workers)
        if args.html:
            args.html.parent.mkdir(parents=True, exist_ok=True)
            args.html.write_text(render_catboost(result), encoding="utf-8")
    elif args.command == "prices":
        result = search_prices(args.inn, args.cache, args.offline)
    elif args.command == "competitors":
        kwargs = {}
        if args.grls:
            kwargs["grls_path"] = args.grls
        if args.grls_manifest:
            kwargs["grls_manifest"] = args.grls_manifest
        if args.procurement_dir:
            kwargs["procurement_dir"] = args.procurement_dir
        result = build_competitor_report(args.inn, args.cache, args.offline, **kwargs)
        if args.html:
            args.html.parent.mkdir(parents=True, exist_ok=True)
            args.html.write_text(render_competitors(result), encoding="utf-8")
    elif args.command == "sources":
        result = catalog()
    elif args.command == "review":
        result = reviewed_inputs(json.loads(args.discovery.read_text(encoding="utf-8")),
                                 json.loads(args.decisions.read_text(encoding="utf-8")))
    elif args.command == "batch":
        result = run_batch(load_manifest(args.manifest), args.cache, args.offline,
                           args.page_size, args.max_queries)
        if args.html:
            args.html.parent.mkdir(parents=True, exist_ok=True)
            args.html.write_text(render(result), encoding="utf-8")
    elif args.command == "cashflow":
        payload = json.loads(args.model.read_text(encoding="utf-8"))
        result = calculate_cashflow(payload)
    elif args.command == "dossier":
        payload = json.loads(args.inputs.read_text(encoding="utf-8"))
        result = build_dossier(payload)
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_dossier(result), encoding="utf-8")
    elif args.command == "prepare-dossier":
        batch = json.loads(args.batch.read_text(encoding="utf-8"))
        client = SourceClient(Path(args.cache) / "clinicaltrials", offline=args.offline)
        result = prepare_dossier_packet(
            args.ranking, batch, args.molecule_id, args.nct, client,
            page_size=args.page_size, max_queries=args.max_queries,
            **({"focus_condition": args.focus_condition, "focus_aliases": args.focus_alias}
               if args.focus_condition is not None or args.focus_alias else {}),
        )
    elif args.command == "triage-discovery":
        payload = json.loads(args.inputs.read_text(encoding="utf-8"))
        discovery = payload["candidate"]["discovery"] if "candidate" in payload else payload
        result = triage(discovery, args.focus_condition, args.focus_alias)
    elif args.command == "identity-digest":
        payload = json.loads(args.inputs.read_text(encoding="utf-8"))
        result = {"identity_approval_sha256": identity_approval_digest(payload)}
    elif args.command == "approval-digest":
        payload = json.loads(args.inputs.read_text(encoding="utf-8"))
        result = {"approved_input_sha256": candidate_approval_digest(payload)}
    else:
        payload = json.loads(args.inputs.read_text(encoding="utf-8"))
        result = calculate(payload["kind"], payload["inputs"])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2,
                                   allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

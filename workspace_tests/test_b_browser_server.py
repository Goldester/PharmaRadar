"""Test-only server and workbook checker for Playwright; never installed as a CLI.
Run from the repository root: python -m workspace_tests.test_b_browser_server serve
Only synthetic source results; real API, queue, ranking SQLite and XLSX routes.
"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import socket
import sys

from openpyxl import load_workbook
from pharmaradar import catalog
from pharmaradar.api import create_app
from pharmaradar.card_projection import COLS
from workspace_tests.test_b_card_projection import fixture

CASES = {
    "ралинепаг": ("PAH (synthetic)", "NCT00000001", [120,120,36,None,468,163800000]),
    "дупилумаб": ("Atopic Dermatitis (synthetic)", "NCT00000002", [1000,500,100,0,1300,123000]),
}
MODEL = {"model_id":"synthetic-model", "title":"Synthetic ranking", "target":"synthetic",
         "target_definition":"Test only", "horizon_months":12, "score_date":"2026-01-01",
         "issued_on":"2026-01-02", "model_sha256":"synthetic", "normalizer":"V2 synthetic",
         "risk_set":"test", "score_interpretation":"test only", "ranking_rows":3,
         "experimental":True, "risk":False, "score_kind":"ranking_score"}


def synthetic_collect(store, op, job):
    if op.kind != "commercial" or op.live:
        raise AssertionError("Only offline synthetic commercial requests are permitted")
    if op.query == "M-" + f"{2:032x}":
        raise ValueError("Synthetic source failure")
    name = {"M-" + f"{1:032x}":"ралинепаг", "M-" + f"{3:032x}":"дупилумаб"}.get(op.query,op.query)
    if name in ("цимелотан","юмифлоксан"):
        from workspace_tests.test_b_diagnostic_card import incomplete
        return incomplete(name,name=="цимелотан")
    if name not in CASES:
        raise ValueError("Unknown synthetic input")
    job.progress("Synthetic source result")
    result = fixture(name,*CASES[name])
    indication = result["indication_dossiers"][0]
    indication["preliminary_potential"]["indication_funnel"]["cohort_estimate"] = {
        "first_missing": "Synthetic target definition missing", "criteria_source": None}
    indication["market_research"] = {
        "usable_in_financial_model": False,
        "publications": [{"numeric_candidates": [{
            "id": "synthetic-observation", "raw_value": "25%", "unit_family": "percent",
            "metric": "clinical_eligibility", "search_scope": "RU_SEARCH", "status": "candidate",
            "source": {"sha256": "a"*64}, "usable_in_financial_model": False}]}]}
    result["test_fixture"] = True
    result["identity_resolution"] = {"status":"unique_source_candidate","query":name}
    # A second distinct indication tests selection and all-indication export.
    if name == "ралинепаг":
        second = fixture(name,"Second synthetic indication","NCT00000003",[30,15,0,None,0,0])
        result["indication_dossiers"].extend(second["indication_dossiers"])
    return result


def serve():
    import uvicorn
    root = Path(__file__).resolve().parents[1]
    assets = root / "pharmaradar" / "static"
    if not (assets / "index.html").is_file():
        raise RuntimeError("Missing packaged frontend: build and export/sync static first.")
    with TemporaryDirectory(prefix="pharmaradar-b-test-") as tmp:
        home = Path(tmp) / "home"; home.mkdir()
        folder = home / "synthetic"; folder.mkdir()
        (home / "active").write_text("synthetic", encoding="ascii")
        with closing(catalog.create(folder/"catalog.sqlite")) as db, db:
            db.execute("INSERT INTO model VALUES(?,?)",(MODEL["model_id"],catalog.dump(MODEL)))
            for rank,name in enumerate(("ралинепаг","synthetic failure","дупилумаб"),1):
                mid="M-"+f"{rank:032x}"
                catalog.insert_molecule(db,mid,name,1,0,[],[],{})
                db.execute("INSERT INTO score VALUES(?,?,?,?,?)",(MODEL["model_id"],rank,mid,name,.1))
        # Use exactly the production static selection. Only the collector is mocked.
        with patch("pharmaradar.commerce.run",side_effect=synthetic_collect):
            app=create_app(home)
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1",0));sock.listen(128)
                print(f"B_CARD_URL=http://127.0.0.1:{sock.getsockname()[1]}",flush=True)
                uvicorn.Server(uvicorn.Config(app,log_level="warning",lifespan="on")).run(sockets=[sock])


def check_workbook(path, projection_path):
    expected=json.loads(Path(projection_path).read_text(encoding="utf8"))
    rows=[r for card in expected["cards"] for r in card["rows"]]
    book=load_workbook(path)
    try:
        actual=list(book["Карточка"].values)
        assert actual[0]==COLS, actual[0]
        chunks={}
        if "Длинные поля" in book.sheetnames:
            for row,col,part,text in list(book["Длинные поля"].values)[1:]:
                chunks.setdefault((row,col),[]).append((part,text))
        rebuilt=[]
        for i,row in enumerate(actual[1:],2):
            rebuilt.append(tuple("".join(t for _,t in sorted(chunks[(i,col)])) if (i,col) in chunks else v for col,v in zip(COLS,row)))
        assert rebuilt==[tuple(r[k] if r[k]!="" else None for k in COLS) for r in rows], "XLSX differs from card JSON"
        assert not any(c.data_type=="f" for sheet in book for row in sheet for c in row), "Formula cell"
        print(f"XLSX parity: {len(rows)} rows")
    finally:
        book.close()


if __name__=="__main__":
    if sys.argv[1:] == ["serve"]:
        serve()
    elif len(sys.argv)==4 and sys.argv[1]=="check":
        check_workbook(sys.argv[2],sys.argv[3])
    else:
        raise SystemExit("Use serve or check <xlsx> <projection.json>")

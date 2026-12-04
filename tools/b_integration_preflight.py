"""Read-only integration preflight; no merge, checkout or push to shared refs."""
import argparse
import json
import subprocess
from pathlib import Path

BASE="61302632c9a8382a1c9d62ddb8bf2d13808d2055"
SOURCES="1e90795662060f1e8bfea3fe1e9cded274e9052f"
BACKEND="78ce29e73aceacd82d85cdc4269c4e6462bab627"

def git(*args):
    return subprocess.run(["git",*args],text=True,capture_output=True)

def checked(*args):
    p=git(*args)
    if p.returncode: raise RuntimeError(p.stderr or p.stdout)
    return p.stdout.strip()

def run(head):
    commits={"PR1":SOURCES,"PR2":BACKEND,"PR3":head}
    files={}
    for name,sha in commits.items():
        checked("cat-file","-e",sha+"^{commit}")
        if checked("merge-base",BASE,sha)!=BASE:
            raise RuntimeError(name+" is not descended from agreed base")
        files[name]=set(checked("diff","--name-only",BASE,sha).splitlines())
    report={"base":BASE,"heads":commits,"pairs":[]}
    for a,b in (("PR1","PR2"),("PR1","PR3"),("PR2","PR3")):
        p=git("merge-tree","--write-tree","--name-only","--messages",commits[a],commits[b])
        if p.returncode not in (0,1):raise RuntimeError(p.stderr or p.stdout)
        # merge-tree writes only disposable objects to this local clone; no refs.
        report["pairs"].append({"pair":[a,b],"shared_paths":sorted(files[a]&files[b]),
                                "status":"conflicts" if p.returncode else "clean",
                                "git_output":p.stdout,"stderr":p.stderr})
    return report

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--head",default=None)
    args=parser.parse_args()
    report=run(args.head or checked("rev-parse","HEAD"))
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    for pair in report["pairs"]:
        print(" + ".join(pair["pair"]),pair["status"])
        print(pair["git_output"])

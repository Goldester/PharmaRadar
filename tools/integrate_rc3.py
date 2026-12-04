"""Integrate pinned RC3 streams in a disposable CI checkout, never push refs."""
import ast
from pathlib import Path
import subprocess
import re

BASE="61302632c9a8382a1c9d62ddb8bf2d13808d2055"
SOURCES="1e90795662060f1e8bfea3fe1e9cded274e9052f"
BACKEND="b2d673ad25b5f48f975e1c777dcd9bbfc6991316"
CARD="e3ac13e52c32a74051c5df44ee39c539cd28965b"

def git(*args,check=True):
    p=subprocess.run(["git",*args],text=True,capture_output=True)
    if check and p.returncode: raise RuntimeError(p.stdout+"\n"+p.stderr)
    return p

def show(ref,path):return git("show",ref+":"+path).stdout
def write(path,s):Path(path).write_text(s,encoding="utf8")
def replace(s,a,b):
    if s.count(a)!=1:raise ValueError("Expected unique anchor: "+a[:160])
    return s.replace(a,b,1)
def section(s,a,b):return s[s.index(a):s.index(b,s.index(a)+len(a))]
def function(s,name):
    start=s.index("def "+name+"(")
    end=s.find("\ndef ",start+4)
    return s[start:] if end<0 else s[start:end]

def commerce():
    path="pharmaradar/commerce.py"
    a,b=show(SOURCES,path),show(BACKEND,path)
    b=replace(b,"market, therapy, labels","market, therapy, labels, ru_sources")
    b=replace(b,"        return identity(store, c, q, grls)","        from radar.commercial.registry_identity_hint import probe\n        return probe(c, identity(store, c, q, grls))")
    b=replace(b,"cohort_evidence.load_bundle(cache)","cohort_evidence.load_bundle(cache, statistics_root=store.home / \"official_statistics\")")
    addition=section(a,"    from radar.commercial import cohort_reference\n","    return out\n")
    old=function(b,"bundle")
    b=replace(b,old,replace(old,"    return out\n",addition+"    return out\n"))
    b=replace(b,function(b,"maps"),function(a,"maps")+"\n")
    cohort=section(a,"    from radar.commercial.cohort_discovery import discover as discover_cohorts\n","    target = hit.get")
    anchor='\n    target = hit.get("russian_inn_candidate") or terms[0]\n    # Independent tasks'
    b=replace(b,anchor,"\n"+cohort+anchor.lstrip("\n"))
    b=replace(b,'            max_indications=getattr(op, "max_indications", 3),','            max_indications=getattr(op, "max_indications", 3),\n            cohort_search=cohort_search,')
    # Use source stream's stricter receipt-bound raw-only adapter as authoritative.
    raw=section(a,'    access = list(links.records(store, "krug_dobra", "access_index"))','    cohort_sources = bundle(store, root)')
    # install as helper callable also for unresolved identity, without a fabricated match.
    raw=raw.replace('    literal_name = op.query.strip()','    literal_name = query.strip()')
    helper='def attach_ru_sources(store, result, hit, target, grls, query):\n'+raw+'    return result\n\n\n'
    b=replace(b,'def access_context(store, target):',helper+'def access_context(store, target):')
    b=replace(b,'    result["access"] = access_context(store, target)\n    result["label_evidence"]','    attach_ru_sources(store, result, hit, target, grls, op.query)\n    result["label_evidence"]')
    b=replace(b,'                result["access"] = access_context(store, target)','                attach_ru_sources(store, result, hit, target, grls, op.query)\n        if "ru_source_bundle" not in result and safe(op.query.strip()) and ids.CYRILLIC.search(op.query):\n            attach_ru_sources(store, result, hit, op.query.strip(), grls, op.query)')
    b=replace(b,'    result["cohort_index"] = bundle(store, root)["published_index"]','    cohort_sources = bundle(store, root)\n    result["cohort_index"] = cohort_sources["published_index"]\n    result["cohort_reference_index"] = cohort_sources.get("reference_index", {})\n    result["official_statistics_index"] = cohort_sources.get("official_statistics_index", {})')
    # Supplemental per-indication contract must not expose a second contradictory RU bundle.
    b=replace(b,'        row["commercial_contract"] = interface_contract(row, result)','        row["commercial_contract"] = interface_contract(row, result)\n        row["commercial_contract"]["registration_access_context"] = result["ru_source_bundle"]')
    write(path,b)

def cohort():
    path="radar/commercial/cohort_estimate.py"
    a,b=show(SOURCES,path),show(BACKEND,path)
    extra=section(a,"    from .cohort_reference import matching as matching_references\n","    # Historical publication")
    b=replace(b,"    # Historical publication",extra+"    # Historical publication")
    b=replace(b,'if k not in {"records", "published_records"}','if k not in {"records", "published_records", "reference_records", "official_statistics_records"}')
    b=replace(b,'            "published_cohort_estimates": publications,','            "published_cohort_estimates": publications,\n            "reference_observations": reference_observations,\n            "official_statistics": official_statistics,')
    write(path,b)

def exporter():
    path="tools/export_workspace.py"
    versions=[show(x,path) for x in (SOURCES,BACKEND,CARD)]
    def values(s):
        return {n.targets[0].id:ast.literal_eval(n.value) for n in ast.parse(s).body if isinstance(n,ast.Assign) and isinstance(n.targets[0],ast.Name) and n.targets[0].id in ("MODULES","FIXED")}
    vs=[values(s) for s in versions]
    mods={}
    fixed=[]
    for v in vs:
        for k,names in v["MODULES"].items():
            mods[k]=" ".join(dict.fromkeys((mods.get(k,"")+" "+names).split()))
        fixed.extend(v["FIXED"].split())
    mods["radar/commercial"]+=" registry_identity_hint"
    fixed.extend(["tools/integrate_rc3.py","workspace_tests/b_http_client.py","tools/b_live_acceptance.py","tools/b_contract_probe.py","tools/b_integration_preflight.py"])
    s=versions[0]
    s=replace(s,section(s,"MODULES = {","\n\ndef files():"),"MODULES = "+repr(mods)+"\nFIXED = "+repr(" ".join(dict.fromkeys(fixed)))+"\n")
    write(path,s)

def integrate():
    start=git("rev-parse","HEAD").stdout.strip()
    git("config","user.email","integration@users.noreply.github.com")
    git("config","user.name","RC3 integration candidate")
    for ref in (SOURCES,BACKEND,CARD):
        git("cat-file","-e",ref+"^{commit}")
        if git("merge-base",BASE,ref).stdout.strip()!=BASE:raise ValueError("Unexpected base")
    if git("merge-base","--is-ancestor",CARD,"HEAD",check=False).returncode:raise ValueError("Not card descendant")
    for ref in (BACKEND,SOURCES):
        p=git("merge","--no-ff","--no-commit",ref,check=False)
        print(p.stdout,p.stderr,flush=True)
        conflicts=git("diff","--name-only","--diff-filter=U").stdout.splitlines()
        for path in conflicts:
            if path.startswith("pharmaradar/static/"):
                # Generated files replaced by one post-integration build.
                git("rm","-f","--ignore-unmatch","--",path)
            elif path=="tools/export_workspace.py":exporter();git("add","--",path)
            elif path=="pharmaradar/commerce.py":commerce();git("add","--",path)
            elif path=="radar/commercial/cohort_estimate.py":cohort();git("add","--",path)
            else:raise RuntimeError("Unresolved conflict: "+path)
        if p.returncode and not conflicts:raise RuntimeError("Merge failed: "+p.stderr)
        git("commit","-m","Integrate pinned "+ref[:12]+" in isolated candidate")
    # Always reconcile these semantic joins even when Git can auto-merge them.
    commerce();cohort();exporter()
    # Do not transfer workflow edits via GITHUB_TOKEN. The integration CI and
    # existing branch workflow remain the authority; source/runtime code merges.
    git("restore","--source="+start,"--staged","--worktree","--",".github/workflows")
    if git("diff","--name-only",start,"--",".github/workflows").stdout.strip():
        raise RuntimeError("Unexpected workflow changes in integrated tree")
    # Backend upstream uses source twice in one DailyMed diagnostic. Keep
    # the provider and put the checksummed response under its own receipt key.
    label_path="pharmaradar/labels.py"
    labels=Path(label_path).read_text("utf8")
    labels=replace(labels,"page_records=len(rows), errors=errors, source=listing.reference()))","page_records=len(rows), errors=errors, receipt=listing.reference()))")
    write(label_path,labels)
    # Full workspace tests use ordinary loopback HTTP as B tests already do.
    # No new runtime dependency, no weakening of origin or secret assertions.
    test_path="workspace_tests/test_workspace.py"
    tests=Path(test_path).read_text("utf8")
    tests=replace(tests,"from fastapi.testclient import TestClient","from workspace_tests.b_http_client import TestClient")
    tests=replace(tests,'        self.c = TestClient(self.app, base_url="http://127.0.0.1")\n        self.c.__enter__()\n        self.addCleanup(self.c.__exit__, None, None, None)','        manager = TestClient(self.app, base_url="http://127.0.0.1")\n        self.c = manager.__enter__()\n        self.addCleanup(manager.__exit__, None, None, None)')
    write(test_path,tests)
    client_path="workspace_tests/b_http_client.py"
    client=Path(client_path).read_text("utf8")
    client=replace(client,'    def post(self, path, **kwargs):\n        return self.request("POST", path, **kwargs)','    def post(self, path, **kwargs):\n        return self.request("POST", path, **kwargs)\n\n    def put(self, path, **kwargs):\n        return self.request("PUT", path, **kwargs)\n\n    def delete(self, path, **kwargs):\n        return self.request("DELETE", path, **kwargs)')
    write(client_path,client)
    reference_path="radar/commercial/market_reference.py"
    reference=Path(reference_path).read_text("utf8")
    reference=replace(reference,'def concept(value):\n    return ALIASES.get(key(value), key(value))', '''def concept(value):
    normalized = key(value)
    if normalized in ALIASES:
        return ALIASES[normalized]
    # Exact expanded-name abbreviation only, not a disease vocabulary.
    match = re.fullmatch(r"([^()]+?)\\s*\\(([^()\\s]{2,12})\\)", normalized)
    if match:
        base, short = match.groups()
        words = re.findall(r"[^\\W_]+", base, flags=re.UNICODE)
        if len(words) >= 2 and short.isalnum() and short == "".join(word[0] for word in words):
            base = key(base)
            return ALIASES.get(base, base)
    return normalized''')
    write(reference_path,reference)
    for path in git("ls-files","*.py").stdout.splitlines():
        compile(Path(path).read_bytes(),path,"exec")
    git("add","pharmaradar/commerce.py","radar/commercial/cohort_estimate.py","tools/export_workspace.py",label_path,test_path,client_path,reference_path)
    if git("diff","--cached","--quiet",check=False).returncode:git("commit","-m","Reconcile integrated evidence contracts")
    print("INTEGRATED_SOURCE_SHA",git("rev-parse","HEAD").stdout.strip(),flush=True)

if __name__=="__main__":integrate()

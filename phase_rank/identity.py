"""Typed, frozen identity references. No trial status, dates or clinical stage are read from MIRA."""
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re

from .extract import NCT, PACKAGE, ROOT, sha
import polars as pl

from radar.catalog.molecule_catalog import dictionary_lookup, mid, readonly
from radar.catalog.intervention_kind import entity_kind
from radar.catalog.molecule_normalization import REGIMEN, generic, nonspecific_name, normalize, parse, segments, surface
from radar.catalog.unii_cards import CONTROL
from radar.catalog.registry_synonyms import active as has_registry_aliases, dated_evidence, registry_index


_DOSE_WORD = r"(?:low(?:er)?|medium|mid|high(?:er)?|single|multiple|titrated|escalating|ascending|starting|loading|maintenance|full)"
_DOSE = rf"{_DOSE_WORD}[- ]dos(?:e|age)(?:s)?"
_PREFIX = re.compile(rf"^(?:(?:{_DOSE})(?:\s+(?:of|for))?\s+|adjunctive\s+)",re.I)
_SUFFIX = re.compile(rf"(?:\s*\(\s*{_DOSE}\s*\)|[ ,]+{_DOSE}(?:\s+(?:arm|group))?|"
                     r"[ ,]+dose(?:\s+level)?\s+\d+(?:\s+(?:sc|iv|im|po))?)$",re.I)
_CODE = re.compile(r"(?=.{3,40}$)(?:[a-z]{1,8}(?:[- ]?\d[a-z0-9]*)(?:[- ][a-z0-9]{1,9}){0,2}|"
                   r"[a-z]{1,6}-[a-z]{1,5}-?\d[a-z0-9-]*)")
_SINGLE = re.compile(r"[a-z][a-z-]{3,45}")
_FORM_TAIL = re.compile(
    r"(?:[ ,]+|\s*\(\s*)(?:(?:(?:ophthalmic|otic|intranasal|topical|intravenous|injectable|oral) "
    r"(?:solutions?|suspensions?|infusions?|drops?))|eye drops?|(?:powder|concentrate|solution|suspension) "
    r"for (?:injection|infusion|inhalation)|for (?:injection|infusion)|"
    r"(?:single|multiple) ascending doses?)\s*\)?[.]?$"
)
_ROLE_PREFIX = re.compile(r"^(?:background (?:therapy|treatment|medication)|concomitant medication|"
                          r"premedication|rescue medication)\s*:\s*")
_UNNAMED_TREATMENT = re.compile(
    r"(?:(?:adjunctive|adjuvant|concomitant|standard|intensive|combination) )?"
    r"(?:(?:[a-z-]+(?:lytic|static|viral|microbial|modulatory|hormonal)|endocrine|antibiotic|anticoagulant|"
    r"antiplatelet|antifungal|antibacterial|immunosuppressive) (?:therapy|treatment)|"
    r"(?:therapeutic |recombinant )?(?:bacteriophages?|antibodies|immunogens?|viral vectors?))"
)
_UNSPECIFIED = {"multiple","single","dose","dosage","compound","agent","combination","control","plasma","cells","solution",
                "group","infusion","injection","tablet","capsule","medication","treatment","unknown","vaccine","low","high"}


def presentation_key(raw):
    value = surface(raw)
    while True:
        short = _SUFFIX.sub("",_PREFIX.sub("",value)).strip(" ,")
        if short==value:
            return normalize(short)
        value=short


@lru_cache(maxsize=160000)
def exact_presentation(raw):
    # Work on both sides of dose removal. "X for injection" must not become "X for".
    value = surface(raw)
    after_role,count = _ROLE_PREFIX.subn("",value)
    if count:
        return presentation_key(after_role)
    for candidate in (value, presentation_key(value)):
        stripped, count = _FORM_TAIL.subn("", candidate)
        if count and stripped:
            return presentation_key(stripped)
    return ""


def discrete_internal(key):
    if key in _UNSPECIFIED or re.search(r"\b(?:dose|dosage|arm|group|cohort|vaccine|combination)\b",key):
        return False
    return bool(_SINGLE.fullmatch(key) or _CODE.fullmatch(key))


def intervention_kind(raw):
    # A quoted class in the registry cannot acquire one particular ingredient from
    # a spurious otherName. Keep the separate gate for published preferred labels stable.
    return "class_or_procedure" if _UNNAMED_TREATMENT.fullmatch(surface(raw)) else entity_kind(raw)


class Identities:
    normalizer_version=1

    def __init__(self, state=None, catalog=None, historical=None, *, assets=None, normalizer_version=1):
        if normalizer_version not in (1,2):
            raise ValueError("Supported identity normalizers: 1 and 2")
        self.normalizer_version=normalizer_version
        mira = (Path(assets) if assets else ROOT) / "Mira"
        state = state or mira / "release-state"
        generation = (state / "CURRENT_VALIDATED").read_text("ascii").strip()
        if not generation or Path(generation).name != generation:
            raise ValueError("Invalid CURRENT_VALIDATED")
        directory = state / "validated" / generation
        receipt = json.loads((directory / "receipt.json").read_bytes())
        if receipt["generation"] != generation or any(sha(directory / f) != h for f,h in receipt["files"].items()):
            raise ValueError("Validated MIRA receipt or parquet integrity check failed")
        catalog = catalog or ROOT / "data/molecule_crosswalk/molecule_catalog.sqlite"
        baseline = json.loads((mira / "results/baseline.json").read_bytes())
        catalog = Path(catalog)
        self.registry_db = readonly(catalog)
        self.registry_db.execute("PRAGMA cache_size=-131072")
        self.registry_db.execute("BEGIN")
        self.has_registry_aliases = has_registry_aliases(self.registry_db)
        self.registry_rules = {}
        frozen = catalog
        if self.has_registry_aliases:
            from radar.catalog.update_registry_synonyms import pinned_catalog
            original=self.registry_db.execute("SELECT value FROM metadata WHERE key='registry_alias_base_sha256'").fetchone()
            if not original or json.loads(original[0])!=baseline["catalog_sha256"]:
                raise ValueError("Registry alias catalog has the wrong baseline")
            frozen=pinned_catalog(catalog,baseline["catalog_sha256"])
        if sha(frozen) != baseline["catalog_sha256"]:
            raise ValueError("Legacy catalogue checksum differs from the MIRA baseline")
        self.db = readonly(frozen)
        self.db.execute("PRAGMA cache_size=-65536")
        self.lookup = dictionary_lookup(self.db)
        self.preferred = dict(self.db.execute("SELECT ref,preferred FROM reference"))
        self.redirects = {old:(new, ref, display) for old,new,ref,display in self.db.execute(
            "SELECT DISTINCT n.original_id,n.molecule_id,m.ref,m.display_name FROM name n "
            "JOIN molecule m ON m.id=n.molecule_id WHERE n.original_id<>n.molecule_id")}
        vocab = mira / "data/26.09/drug_molecule/00000000.parquet"
        molecules = pl.read_parquet(vocab, columns=["id","parentId","name","synonyms","tradeNames"])
        self.names = dict(molecules.select("id","name").iter_rows())
        parents = dict(molecules.select("id","parentId").iter_rows())
        self.parent = {}
        for chem in parents:
            value, seen = chem, set()
            while parents.get(value) in parents and parents[value] != value:
                if value in seen:
                    raise ValueError("Cyclic ChEMBL parent")
                seen.add(value)
                value = parents[value]
            self.parent[chem] = value
        lexicon=defaultdict(set)
        for chem,name,syns,trades in molecules.select("id","name","synonyms","tradeNames").iter_rows():
            for field in [name,*[v["label"] for v in (syns or [])+(trades or [])]]:
                if field:
                    lexicon[surface(field)].add(self.parent[chem])
        self.lexicon={k:next(iter(vals)) for k,vals in lexicon.items() if len(vals)==1 and len(k)>=4}
        bridge = mira / "results/unii_chembl.parquet"
        self.bridge = {"UNII:" + u:self.parent[c] for u,c in pl.read_parquet(bridge).select("unii","drugId").iter_rows()}
        reports = (pl.read_parquet(directory / "clinical_report.parquet", columns=["id","drugs"])
                   .explode("drugs", empty_as_null=True).unnest("drugs").drop_nulls("drugId")
                   .select(pl.col("id").str.to_uppercase().alias(NCT),
                           pl.col("drugFromSource").alias("raw_key"), "drugId").unique())
        historical=historical or PACKAGE/"artifacts"
        meta=json.loads((historical/"historical_mira.json").read_bytes())
        decisions=historical/"historical_mira.parquet"
        spellings=historical/"mira_spellings.parquet"
        if (meta["engine"]!=receipt["engine"] or sha(decisions)!=meta["decisions_sha256"]
                or sha(spellings)!=meta["spellings_sha256"]):
            raise ValueError("Historical primary MIRA run not verified")
        lut=pl.read_parquet(decisions,columns=["label","typed_ids"])
        spell=pl.read_parquet(spellings,columns=["raw","label"]).unique()
        self.raw_labels=dict(spell.iter_rows())
        if len(self.raw_labels)!=len(spell):
            raise ValueError("A raw spelling has multiple MIRA queries")
        expected=spell.select("label").unique()
        if (len(lut)!=meta["queries"] or lut["label"].n_unique()!=len(lut) or
                expected.join(lut,on="label",how="anti").height or len(expected)!=len(lut) or lut["typed_ids"].null_count()):
            raise ValueError("MIRA must have an explicit decision for every primary name and alias")
        self.typed={k:frozenset(self.parent[c] for c in vals) for k,vals in lut.iter_rows()}
        self.ambiguous={k for k,v in self.typed.items() if len(v)>1}
        self.mira={k:next(iter(v)) for k,v in self.typed.items() if len(v)==1}
        self.alias_hashes={r["date"]:r["alias_sha256"] for r in meta["snapshots"]}
        # Reuse already published crosswalk evidence, without executing the legacy normalizer
        # on any successful MIRA input. Bridges are only consulted inside the fallback.
        legacy_path=mira/"results/legacy.parquet"
        legacy=(pl.read_parquet(legacy_path,columns=["id","raw","molecule_id","ref"])
                .select(pl.col("id").str.to_uppercase().alias(NCT),pl.col("raw").str.to_lowercase().alias("raw_key"),
                        "molecule_id","ref").unique().filter(pl.col("molecule_id").n_unique().over(NCT,"raw_key")==1))
        previous=legacy.join(reports,on=[NCT,"raw_key"]).select("molecule_id","ref","drugId").unique()
        align = defaultdict(set)
        for ident,ref,chem in previous.iter_rows():
            align[ident].add(self.parent[chem])
            if ref in self.bridge:
                align[ident].add(self.bridge[ref])
        self.aligned = {k:next(iter(v)) for k,v in align.items() if len(v)==1}
        self.conflicts = {k for k,v in align.items() if len(v)>1}
        self.direct = reports.with_columns(pl.col("drugId").replace_strict(self.parent).alias("molecule_id")).select(
            NCT, "raw_key", "molecule_id").unique()
        self.provenance = dict(generation=generation, receipt=receipt, catalog_sha256=baseline["catalog_sha256"],
                               vocab_sha256=sha(vocab), bridge_sha256=sha(bridge),
                               unambiguous_mira_spellings=len(self.mira), ambiguous_mira_spellings=len(self.ambiguous),
                               unique_legacy_to_mira=len(self.aligned), conflicting_legacy_to_mira=len(self.conflicts),
                               historical_queries=len(lut),historical_decisions_sha256=meta["decisions_sha256"],
                               historical_receipt_sha256=sha(historical/"historical_mira.json"),legacy_links_sha256=sha(legacy_path))
        if self.has_registry_aliases:
            self.provenance["registry_alias_catalog_sha256"]=sha(catalog)
        if self.normalizer_version==2:
            self.provenance["normalizer_version"]=2

    def prepare_registry_dates(self, days):
        self.dated_facts=dated_evidence(self.registry_db,[d.isoformat() for d in days],
                                       dated_only=self.normalizer_version==2) if self.has_registry_aliases else {}

    def use_registry_date(self, day):
        stamp=day.isoformat()
        facts=getattr(self,"dated_facts",{}).get(stamp)
        self.registry_rules=registry_index(self.registry_db,stamp,facts,
                                          dated_only=self.normalizer_version==2) if self.has_registry_aliases else {}

    def resolve_in_study(self, raw, aliases, scope=None):
        base=self.resolve(raw,aliases)
        ident,_,method,_,has_mira,fallback=base
        if has_mira and ident and aliases and method!="mira" and hasattr(self,"lookup"):
            # A transferred match needs compatible references. A unique primary MIRA
            # assignment belongs to this row even if an alias is unsafe to reuse.
            refs={ref for label in (raw,*aliases) for ref in [self.reference_at(label)] if ref}
            if len(refs)>1 or any(self.bridge[r]!=ident for r in refs if r in self.bridge):
                return None,None,"confirmed_reference_conflict",False,True,False
        if (has_mira or not fallback or
                not (method.startswith("legacy_") and method!="legacy_alias_conflict" or method=="unverified_description")):
            return base
        candidates={}
        known=method.startswith(("legacy_dictionary","legacy_bridge","legacy_lexical","legacy_qualified","legacy_exact"))
        for label in (raw,*aliases):
            if self.normalizer_version==2 and intervention_kind(label) not in {"named_intervention",intervention_kind(raw)}:
                continue
            key=normalize(label)
            rules=getattr(self,"registry_rules",{})
            if ("",key) not in rules:
                continue
            v=rules["",key]
            if v is None or self.normalizer_version==1 and v.ident in self.conflicts:
                return base if known else (None,None,"registry_alias_conflict",False,False,True)
            target,ref,display=v.ident,v.ref,v.display
            if self.normalizer_version==1:
                target,ref,display=self.redirects.get(v.ident,(target,ref,display))
                target=self.parent.get(target) or self.aligned.get(target) or self.bridge.get(ref) or target
            else:
                target=self.parent.get(target) or self.bridge.get(ref) or target
            if self.normalizer_version==2 and method=="legacy_exact_substance" and v.ref and mid("",ref=v.ref)==ident:
                continue  # A parent-level registry link cannot erase the exact substance.
            candidates[target]=(self.names.get(target,display),v.ref)
        if not candidates:
            return base
        if len(candidates)==1:
            target,(display,ref)=next(iter(candidates.items()))
            if known and ident==target:
                return base
            if not known or ref and ident==mid("",ref=ref):
                return target,display,"catalog_global_name",False,False,True
        return None,None,"registry_alias_conflict",False,False,True

    @lru_cache(maxsize=400000)
    def reference_at(self,raw):
        state,parts=parse(raw,self.lookup,True)
        return parts[0].ref if state=="single" and len(parts)==1 else ""

    @lru_cache(maxsize=400000)
    def resolve(self,raw,aliases=()):
        # Index access is intentional: a missing decision is a pipeline failure, never permission to fall back.
        direct=self.typed[self.raw_labels[raw]] if raw.strip() else frozenset()
        votes=[self.typed[self.raw_labels[a]] for a in aliases]
        nonempty=[v for v in [direct,*votes] if v]
        # Role/mixture screening cannot assign an identity. The primary mapper has
        # already completed these raw strings, including controls, before this point.
        value=surface(raw)
        modern=self.normalizer_version==2
        kind=intervention_kind(raw) if modern else ""
        if modern:
            if kind not in {"named_intervention","biological_material"}:
                return None,None,kind,False,bool(nonempty),False
            split=segments(normalize(raw))
            if split and not self.single_object(raw,split):
                return None,None,"unresolved_components",False,bool(nonempty),False
            if not direct and any(v and intervention_kind(a) not in {"named_intervention",kind} for a,v in zip(aliases,votes)):
                return None,None,"incompatible_alias_kind",False,True,False
        else:
            if CONTROL.search(raw):
                return None,None,"control",False,bool(nonempty),False
            if generic(value) or nonspecific_name(value) or REGIMEN.search(value) or segments(normalize(value)):
                return None,None,"nonspecific_or_regimen",False,bool(nonempty),False
        if nonempty:
            common=frozenset.intersection(*nonempty)
            if len(common)!=1:
                return None,None,"ambiguous_mira" if common else "mira_alias_conflict",False,True,False
            chem=next(iter(common))
            method="mira" if len(direct)==1 else "mira_alias_consensus" if direct else "mira_alias"
            return chem,self.names[chem],method,False,True,False
        base=self.fallback_template(raw)
        if modern and base[2] in {"dictionary_ambiguous","dictionary_conflict","identity_conflict","presentation_conflict"}:
            return *base,False,True
        supported={"legacy_dictionary","legacy_bridge","legacy_lexical","legacy_qualified","legacy_exact_form","legacy_exact_substance"}
        secondary=[self.fallback_template(alias) for alias in aliases
                   if not modern or intervention_kind(alias) in {"named_intervention",kind}]
        if modern and aliases and hasattr(self,"lookup"):
            refs={self.reference_at(label) for label in (raw,*aliases)}-{""}
            if len(refs)>1:
                return None,None,"legacy_alias_conflict",False,False,True
        confirmed={v[0]:v for v in [*secondary,base] if v[0] and v[2] in supported}
        if len(confirmed)>1:
            return None,None,"legacy_alias_conflict",False,False,True
        if confirmed and base[0] not in confirmed:
            ident,display,method,scope=next(iter(confirmed.values()))
            return ident,display,method+"_alias",scope,False,True
        return *base,False,True

    def single_object(self,raw,pieces):
        """Punctuation in an antibody's target pair or an exact chemical name is not a component list."""
        key=surface(raw)
        if re.search(r"\b(?:bi|tri|multi)[ -]?specific antibod(?:y|ies)\s+[a-z]+[- ]?\d[\w-]*$",key):
            return True
        if not hasattr(self,"lookup"):
            return False
        refs={self.lookup(word)[0] for word,_ in pieces}-{""}
        if len(refs)>1:
            return False
        return bool(self.lookup(key)[0] or self.lexicon.get(key))

    def exact_substance(self,ref,chem):
        """Keep the FDA substance when the putative ChEMBL parent explicitly names a different one."""
        if self.normalizer_version==2 and ref.startswith("UNII:") and chem:
            parent_ref=self.lookup(surface(self.names[chem]))[0]
            if parent_ref.startswith("UNII:") and parent_ref!=ref:
                return mid("",ref=ref),self.preferred[ref],"legacy_exact_substance",False
        return None

    @lru_cache(maxsize=400000)
    def fallback_template(self, raw):
        if self.typed[self.raw_labels[raw]]:
            raise ValueError("Fallback attempted on a nonempty MIRA decision")
        state, parts = parse(raw, self.lookup, True)
        if self.normalizer_version==2 and state!="single" and entity_kind(raw)=="named_intervention":
            ref,_=self.lookup(surface(raw))
            if ref:
                from radar.catalog.molecule_normalization import Part
                state,parts="single",[Part(surface(raw),ref)]
        if state != "single" or len(parts) != 1 or nonspecific_name(parts[0].key):
            return (None, None, state, False)
        part = parts[0]
        if part.basis in {"dictionary_ambiguous","dictionary_short","dictionary_conflict"}:
            return (None, None, part.basis, False)
        form_key=exact_presentation(raw) if self.normalizer_version==2 else ""
        if not part.ref and form_key and entity_kind(form_key)=="named_intervention":
            ref,basis=self.lookup(form_key)
            if basis.startswith("dictionary_") or form_key in self.ambiguous:
                return None,None,"presentation_conflict",False
            # The residue must independently name one reference. No embedding, substring,
            # or trial-specific alias can certify a newly stripped presentation.
            chem=self.lexicon.get(form_key)
            if ref and ref in self.bridge and chem and self.bridge[ref]!=chem:
                return None,None,"presentation_conflict",False
            if ref:
                ref_id=mid("",ref=ref)
                chem=self.bridge.get(ref) or chem
                return self.exact_substance(ref,chem) or (
                    chem or ref_id,self.names[chem] if chem else self.preferred[ref],"legacy_exact_form",False)
            if chem:
                return chem,self.names[chem],"legacy_exact_form",False
        # Only a complete, unambiguous dictionary name may rescue a presentation-qualified
        # string. We never match an arbitrary substring or remove a salt/prodrug modifier.
        cleaned=presentation_key(raw)
        if cleaned!=part.key and cleaned not in self.ambiguous:
            resolved=(self.mira.get(cleaned) if self.normalizer_version==1 else None) or self.lexicon.get(cleaned)
            if resolved:
                return self.exact_substance(self.lookup(cleaned)[0],resolved) or (resolved,self.names[resolved],"legacy_qualified",False)
            stripped_state,stripped=parse(cleaned,self.lookup,True)
            if stripped_state=="single" and len(stripped)==1 and (stripped[0].ref or
                    (_CODE.fullmatch(stripped[0].key) and discrete_internal(stripped[0].key))):
                part=stripped[0]
        # Unanchored single names and development codes use the same normalized key in every trial.
        ident = mid(part.key, ref=part.ref)
        ref,display=part.ref,self.preferred.get(part.ref,part.key)
        if self.normalizer_version==1:
            ident,ref,display=self.redirects.get(ident,(ident,ref,display))
            if ident in self.conflicts:
                return (None,None,"identity_conflict",False)
            chem=self.aligned.get(ident) or self.bridge.get(ref) or self.mira.get(part.key) or self.lexicon.get(part.key)
        else:
            chem=self.bridge.get(ref) or self.lexicon.get(part.key)
        if chem:
            return self.exact_substance(part.ref,chem) or (chem, self.names[chem], "legacy_bridge", False)
        if not ref and ident==mid(part.key,ref=part.ref) and not discrete_internal(part.key):
            return (None,None,"unverified_description",False)
        return (ident, display, "legacy_dictionary" if ref else "legacy_internal", False)


    def links(self, arms, studies, aliases):
        keys=[NCT,"intervention_id"]
        aliases=aliases.group_by(keys).agg(pl.col("name").unique().sort().alias("source_aliases"))
        components=arms.select(*keys,"name").unique().join(aliases,on=keys,how="left",validate="1:1")
        scheme={NCT:pl.String,"intervention_id":pl.String,"molecule_id":pl.String,"display":pl.String,
                "method":pl.String,"scoped":pl.Boolean,"mira_has_candidate":pl.Boolean,"fallback_called":pl.Boolean}
        route=self.resolve_in_study if self.normalizer_version==2 or getattr(self,"registry_rules",None) else self.resolve
        resolved=((n,i,*route(raw,tuple(names or []))) for n,i,raw,names in components.iter_rows())
        table=pl.DataFrame(resolved,schema=scheme,orient="row")
        bad=table.filter(pl.col("mira_has_candidate") & pl.col("fallback_called")).height
        if bad:
            raise ValueError("Legacy and MIRA routes overlap")
        rows=arms.join(table,on=keys,validate="m:1").join(aliases,on=keys,how="left",validate="m:1")
        rows = rows.drop("scoped")
        rows = rows.with_columns(pl.col("name").str.to_lowercase().alias("raw_key")).join(
            self.direct.with_columns(pl.lit(True).alias("mira_nct_agrees")), on=[NCT,"raw_key","molecule_id"], how="left")
        flags,counts=classify_roles(rows,self.normalizer_version)
        evidence=rows.filter(pl.col("molecule_id").is_not_null()).group_by(NCT,"molecule_id").agg(
            pl.col("source_aliases").explode(empty_as_null=True).drop_nulls().unique().sort(),
            pl.col("mira_has_candidate").any(),pl.col("fallback_called").any())
        counts["identity_routes"]=dict(typed_interventions=len(table),with_primary_or_alias_candidate=int(table["mira_has_candidate"].sum()),
              fallback_called=int(table["fallback_called"].sum()),fallback_despite_mira_candidate=bad,
              decisions=dict(table.group_by("method").len().iter_rows()))
        return flags.join(evidence,on=[NCT,"molecule_id"],validate="1:1"),counts


def classify_roles(rows,normalizer_version=1):
    """An unambiguous difference in at least one experimental arm; a shared molecule is vetoed."""
    key = [NCT,"molecule_id"]
    is_exp = pl.col("group_type").eq("EXPERIMENTAL").fill_null(False)
    comparator = pl.col("group_type").is_in(["ACTIVE_COMPARATOR","PLACEBO_COMPARATOR","SHAM_COMPARATOR","NO_INTERVENTION"])
    known = rows.filter(pl.col("molecule_id").is_not_null())
    flags = known.group_by(key).agg(
        is_exp.any().alias("exp"), comparator.fill_null(False).any().alias("comparator"),
        (~is_exp & ~comparator.fill_null(False)).any().alias("unclear"), pl.col("background").any(),
        pl.col("mira_nct_agrees").fill_null(False).any(), pl.col("display").min(),
        pl.col("method").unique().sort(), pl.col("name").unique().sort().alias("raw_names"))
    certain = pl.col("exp") & ~pl.col("comparator") & ~pl.col("unclear") & ~pl.col("background")
    candidates = flags.filter(certain).select(key)
    exp_members = known.filter(is_exp).join(candidates, on=key, how="semi").select(*key,"design_group_id").unique()
    group_key = [NCT,"design_group_id"]
    opaque = rows.filter(pl.col("molecule_id").is_null() & (pl.col("method")!="control") & ~pl.col("background"))
    solo = (exp_members.group_by(group_key).agg(pl.col("molecule_id").unique()).filter(pl.col("molecule_id").list.len()==1)
            .join(opaque.select(group_key).unique(), on=group_key, how="anti")
            .explode("molecule_id", empty_as_null=True).select(key).unique().with_columns(pl.lit(True).alias("solo")))
    # An unresolved comparator regimen can hide the same molecule listed explicitly in the test arm.
    opaque_control = opaque.filter(~is_exp).select(NCT).unique().with_columns(pl.lit(True).alias("opaque_control"))
    flags = flags.join(solo,on=key,how="left").join(opaque_control,on=NCT,how="left")
    role = (pl.when(pl.col("background") | (pl.col("exp") & pl.col("comparator"))).then(pl.lit("background_or_shared"))
            .when(pl.col("comparator")).then(pl.lit("comparator")).when(~pl.col("exp") | pl.col("unclear")).then(pl.lit("unassigned"))
            .when(pl.col("opaque_control").fill_null(False)).then(pl.lit("unresolved_comparator"))
            .when(pl.col("solo").fill_null(False)).then(pl.lit("investigational")).otherwise(pl.lit("co_experimental")))
    flags = flags.with_columns(role.alias("role"))
    columns=[*key,"display","method","raw_names","mira_nct_agrees","role"]
    counts={"unresolved_or_control_rows":rows.filter(pl.col("molecule_id").is_null()).select("intervention_id",NCT).unique().height,
            "roles":dict(flags.group_by("role").len().iter_rows())}
    if normalizer_version==1:
        return flags.select(columns),counts
    # A reference can identify a biological material just as precisely as an INN.
    # The original reference and arm attribution remain available in the link ledger.
    kinds = {name:entity_kind(name) for name in flags["display"].drop_nulls().unique()}
    flags = flags.with_columns(pl.col("display").replace_strict(kinds,default="unspecified").alias("entity_kind"))
    counts["investigational_object_kinds"]=dict(flags.filter(pl.col("role")=="investigational").group_by("entity_kind").len().iter_rows())
    return flags.select(*columns,"entity_kind"),counts


def molecular_programs(links, *, classify_display=False):
    investigational = links.filter(pl.col("role")=="investigational")
    if "entity_kind" not in investigational.columns:
        if not classify_display:
            return investigational  # v1 and older preselected event links.
        # Historical callers and published links carry the preferred label.
        kinds={s:entity_kind(s) for s in investigational["display"].drop_nulls().unique()}
        investigational=investigational.with_columns(
            pl.col("display").replace_strict(kinds,default="unspecified").alias("entity_kind"))
    return investigational.filter(pl.col("entity_kind")=="named_intervention")

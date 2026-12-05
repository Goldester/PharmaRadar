"""Source-receipted Russian INN to international INN resolution.

A curated crosswalk is the preferred bridge between Cyrillic GRLS names and
Latin clinical-registry names. Transliteration variants are search hints only;
a ChEMBL exact source match is still required before a unique candidate is
returned. No identity or commercial approval is automatic.
"""
import json
from hashlib import sha256
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlencode

from .sources import SourceError
from .competitors import load_grls

BASE = "https://www.ebi.ac.uk/chembl/api/data/"
ID = re.compile(r"CHEMBL[1-9][0-9]*", re.I)
CYRILLIC = re.compile("[А-Яа-яЁё]")
CROSSWALK_SCHEMA = "pharmaradar.commercial.russian_inn_crosswalk.v1"
CROSSWALK_PATH = Path(__file__).with_name("russian_inn_crosswalk.json")
RU = {}
RU.update({"ё":"yo","ж":"zh","ч":"ch","ш":"sh","щ":"shch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"})
RU.update(dict(zip("абвгдезийклмнопрстуфхц",
                   ["a","b","v","g","d","e","z","i","y","k","l","m","n","o","p","r","s","t","u","f","kh","ts"])))
ALIAS_TYPES = {"INN", "USAN", "BAN", "JAN", "RESEARCH_CODE", "RESEARCH CODE"}


def key(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def transliterate(value):
    return "".join(RU.get(c, c) for c in key(value))


def transliteration_variants(value, limit=24):
    """Bounded, drug-independent spelling search hints, never identity evidence."""
    if not 1 <= limit <= 32:
        raise ValueError("Transliteration limit must be 1..32")
    base = transliterate(value)
    if not base:
        return []
    variants = [base]
    # General orthographic alternatives, not a dictionary of selected drugs.
    # Prioritize complete replacements and common terminal spellings.
    rules = (("shch", "sch"), ("ks", "x"), ("ts", "c"), ("kh", "ch"),
             ("zh", "j"), ("ya", "ia"), ("yu", "iu"), ("k", "c"),
             ("f(?!h)", "ph"), ("t(?=[aeiouy])", "th"), ("i", "y"))
    def add(candidate):
        if candidate and candidate not in variants and len(variants) < limit:
            variants.append(candidate)
    # Internationalized spelling of recurring Greek/Latin and INN word
    # parts; these are query hypotheses, not an INN mapping table.
    stem = base
    for old, new in (("gidr", "hydr"), ("khlor", "chlor"), ("tiaz", "thiaz"),
                     ("itr", "ythr"), ("mits", "myc"), ("ks", "x"), ("ts", "c")):
        stem = stem.replace(old, new)
    add(stem)
    if stem[-1:] in {"l", "n", "r", "d", "t", "m", "s", "z"}:
        add(stem + "e")
    for current in variants:
        if len(variants) >= limit:
            break
        if current[-1:] in {"l", "n", "r", "d", "t", "m", "s", "z"}:
            add(current + "e")
        for old, new in rules:
            if not re.search(old, current):
                continue
            add(re.sub(old, new, current))
            # Also retain single occurrences: not every k/f/etc changes.
            for match in re.finditer(old, current):
                pos = match.start()
                add(current[:pos] + new + current[match.end():])
                if len(variants) >= limit:
                    break
            if len(variants) >= limit:
                break
    return variants


def _read_crosswalk(path):
    path = Path(path)
    with path.open("rb") as stream:
        raw = stream.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("Crosswalk exceeds size limit")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("schema") != CROSSWALK_SCHEMA or not isinstance(data.get("records"), list):
        raise ValueError("Invalid Russian INN crosswalk schema")
    seen = set()
    for row in data["records"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid crosswalk row")
        ru, latin, chembl = row.get("russian_inn"), row.get("international_inn"), row.get("chembl_id")
        if not (isinstance(ru, str) and ru.strip() and isinstance(latin, str) and latin.strip()
                and isinstance(chembl, str) and ID.fullmatch(chembl)
                and isinstance(row.get("sources"), list) and row["sources"]):
            raise ValueError("Crosswalk row requires Russian INN, Latin INN, ChEMBL ID and source receipts")
        if key(ru) in seen:
            raise ValueError("Duplicate Russian INN crosswalk key")
        seen.add(key(ru))
        if any(not isinstance(s, dict) or not str(s.get("url", "")).startswith("https://")
               or not s.get("locator") for s in row["sources"]):
            raise ValueError("Crosswalk source receipt is incomplete")
    return data["records"], {"status": "loaded", "sha256": sha256(raw).hexdigest(),
                             "as_of": data.get("as_of"), "origin": "local_user_supplied"}


def load_crosswalk(path=CROSSWALK_PATH):
    return _read_crosswalk(path)[0]


def _search(client, query, limit):
    if ID.fullmatch(query):
        snap = client.get(BASE + "molecule/" + query.upper() + ".json")
        records = [snap.payload]
        complete = True
    else:
        snap = client.get(BASE + "molecule/search.json?" + urlencode({"q": query, "limit": limit}))
        records = snap.payload.get("molecules")
        if not isinstance(records, list):
            raise SourceError("ChEMBL molecule search returned no molecule list")
        meta = snap.payload.get("page_meta") or {}
        total = meta.get("total_count")
        complete = (isinstance(total, int) and not isinstance(total, bool)
                    and total == len(records) and not meta.get("next"))
    exact, partial = [], []
    for row in records:
        if not isinstance(row, dict) or not ID.fullmatch(str(row.get("molecule_chembl_id", ""))):
            continue
        synonyms = []
        for syn in row.get("molecule_synonyms") or []:
            if not isinstance(syn, dict):
                continue
            name = syn.get("molecule_synonym") or syn.get("synonyms")
            if isinstance(name, str) and name.strip():
                synonyms.append({"name": name.strip(), "type": syn.get("syn_type")})
        preferred = row.get("pref_name")
        names = [str(preferred or ""), row["molecule_chembl_id"], *[s["name"] for s in synonyms]]
        hit = {"chembl_id": row["molecule_chembl_id"], "preferred_name": preferred,
               "synonyms": synonyms, "matched_names": [n for n in names if key(n) == key(query)],
               "parent_chembl_id": (row.get("molecule_hierarchy") or {}).get("parent_chembl_id"),
               "source": snap.reference(), "identity_status": "unreviewed"}
        (exact if hit["matched_names"] else partial).append(hit)
    return {"query": query, "source": snap.reference(), "complete_page": complete,
            "exact": exact, "partial": partial}


def _aggregate_searches(client, queries, limit):
    searches, errors = [], []
    exact_by_id, partial_by_id = {}, {}
    for query in queries:
        try:
            result = _search(client, query, limit)
            searches.append(result)
            for target, rows in ((exact_by_id, result["exact"]), (partial_by_id, result["partial"])):
                for row in rows:
                    existing = target.get(row["chembl_id"])
                    if existing:
                        existing["matched_names"] = sorted(set(existing["matched_names"] + row["matched_names"]))
                    else:
                        target[row["chembl_id"]] = row
        except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({"source": "ChEMBL", "query": query, "error": str(exc)})
    if not searches:
        return None, errors
    complete = len(searches) == len(queries) and bool(searches) and all(x["complete_page"] for x in searches)
    return ({"query": queries[0] if queries else None, "queries": list(queries),
             "source": searches[0]["source"] if searches else None, "complete_page": complete,
             "searches": searches, "exact": list(exact_by_id.values()),
             "partial": list(partial_by_id.values())}, errors)


def _crosswalk_matches(query, russian, records):
    names = {key(query), *[key(x.get("inn")) for x in russian if x.get("inn")]}
    matches = []
    for row in records:
        aliases = [row.get("russian_inn"), row.get("international_inn"), *row.get("aliases", [])]
        if names.intersection(key(x) for x in aliases if x):
            matches.append(row)
    return matches


def _clinical_terms(exact, fallback):
    if len(exact) != 1:
        return []
    row = exact[0]
    choices = ([row.get("preferred_name")] if row.get("preferred_name") else []) + [fallback] + [
        s["name"] for s in row.get("synonyms", []) if s.get("type") in ALIAS_TYPES]
    terms = []
    for name in choices:
        if (isinstance(name, str) and 1 <= len(name.strip()) <= 200
                and not ID.fullmatch(name) and key(name) not in {key(t) for t in terms}):
            terms.append(name.strip())
        if len(terms) == 7:
            break
    return terms


def resolve_molecule(client, query, *, grls_loader=load_grls, limit=30, crosswalk_path=CROSSWALK_PATH):
    """Resolve Russian INN, brand, Latin INN or code with auditable identity candidates."""
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200 or not any(c.isalnum() for c in query):
        raise ValueError("Enter a nonempty molecule name or identifier")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be 1..50")
    query = query.strip()
    errors, grls = [], None
    try:
        grls = grls_loader(query, identity_lookup=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append({"source": "GRLS", "error": str(exc)})

    def russian_candidates(source):
        by_inn = {}
        for row in (source or {}).get("products", []):
            inn = row.get("inn")
            if not isinstance(inn, str) or not inn.strip():
                continue
            k = key(inn)
            match = "literal" if key(query) in {k, key(row.get("product"))} else "transliteration_candidate"
            if k not in by_inn or match == "literal":
                by_inn[k] = {"inn": inn, "match": match}
        return list(by_inn.values())

    russian = russian_candidates(grls)
    crosswalk_receipt = {"status": "not_installed"}
    try:
        crosswalk_records, crosswalk_receipt = (_read_crosswalk(crosswalk_path)
            if crosswalk_path is not None and Path(crosswalk_path).exists()
            else ([], crosswalk_receipt))
    except (OSError, ValueError, TypeError) as exc:
        # A corrupt optional local crosswalk must not stop independent source search.
        crosswalk_records = []
        crosswalk_receipt = {"status": "invalid"}
        errors.append({"source": "local_russian_inn_crosswalk", "error": str(exc)})
    crosswalks = _crosswalk_matches(query, russian, crosswalk_records)

    # A Latin query can still retrieve its Russian registration snapshot through
    # the exact curated crosswalk. Never transliterate Latin back to Cyrillic.
    if len(russian) <= 1 and len(crosswalks) == 1 and not (grls or {}).get("products"):
        try:
            grls = grls_loader(crosswalks[0]["russian_inn"], identity_lookup=True)
            russian = russian_candidates(grls)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({"source": "GRLS", "query": crosswalks[0]["russian_inn"], "error": str(exc)})

    if (len(russian) > 1 or len(crosswalks) > 1 or
            (len(russian) == len(crosswalks) == 1 and
             key(russian[0]["inn"]) != key(crosswalks[0]["russian_inn"]))):
        status, terms, chembl = "ambiguous", [], None
        search_queries, search_query = [], None
    elif len(crosswalks) == 1:
        mapping = crosswalks[0]
        search_query = mapping["international_inn"]
        chembl, chembl_errors = _aggregate_searches(client, [mapping["chembl_id"]], limit)
        errors.extend(chembl_errors)
        exact = (chembl or {}).get("exact", [])
        exact_name_ok = (len(exact) == 1 and
            exact[0]["chembl_id"] == mapping["chembl_id"] and
            (key(exact[0].get("preferred_name")) == key(mapping["international_inn"])
             or any(key(s.get("name")) == key(mapping["international_inn"]) for s in exact[0].get("synonyms", []))))
        if chembl and exact_name_ok and chembl["complete_page"]:
            status = "unique_source_candidate"
            terms = _clinical_terms(exact, mapping["international_inn"])
        elif chembl_errors and not exact:
            status = "crosswalk_candidate_source_unavailable"
            terms = [mapping["international_inn"]]
        else:
            status = "crosswalk_conflict"
            if CYRILLIC.search(query):
                search_queries = transliteration_variants(query)
                search_query = search_queries[0] if search_queries else query
                terms = search_queries[:7]
            else:
                terms = []
            errors.append({"source": "ChEMBL", "query": mapping["chembl_id"],
                           "error": "ChEMBL ID did not confirm the crosswalk's international INN"})
        if not russian:
            russian = [{"inn": mapping["russian_inn"], "match": "curated_crosswalk"}]
    else:
        if len(russian) == 1 and CYRILLIC.search(russian[0]["inn"]):
            search_queries = transliteration_variants(russian[0]["inn"])
        elif CYRILLIC.search(query):
            search_queries = transliteration_variants(query)
        else:
            search_queries = [query]
        search_query = search_queries[0] if search_queries else query
        chembl, search_errors = _aggregate_searches(client, search_queries, limit)
        errors.extend(search_errors)
        exact = (chembl or {}).get("exact", [])
        if len(exact) > 1:
            status, terms = "ambiguous", []
        elif len(exact) == 1 and chembl["complete_page"]:
            matched = exact[0]["matched_names"]
            status, terms = "unique_source_candidate", _clinical_terms(exact, matched[0] if matched else search_query)
        elif len(exact) == 1:
            # Keep searching on the original/transliterated query without promoting
            # a truncated external identity result to a unique substance.
            status, terms = "truncated_search_requires_review", search_queries[:7]
        elif CYRILLIC.search(query):
            status = "russian_name_candidate" if len(russian) == 1 else "unresolved"
            terms = search_queries[:7]
        elif not ID.fullmatch(query):
            status, terms = "literal_registry_search_only", [query]
        else:
            # Even a direct ChEMBL identifier remains searchable in the clinical
            # registry when the ChEMBL detail endpoint is unavailable.
            status, terms = "unresolved", [query]

    russian_inn = russian[0]["inn"] if len(russian) == 1 else None
    russian_inn_basis = "grls_or_local_crosswalk" if russian_inn else None
    if not russian_inn and CYRILLIC.search(query) and status == "unique_source_candidate":
        russian_inn = query
        russian_inn_basis = "original_query_search_only"
    identity_mapping = None
    international = terms[0] if status == "unique_source_candidate" and terms else None
    if len(crosswalks) == 1:
        mapping = crosswalks[0]
        international = mapping["international_inn"]
        identity_mapping = {"method": "reviewed_russian_inn_crosswalk_plus_chembl_id",
                            "status": "source_candidate" if status in {"unique_source_candidate","crosswalk_candidate_source_unavailable"} else "conflict",
                            "russian_inn": mapping["russian_inn"], "international_inn": international,
                            "chembl_id": mapping["chembl_id"], "atc": mapping.get("atc"),
                            "pubchem_cid": mapping.get("pubchem_cid"), "sources": mapping["sources"],
                            "crosswalk_version": CROSSWALK_SCHEMA}
    return {"schema": "pharmaradar.commercial.identity_resolution.v1",
            "query": query, "status": status, "review_status": "pending",
            "clinical_search_terms": terms,
            "clinical_search_terms_basis": (
                "unverified_transliteration_search_hints"
                if (CYRILLIC.search(query) and terms and
                    status in {"russian_name_candidate", "unresolved", "truncated_search_requires_review",
                               "crosswalk_conflict"})
                else "unverified_search_hints"
                if status in {"truncated_search_requires_review", "literal_registry_search_only",
                              "crosswalk_candidate_source_unavailable"}
                or (ID.fullmatch(query) and terms and status == "unresolved")
                else "chembl_exact_name_candidate" if status == "unique_source_candidate"
                else "none"
            ),
            "clinical_search_terms_verified": False,
            "russian_inn_candidate": russian_inn,
            "international_inn_candidate": international,
            "russian_name_candidates": russian, "identity_mapping": identity_mapping,
            "russian_inn_basis": russian_inn_basis,
            "crosswalk_status": crosswalk_receipt["status"],
            "crosswalk_receipt": crosswalk_receipt,
            "russian_registration_evidence": grls, "grls": grls, "chembl": chembl,
            "search_query": search_query, "search_queries": search_queries if "search_queries" in locals() else
                ([search_query] if search_query else []),
            "errors": errors,
            "identity_choices": [{k: item.get(k) for k in ("chembl_id", "preferred_name", "matched_names", "source")}
                                 for item in ((chembl or {}).get("exact", []) + (chembl or {}).get("partial", []))],
            "limitations": [
                "Crosswalks are reviewed source mappings; a candidate is not human identity approval.",
                "ChEMBL exact-name confirmation does not approve formulation, indication or commercial rights.",
                "Fallback transliteration variants are bounded search hints, not evidence of equivalence.",
                "A literal Latin registry query may be researched without a ChEMBL identity; it is never an approval.",
                "GRLS evidence is a dated active-products snapshot, not a live registration check.",
                "No rank, price, clinical efficacy or commercial right is inferred."]}


NCT_ID = re.compile(r"NCT[0-9]{8}", re.I)


def resolve_trial_identifier(client, query):
    """Resolve a ClinicalTrials.gov identifier through its exact study record.

    A single non-placebo drug/biological intervention is a source candidate,
    not an approved molecule identity. Multiple active interventions remain
    ambiguous and no intervention is silently selected.
    """
    if not isinstance(query, str) or not NCT_ID.fullmatch(query.strip()):
        return None
    nct = query.strip().upper()
    base = {
        "schema": "pharmaradar.commercial.identity_resolution.v1",
        "query": query, "identifier_type": "NCT", "identifier_nct": nct,
        "review_status": "pending", "clinical_search_terms": [],
        "russian_inn_candidate": None, "russian_name_candidates": [],
        "identity_mapping": None, "identity_choices": [], "errors": [],
    }
    try:
        snapshot = client.trial(nct)
        payload = snapshot.payload if isinstance(snapshot.payload, dict) else {}
        protocol = payload.get("protocolSection") or {}
        ident = protocol.get("identificationModule") or {}
        returned = ident.get("nctId")
        if returned != nct:
            return {**base, "status": "identifier_mismatch",
                    "errors": [{"source": "ClinicalTrials.gov", "error": "Returned NCT does not match the requested identifier."}]}
        arms = protocol.get("armsInterventionsModule") or {}
        interventions = arms.get("interventions") or []
        choices = {}
        for item in interventions:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            kind = str(item.get("type") or "").upper()
            if not isinstance(name, str) or not name.strip() or kind not in {"DRUG", "BIOLOGICAL"}:
                continue
            if re.search(r"\b(?:placebo|vehicle|normal saline)\b", name, re.I):
                continue
            choices.setdefault(key(name), {"name": name.strip(), "type": kind})
        source = snapshot.reference()
        conditions = (protocol.get("conditionsModule") or {}).get("conditions") or []
        design = protocol.get("designModule") or {}
        status = (protocol.get("statusModule") or {}).get("overallStatus")
        common = {
            "registry": {"nct": nct, "title": ident.get("briefTitle"),
                         "official_title": ident.get("officialTitle"),
                         "conditions": conditions, "phases": design.get("phases") or [],
                         "overall_status": status,
                         "eligibility": (protocol.get("eligibilityModule") or {}).get("eligibilityCriteria"),
                         "age_min": (protocol.get("eligibilityModule") or {}).get("minimumAge"),
                         "age_max": (protocol.get("eligibilityModule") or {}).get("maximumAge"),
                         "sex": (protocol.get("eligibilityModule") or {}).get("sex"),
                         "source": source},
            "source": source,
            "identity_choices": list(choices.values()),
        }
        if len(choices) == 1:
            selected = next(iter(choices.values()))
            return {**base, **common, "status": "unique_source_candidate",
                    "clinical_search_terms": [selected["name"]],
                    "identity_mapping": {"method": "exact_nct_registry_intervention",
                                         "status": "source_candidate", "nct": nct,
                                         "intervention": selected["name"], "type": selected["type"],
                                         "source": source},
                    "limitations": [
                        "NCT identifies a study, not a Russian INN, registration, indication approval or market right.",
                        "A single non-placebo intervention is a candidate; verify the exact intervention in the molecule dossier.",
                        "Protocol eligibility is not a Russian market cohort denominator.",
                    ]}
        if len(choices) > 1:
            return {**base, **common, "status": "ambiguous",
                    "reason": "The study contains multiple non-placebo drug/biological interventions; choose the molecule explicitly."}
        return {**base, **common, "status": "unresolved",
                "reason": "No non-placebo drug/biological intervention could be identified in the requested study."}
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {**base, "status": "source_unavailable",
                "errors": [{"source": "ClinicalTrials.gov", "error": str(exc)[:180]}]}

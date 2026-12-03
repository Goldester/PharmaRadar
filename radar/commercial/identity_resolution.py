"""Bounded, source-receipted molecule identity suggestions for direct dossiers.

No match is a human approval. Do not merge salts, combinations or parent/child
records merely because their names or ChEMBL hierarchy overlap.
"""
import re
import unicodedata
from urllib.parse import urlencode

from .sources import SourceError
from .competitors import load_grls

BASE = "https://www.ebi.ac.uk/chembl/api/data/"
ID = re.compile(r"CHEMBL[1-9][0-9]*", re.I)
CYRILLIC = re.compile("[А-Яа-яЁё]")
# Search heuristic only, never an established cross-language synonym.
RU = {}
RU.update({"ё":"yo","ж":"zh","ч":"ch","ш":"sh","щ":"shch","ъ":"","ы":"y","ь":"","э":"e","ю":"yu","я":"ya"})
# Explicit mapping avoids positional ambiguity (including й, ц and х).
RU.update(dict(zip("абвгдезийклмнопрстуфхц",
                   ["a","b","v","g","d","e","z","i","y","k","l","m","n","o","p","r","s","t","u","f","kh","ts"])))
ALIAS_TYPES = {"INN", "USAN", "BAN", "JAN", "RESEARCH_CODE", "RESEARCH CODE"}


def key(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def transliterate(value):
    return "".join(RU.get(c, c) for c in key(value))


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


def resolve_molecule(client, query, *, grls_loader=load_grls, limit=30):
    """Resolve a literal name/brand/code to evidence and bounded search suggestions."""
    if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200 or not any(c.isalnum() for c in query):
        raise ValueError("Enter a nonempty molecule name or identifier")
    if not 1 <= limit <= 50:
        raise ValueError("limit must be 1..50")
    query = query.strip()
    grls = None
    errors = []
    try:
        grls = grls_loader(query, identity_lookup=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        errors.append({"source": "GRLS", "error": str(exc)})
    inn_matches = {}
    for row in (grls or {}).get("products", []):
        inn = row.get("inn")
        if not isinstance(inn, str) or not inn.strip():
            continue
        k = key(inn)
        match = ("literal" if key(query) in {k, key(row.get("product"))}
                 else "transliteration_candidate")
        if k not in inn_matches or match == "literal":
            inn_matches[k] = {"inn": inn, "match": match}
    literal = [x for x in inn_matches.values() if x["match"] == "literal"]
    russian = literal or list(inn_matches.values())
    # If multiple substances match a brand or transliteration, stop rather than
    # mixing their clinical records. A translated name is only a search hint.
    search_query = query
    if len(russian) == 1 and CYRILLIC.search(russian[0]["inn"]):
        search_query = transliterate(russian[0]["inn"])
    elif CYRILLIC.search(query):
        search_query = transliterate(query)
    chembl = None
    if len(russian) <= 1:
        try:
            chembl = _search(client, search_query, limit)
        except (SourceError, OSError, ValueError, KeyError, TypeError) as exc:
            errors.append({"source": "ChEMBL", "error": str(exc)})
    exact = (chembl or {}).get("exact", [])
    status = "unresolved"
    if len(russian) > 1 or len(exact) > 1:
        status = "ambiguous"
    elif len(exact) == 1 and chembl["complete_page"]:
        status = "unique_source_candidate"
    elif len(exact) == 1:
        status = "truncated_search_requires_review"
    elif len(russian) == 1:
        status = "russian_name_candidate"
    terms = [search_query] if not ID.fullmatch(search_query) else []
    if status == "unique_source_candidate":
        row = exact[0]
        preferred = row["preferred_name"]
        choices = ([preferred] if preferred else []) + terms + [
            s["name"] for s in row["synonyms"] if s["type"] in ALIAS_TYPES]
        terms = []
        for name in choices:
            if (isinstance(name, str) and 1 <= len(name.strip()) <= 200
                    and not ID.fullmatch(name) and key(name) not in {key(t) for t in terms}):
                terms.append(name.strip())
            if len(terms) == 7:
                break
    if status in {"ambiguous", "truncated_search_requires_review"}:
        terms = []
    return {"schema": "pharmaradar.commercial.identity_resolution.v1",
            "query": query, "status": status, "review_status": "pending",
            "clinical_search_terms": terms,
            "russian_inn_candidate": russian[0]["inn"] if len(russian) == 1 else None,
            "russian_name_candidates": russian, "grls": grls, "chembl": chembl,
            "search_query": search_query, "errors": errors,
            "limitations": [
                "ChEMBL candidates are not independent identity, formulation or indication approval.",
                "Bounded search; incomplete pages or multiple exact identities require review.",
                "Transliteration is a query heuristic, not evidence of equivalence.",
                "GRLS evidence is a dated active-products snapshot, not a live registration check.",
                "No rank, price, clinical efficacy or commercial right is inferred."]}

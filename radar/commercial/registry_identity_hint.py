"""Bounded registry spelling hints when Russian INN resolution has no exact hit.

A registry spelling match is not evidence of chemical identity. Never override
a conflict, ambiguity, truncated ChEMBL hit or a reviewed crosswalk.
"""
from .identity_resolution import CYRILLIC, transliteration_variants, key
from .catboost import discover_program

ELIGIBLE = {"unresolved", "russian_name_candidate"}

def probe(client, identity, *, lookup=discover_program, max_variants=4):
    terms = identity.get("clinical_search_terms") or []
    unverified_terms = (
        identity.get("clinical_search_terms_verified") is False
        and identity.get("clinical_search_terms_basis") == "unverified_transliteration_search_hints"
    )
    if (identity.get("status") not in ELIGIBLE or (terms and not unverified_terms)
            or not CYRILLIC.search(str(identity.get("query") or ""))
            or not 1 <= max_variants <= 8):
        return identity
    names=identity.get("russian_name_candidates") or []
    if len(names)>1:
        return identity
    seed=identity.get("russian_inn_candidate") or identity["query"]
    variants=transliteration_variants(seed,limit=max_variants)
    observations=[]
    matched={}
    for term in variants:
        try:
            report=lookup(client,{"label":term,"search_terms":[term],"identity_status":"unverified_spelling_hint"},20,max_pages=1)
            exact=[r for r in report.get("exact_matches",[]) if
                set(r.get("matched_intervention_types",[])) & {"DRUG","BIOLOGICAL"}
                and any(key(n)==key(term) for n in r.get("matched_interventions",[]))]
            observations.append({"term":term,"searches":report.get("searches",[]),
                                 "exact_drug_ncts":[r["nct"] for r in exact if r.get("nct")]})
            if exact:
                matched[key(term)]=term
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
            observations.append({"term":term,"status":"source_unavailable","error":type(exc).__name__})
    result=dict(identity,registry_spelling_probe={"status":"one_spelling_candidate" if len(matched)==1 else
        "ambiguous_spelling_candidates" if matched else "no_exact_drug_in_checked_searches",
        "max_variants":max_variants,"page_limit":1,"observations":observations,
        "identity_confirmed":False,"usable_in_financial_model":False})
    if len(matched)==1:
        result.update(status="transliteration_registry_search_only",clinical_search_terms=list(matched.values()),
                      clinical_search_terms_basis="unverified_transliteration_search_hints",
                      clinical_search_terms_verified=False, international_inn_candidate=None)
    elif len(matched)>1:
        result.update(status="ambiguous_registry_spelling",clinical_search_terms=[])
    return result

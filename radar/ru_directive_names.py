"""Exact, versioned Russian ICD labels for document-local cohort attribution.

No diagnosis aliases, fuzzy matching or disease-to-therapy mapping. A bounded
case transformation is a lexical hypothesis, not clinical coding validation.
"""
from collections import defaultdict
from hashlib import sha256
import re
import unicodedata

CODE = re.compile(r"[A-Z]\d{2}(?:\.[A-Z0-9]{1,4})?")
HEX = re.compile(r"[0-9a-f]{64}")
OID = "1.2.643.5.1.13.13.11.1005"
VERSION = "2.27"


def key(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().replace("ё", "е").split())


def instrumental(label):
    """Limited feminine nominative forms, optionally followed by genitive nouns.

    Generate only one head noun with a possible feminine adjective immediately
    before it. Do not remove qualifiers, punctuation or numeric subtype labels.
    """
    words = label.split()
    if not 1 <= len(words) <= 4 or not all(re.fullmatch(r"[а-я]{3,40}", w) for w in words):
        return None
    head = 1 if words[0].endswith("ая") and len(words) >= 2 else 0
    noun = words[head]
    if noun.endswith("ия"):
        inflected = noun[:-2] + "ией"
    elif noun.endswith(("ость", "знь")):
        inflected = noun + "ю"
    elif noun.endswith("а"):
        inflected = noun[:-1] + ("ей" if noun[-2] in "жчшщц" else "ой")
    else:
        return None
    words[head] = inflected
    if head:
        words[0] = words[0][:-2] + "ой"
    return " ".join(words)


class NameIndex:
    def __init__(self, en, ru, sources):
        # Inputs originate in the existing parsed WHO and hash-pinned NSI loaders.
        # Do not silently replace these with guideline titles or user aliases.
        receipts = [sources.get(k, {}) for k in ("en", "ru")]
        self.receipt = dict(status="source_unavailable", reason="reference_receipt_missing_or_invalid")
        self.forms = defaultdict(set)
        self.codes = set()
        if not all(isinstance(r, dict) and r.get("status") == "found" and HEX.fullmatch(str(r.get("sha256", ""))) for r in receipts):
            return
        if not en or not ru:
            return
        for code, names in ru.items():
            if not CODE.fullmatch(code) or not isinstance(names, list):
                continue
            for name in names:
                if not isinstance(name, str) or not 3 <= len(name) <= 160:
                    continue
                label = key(name)
                # Preserve punctuation and qualifiers. Labels with disjunction,
                # exclusions etc. are handled conservatively by the caller.
                self.forms[("exact", label)].add(code)
                self.forms[("surface", label)].add(code)
                inflected = instrumental(label)
                if inflected:
                    self.forms[("surface", inflected)].add(code)
        self.codes = set(en) & set(ru)
        self.receipt = dict(status="found", oid=OID, version=VERSION,
                            nsi_sha256=receipts[1]["sha256"], who_sha256=receipts[0]["sha256"],
                            provenance="existing_pinned_nsi_mirror_and_who_reference",
                            currentness_verified=False)

    def lookup(self, phrase, *, exact=False):
        if self.receipt["status"] != "found":
            return dict(status="reference_unavailable", codes=[])
        label = key(phrase)
        candidates = sorted(self.forms.get(("exact" if exact else "surface", label), ()))
        result = dict(status="no_exact_name", codes=candidates,
                      name_sha256=sha256(label.encode()).hexdigest(),
                      match_basis="exact_reference_label" if exact else "bounded_reference_surface_form")
        if len(candidates) > 1:
            result["status"] = "ambiguous_reference_name"
        elif len(candidates) == 1:
            result["status"] = "unique_reference_name" if candidates[0] in self.codes else "code_not_in_both_references"
        return result

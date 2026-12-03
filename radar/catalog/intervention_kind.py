"""Classify the complete named intervention independently of its reference ID and trial role."""
from functools import lru_cache
import re

from .molecule_normalization import CLASS, REGIMEN, generic, nonspecific_name, normalize
from .unii_cards import CONTROL


# A donor/source and processing qualifiers can describe a material, including when
# a substance dictionary gives it an ID. Full matches protect purified constituents.
_MATERIAL = re.compile(
    r"(?:(?:pooled|pasteuri[sz]ed|fresh|frozen|donated|donor|autologous|allogeneic|"
    r"whole|raw|expressed|maternal|mother's own|human|bovine|porcine|breast|platelet[- ](?:rich|poor))[ -]+)*"
    r"(?:milk|breastmilk|plasma|serum|whole blood|blood|saliva|colostrum|stool)"
)
_DUMMY = re.compile(r"(?:(?:matching|matched|inactive|inert|blank) )?(?:dummy|vehicle|blank analog(?:ue)?)"
                    r"(?: (?:for |of )?.+)?")
_COMBINATION = re.compile(r"\b(?:combination (?:of|with|regimen|therapy|product)|combined with|"
                          r"co-administered with|followed by)\b|\b(?:versus|plus)\s+(?=\w)")
_ARM_STEM = re.compile(r"(?:arm|cohort|dose|level|group)[a-z]{2,}")
_NARRATIVE = re.compile(r"\b(?:patients?|subjects?|participants?)\s+(?:in|who|will|were|with|are)\b|"
                        r"\b(?:receiv(?:e|es|ed|ing)|administered|randomi[sz]ed|will (?:take|be|use))\b")
_DEFINED_PRODUCT = re.compile(r"^(?:(?:fluorine|gallium|lutetium|indium|iodine|technetium|copper) "
                              r"(?:[a-z]{1,2} )?\d{1,3}\b|(?:human|recombinant|purified|plasma[- ]derived)\b"
                              r".*\b(?:esterase|protease|proteinase|peptidase)[ -]inhibitor\b)")


@lru_cache(maxsize=160000)
def entity_kind(label):
    """Only positive evidence can classify an object; a residual name has unspecified type."""
    key = normalize(label)
    if CONTROL.search(key) or _DUMMY.fullmatch(key) or nonspecific_name(key) == "control":
        return "control"
    if _MATERIAL.fullmatch(key):
        return "biological_material"
    if (CLASS.fullmatch(key) or nonspecific_name(key)) and not _DEFINED_PRODUCT.search(key):
        return "class_or_procedure"
    if REGIMEN.search(key) or _COMBINATION.search(key) or re.search(r"\(\s*(?:\+|plus\b)\s*[a-z0-9]",key):
        return "regimen_or_alternatives"
    if _NARRATIVE.search(key):
        return "narrative"
    if generic(key) and not _ARM_STEM.fullmatch(key) and not re.fullmatch(r"\d{2,}(?:-\d{2,})+",key):
        return "unspecified"
    return "named_intervention"

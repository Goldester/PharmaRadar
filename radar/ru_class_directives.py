"""Conservative lexical class targets in graded Russian treatment directives.

No disease-to-therapy mapping, ATC mapping, INN expansion or clinical approval.
Only local text supplied by the existing document identity/rights boundary.
"""
import hashlib
import re
import unicodedata
from bisect import bisect_right

# Original lexical patterns, not an imported classification or drug list.
# These are bounded recognition hints, never a comprehensive taxonomy.
PATTERNS = (
    ("sglt2_inhibitors", "pharmacological_class", r"(?:ингибитор[а-я]*\s+(?:(?:натрий[ -]*глюкоз[а-я]*\s+котранспортер[а-я]*|натрийзависим[а-я]*\s+глюкозн[а-я]*\s+котранспортер[а-я]*)\s*(?:2(?:[ -]*го)?\s*(?:тип[а-я]*)?)|(?:нглт|sglt)[ -]*2)|(?:и[ -]*(?:нглт|sglt)[ -]*2|(?:нглт|sglt)[ -]*2[ -]*ингибитор[а-я]*)|ингибитор[а-я]*\s+натрий[ -]*глюкоз[а-я]*\s+котранспорт[а-я]*\s+2)"),
    ("ace_inhibitors", "pharmacological_class", r"(?:ингибитор[а-я]*\s+(?:апф|ангиотензинпревращающ[а-я]*\s+фермент[а-я]*)|иапф)"),
    ("angiotensin_receptor_blockers", "pharmacological_class", r"(?:блокатор[а-я]*\s+рецептор[а-я]*\s+ангиотензин[а-я]*\s*(?:ii|2)|бра)"),
    ("glp1_receptor_agonists", "pharmacological_class", r"агонист[а-я]*\s+рецептор[а-я]*\s+(?:гпп[ -]*1|glp[ -]*1|глюкагоноподобн[а-я]*\s+пептид[а-я]*[ -]*1)"),
    ("nonsteroidal_mra", "pharmacological_class", r"нестероидн[а-я]*\s+антагонист[а-я]*\s+минералокортикоидн[а-я]*\s+рецептор[а-я]*"),
    ("mra", "pharmacological_class", r"антагонист[а-я]*\s+минералокортикоидн[а-я]*\s+рецептор[а-я]*"),
    ("antiseizure_medicines", "therapeutic_group", r"(?:противоэпилептическ[а-я]*|противосудорожн[а-я]*|антиэпилептическ[а-я]*)\s+(?:лекарственн[а-я]*\s+)?(?:препарат[а-я]*|средств[а-я]*)"),
    ("beta_blockers", "pharmacological_class", r"(?:бета|β)[ -]*(?:адрено)?блокатор[а-я]*"),
    ("calcium_channel_blockers", "pharmacological_class", r"блокатор[а-я]*\s+(?:медленн[а-я]*\s+)?кальциев[а-я]*\s+канал[а-я]*"),
    ("statins", "pharmacological_class", r"статин[а-я]*"),
    ("anticoagulants", "therapeutic_group", r"(?:пероральн[а-я]*\s+)?антикоагулянт[а-я]*"),
    ("glucocorticoids", "pharmacological_class", r"глюкокортикоид[а-я]*"),
    ("proton_pump_inhibitors", "pharmacological_class", r"ингибитор[а-я]*\s+протонн[а-я]*\s+помп[а-я]*"),
    ("diuretics", "therapeutic_group", r"диуретик[а-я]*"),
    ("antibacterial_medicines", "therapeutic_group", r"антибактериальн[а-я]*\s+(?:лекарственн[а-я]*\s+)?(?:препарат[а-я]*|средств[а-я]*)"),
)
CLASSES = [(key, kind, re.compile(r"(?<!\w)(?:" + pattern + r")(?!\w)", re.I)) for key, kind, pattern in PATTERNS]
VERB = re.compile(r"\b(?:не\s+)?(?:рекоменду(?:ется|ются|ем)|рекомендован(?:о|а|ы)?)\b", re.I)
GRADE = re.compile(r"(?:Уровень\s+убедительности\s+рекомендаций|УУР)\s*[-–—: ]*\(?\s*([ABCАВС])\s*\)?(?:\s*\(?\s*[,;]?\s*(?:уровень\s+достоверности\s+доказательств|УДД)\s*[-–—: ]*\(?\s*([1-5])\s*\)?)?", re.I)
GRADE_MAP = dict(zip("АВСABC", "ABCABC"))
COMMENT = re.compile(r"\b(?:комментар(?:ий|ии|иев)|обоснование|примечание)\s*:", re.I)
NEG = re.compile(r"\b(?:не\s+рекоменду\w+|не\s+следует|противопоказан\w+|не\s+показан\w+|избегать|отмен\w+|прекрат\w+|воздержаться|замен\w+|не\s+назнач\w+|не\s+примен\w+)\b", re.I)
PATIENT = re.compile(r"^(?:(?:всем|у|для)\s+)?(?:пациент\w+|больн\w+|взросл\w+|дет\w+|подрост\w+|женщин\w+)\b", re.I)
ACTION_WORD = r"(?:назнач\w+|примен\w+|использ\w+|добав\w+|начат\w+|начин\w+|прием\w*|терапи\w+)"
ACTION = re.compile(r"^(?:"+ACTION_WORD+r"\s+){0,2}", re.I)
LEADING_BACKGROUND = re.compile(r"^(?:в\s+дополнение\s+к|на\s+фоне)\b", re.I)
CONTEXT = re.compile(r"\b(?:на\s+фоне|в\s+дополнение\s+к|после|при\s+(?:неэффективности|непереносимости|применении|приеме|лечении)|по\s+сравнению\s+с|вместо)\b", re.I)
RELATION = re.compile(r"(?:\+|\b(?:или|либо|комбинац\w+|сочетан\w+|совместно)\b)", re.I)
NONTHERAPY = re.compile(r"\b(?:мониторинг\w*|контролировать|оценк\w+|измер\w+|исследован\w+|скрининг\w*|диагност\w+|анализ\w*)\b", re.I)
BULLETS = " \t•●▪·*–—-\uf0b7"


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).replace("\xad", "").replace("ё", "е").replace("Ё", "Е").replace("‑", "-").replace("–", "-").split())


def mentions(text):
    found = [(m.start(), m.end(), key, kind, m[0]) for key, kind, p in CLASSES for m in p.finditer(text)]
    out = []
    for start, end, key, kind, literal in sorted(found, key=lambda x: (x[0], -(x[1]-x[0]))):
        if out and start < out[-1]["span"][1]:
            continue
        out.append(dict(class_id="ru_lexical:"+key, class_kind=kind, literal=literal, span=[start,end]))
    return out


def prefix_context(before):
    # First-person panel voice and bounded pre-directive clinical/background clauses.
    stripped = re.sub(r"(?:^|\s)мы$", "", before, flags=re.I).strip()
    return not stripped or PATIENT.match(stripped) or LEADING_BACKGROUND.match(stripped)


def directive(statement):
    """Only an immediate action object or exact class subject becomes a target."""
    s = norm(statement).strip(BULLETS)
    verbs = list(VERB.finditer(s))
    if len(verbs) != 1 or COMMENT.search(s):
        return None
    v = verbs[0]
    before, after = s[:v.start()].strip(), s[v.end():].lstrip()
    all_hits = mentions(s)
    prefix = mentions(before)
    subject = len(prefix) == 1 and prefix[0]["span"] == [0, len(before)]
    if before and not subject and not prefix_context(before):
        return None
    if subject:
        target = all_hits[0]
        if NONTHERAPY.search(after):
            return None
    else:
        local_start = ACTION.match(after).end()
        if PATIENT.match(after):
            # An explicit action after a bounded dative patient/cohort clause.
            # Prior class mentions or competing actions prevent a safe match.
            action = re.search(r"\b"+ACTION_WORD+r"\s+", after[:280], re.I)
            if not action or mentions(after[:action.start()]) or NONTHERAPY.search(after[:action.start()]) or re.search(r"[.;:]", after[:action.start()]):
                return None
            local_start = action.start() + ACTION.match(after[action.start():]).end()
        elif NONTHERAPY.search(after[:80]) and not local_start:
            return None
        start = v.end() + len(s[v.end():]) - len(after) + local_start
        target = next((h for h in all_hits if h["span"][0] == start), None)
    if target is None:
        return None
    others = [dict(h, relation="unresolved_context") for h in all_hits if h is not target]
    tail = s[target["span"][1]:]
    context = CONTEXT.search(tail)
    cut = target["span"][1] + context.start() if context else len(s)
    # Keep compound or alternative actions as a single unresolved class candidate.
    ambiguous = bool(RELATION.search(s[target["span"][1]:cut]) or re.match(r"^[\s,;]*(?:и\b|а\s+также\b)", tail, re.I))
    for h in others:
        if h["span"][1] <= v.start() and LEADING_BACKGROUND.match(before):
            h["relation"] = "explicit_background_or_comparison_context"
        elif context and h["span"][0] >= cut and not RELATION.search(s[target["span"][1]:cut]):
            h["relation"] = "explicit_background_or_comparison_context"
        else:
            ambiguous = True
    candidate = bool(v[0].casefold().startswith("не ") or NEG.search(s) or ambiguous or NONTHERAPY.search(tail[:max(0, cut-target["span"][1])]))
    return dict(target=dict(target, relation="explicit_class_target"), context=others,
                candidate=candidate, reason="negative_or_ambiguous_class_context" if candidate else None)


def extract_rows(blocks, doc, receipt, cohort_fields, *, name_index=None):
    """Reuse validated treatment chapter boundaries and hash the source block."""
    from radar.ru_directive_scope import assess as assess_scope
    offsets, locations, parts, pos = [], [], [], 0
    for page, lines in blocks:
        for section, line in lines:
            offsets.append(pos)
            locations.append((page, section))
            parts.append(line+"\n")
            pos += len(line)+1
    text = "".join(parts)
    starts = []
    # A bounded line-start prefix, not a sentence anywhere in a comment.
    for m in re.finditer(r"(?m)^[ \t]*[•●▪·*–—\-\uf0b7]?[ \t]*(?P<start>[^\n]{0,280}?\b(?:не\s+)?(?:рекоменду(?:ется|ются|ем)|рекомендован(?:о|а|ы)?)\b)", text, re.I):
        start = m.start("start")
        before = norm(m["start"][:VERB.search(m["start"]).start()]).strip(BULLETS)
        prefix = mentions(before)
        if prefix_context(before) or len(prefix)==1 and prefix[0]["span"]==[0,len(before)]:
            starts.append(start)
    rows, seen, boundary = [], set(), 0
    for grade in GRADE.finditer(text):
        previous, boundary = boundary, grade.end()
        j = bisect_right(starts, grade.start())-1
        if j < 0 or starts[j] < previous:
            continue
        start = starts[j]
        raw = text[start:grade.start()]
        if len(raw)>2200 or COMMENT.search(raw):
            continue
        statement = " ".join(raw.split())
        parsed = directive(statement)
        if parsed is None:
            continue
        digest = hashlib.sha256(statement.encode()).hexdigest()
        page, section = locations[bisect_right(offsets,start)-1]
        last, grade_section = locations[bisect_right(offsets,grade.end()-1)-1]
        if grade_section != section or last-page > 2:
            continue
        anchor=(digest,section,page)
        if anchor in seen:
            continue
        seen.add(anchor)
        target, candidate = parsed["target"], parsed["candidate"]
        cohort = cohort_fields(statement, doc)
        cohort["individual_drug_applicability_verified"] = False
        cohort["class_cohort_requires_review"] = True
        normalized = norm(statement)
        # Explicit mention metadata, not an interpreted eligibility predicate.
        cohort["egfr_mentions_in_block"] = [dict(operator=m[1], value=m[2].replace(",","."), unit="mL/min/1.73m2")
            for m in re.finditer(r"\b(?:рскф|скф)\s*(>=|<=|≥|≤|>|<|=)\s*(\d{1,3}(?:[.,]\d+)?)\s*мл\s*/\s*мин\s*/\s*1[.,]73\s*м(?:2|²)", normalized, re.I)]
        cohort["etiology_mentions_in_block"] = sorted(set(m[0].casefold() for m in re.finditer(r"\b(?:недиабетическ[а-я]*|диабетическ[а-я]*)\s+этиологи[а-я]*\b", normalized, re.I)))
        if candidate:
            cohort.update(age=None,severity=None,stage=None,population=[])
        status = "needs_manual_review" if candidate else "machine_extracted_needs_clinical_review"
        rows.append(dict(doc_id=doc["id"], country="RU", kind="class", original=target["literal"],
            class_id=target["class_id"], class_kind=target["class_kind"], class_mentions=[target,*parsed["context"]],
            class_mapping_basis="bounded_lexical_pattern_not_atc", class_span_basis="normalized_statement",
            class_context_reason=parsed["reason"], inns=[], drug_mentions=[], regimen_mentions=[],
            route=None, form=None, line=None, cohort=cohort, polarity=None if candidate else "positive",
            strength=dict(system="RU_UUR_UDD",uur=GRADE_MAP[grade[1].upper()],udd=int(grade[2]) if grade[2] else None),
            statement="Explicit class wording in a graded treatment block; check full source, scope and regimen.",
            fragment=None, fragment_status="link_only_reuse_not_cleared", section=section,
            source_url=doc["url"]+"#page="+str(page), locator=dict(pdf_page=page,pdf_page_end=last,statement_sha256=digest,
                document_sha256=receipt["sha256"], code_version=doc["locator"]["code_version"]),
            document_catalog_status=doc.get("catalog_status"),document_publication_date=doc.get("publication_date"),
            document_edition_metadata=receipt.get("edition_metadata"), disease_match_basis=doc["match_basis"],
            evidence_status="class_context_candidate" if candidate else "machine_extracted_class",
            review_status=status, source_status="needs_manual_review" if candidate else "found",
            consumer_drug_projection_allowed=False, redistribution_allowed=False, complete_regimen_verified=False,
            subtype_applicability="not_established", registration=None, actual_use=None,
            timing=dict(status="needs_manual_review" if candidate else "already_recommended_in_edition",
                        edition=doc["edition"],exact_date=None,precision=None,interval=None,evidence_doc_ids=[doc["id"]]),
            grls_name_reference=receipt.get("grls")))
        rows[-1]["directive_scope"] = assess_scope(statement,section,doc,receipt,rows[-1]["locator"],name_index=name_index)
    return rows

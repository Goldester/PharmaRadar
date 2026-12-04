"""CatBoost-to-commercial MVP: resolve ranked molecules to dated CT.gov trials.

CatBoost is a clinical-development signal, not a commercial-success model.
Only exact normalized intervention-name matches are promoted; partial matches
remain review candidates. Market inputs are deliberately left unknown.
"""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
from html import escape
import hashlib
import io
import math
from pathlib import Path
import re
import unicodedata

from .discovery import discover, extract_trial
from .presentation import render_case, render_metrics
from .valuation import render_market_entry
from .sources import Snapshot, SourceClient, SourceError
from .workflow import commercial_actions


MODEL_EVENT = (
    "A new ClinicalTrials.gov study at a higher phase for the molecule "
    "within the next two calendar years."
)
REQUIRED_COLUMNS = {
    "rank", "as_of", "molecule_id", "display", "baseline_phase",
    "trials", "days_since_last_post", "score",
}


def _normal(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return "".join(char for char in value if char.isalnum())


def _search_terms(display):
    terms = [display.strip()]
    # Add a visible development code embedded in a descriptive display name,
    # e.g. "Hepatitis B Virus Antisense Oligonucleotide AHB-137".
    for token in re.findall(r"\b[A-Za-z]{1,10}-?\d{2,}[A-Za-z0-9-]*\b", display):
        if _normal(token) and all(_normal(token) != _normal(old) for old in terms):
            terms.append(token)
    return terms


def from_catboost(path, limit=10):
    """Build a reproducible manifest from the published CatBoost ranking CSV."""
    if not 1 <= limit <= 10:
        raise ValueError("limit must be 1..10")
    path = Path(path)
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
        if not reader.fieldnames or not REQUIRED_COLUMNS.issubset(reader.fieldnames):
            raise ValueError("Not a recognized CatBoost ranking CSV")
        programs = []
        seen_ids = set()
        ranking_date = None
        for expected_rank, row in enumerate(reader, start=1):
            if expected_rank > limit:
                break
            rank = int(row["rank"])
            as_of = date.fromisoformat(row["as_of"])
            molecule_id = row["molecule_id"].strip()
            label = row["display"].strip()
            score = float(row["score"])
            phase = float(row["baseline_phase"])
            trials = int(row["trials"])
            days = int(row["days_since_last_post"])
            if rank != expected_rank:
                raise ValueError("CatBoost ranks must be contiguous from 1")
            if not molecule_id or not label or molecule_id in seen_ids:
                raise ValueError("Missing or duplicate molecule identity in ranking")
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError("Invalid CatBoost score")
            if not math.isfinite(phase) or not 0 <= phase <= 4:
                raise ValueError("Invalid baseline phase")
            if trials < 0 or days < 0:
                raise ValueError("Invalid trial count or days since last posting")
            if ranking_date is None:
                ranking_date = as_of.isoformat()
            elif ranking_date != as_of.isoformat():
                raise ValueError("Ranking contains mixed as_of dates")
            seen_ids.add(molecule_id)
            flags = []
            identity_status = "not_independently_verified"
            if _normal(label) == "humanmilk":
                flags.append(
                    "Manual identity review required: HUMAN MILK may not represent "
                    "a discrete drug candidate suitable for commercial assessment."
                )
                identity_status = "manual_review_required"
            programs.append({
                "id": molecule_id,
                "rank": rank,
                "molecule_id": molecule_id,
                "label": label,
                "search_terms": _search_terms(label),
                "catboost_score": score,
                "baseline_phase": phase,
                "historical_trial_count": trials,
                "days_since_last_post": days,
                "identity_status": identity_status,
                "review_flags": flags,
                "nct": None,
                "indication": None,
                "demand_kind": None,
                "comparators": [],
                "scenarios": {},
                "commercial_evidence": {},
            })
        if len(programs) != limit:
            raise ValueError(f"Expected {limit} ranked rows, found {len(programs)}")
    except (UnicodeDecodeError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError(f"Invalid CatBoost ranking CSV: {exc}") from exc

    return {
        "schema": "pharmaradar.commercial.catboost_manifest.v1",
        "ranking_source": str(path),
        "ranking_sha256": digest,
        "ranking_type": "catboost_phase_transition",
        "ranking_date": ranking_date,
        "model_event": MODEL_EVENT,
        "programs": programs,
        "warning": (
            "CatBoost ranks observed clinical phase-transition activity. Its score "
            "is not probability of approval, clinical benefit, market size, sales "
            "or commercial success. No missing commercial input is imputed."
        ),
    }


def _trial_card(study, snapshot, term, matched_names):
    protocol = study.get("protocolSection") or {}
    identity = protocol.get("identificationModule") or {}
    nct = identity.get("nctId")
    if not isinstance(nct, str) or not re.fullmatch(r"NCT[0-9]{8}", nct):
        return None
    wrapped = Snapshot(snapshot.url, snapshot.retrieved_at, snapshot.sha256, study)
    cohort = extract_trial(wrapped, nct)
    status = protocol.get("statusModule") or {}
    sponsor = protocol.get("sponsorCollaboratorsModule") or {}
    lead = sponsor.get("leadSponsor") or {}
    return {
        "nct": nct,
        "url": "https://clinicaltrials.gov/study/" + nct,
        "title": identity.get("briefTitle"),
        "official_title": identity.get("officialTitle"),
        "conditions": cohort.get("conditions", []),
        "phases": cohort.get("phases", []),
        "overall_status": status.get("overallStatus"),
        "last_update": (status.get("lastUpdatePostDateStruct") or {}).get("date"),
        "lead_sponsor": lead.get("name"),
        "interventions": cohort.get("interventions", []),
        "matched_interventions": matched_names,
        "matched_intervention_types": sorted({
            item.get("type") for item in cohort.get("interventions", [])
            if isinstance(item, dict) and item.get("name") in matched_names and item.get("type")
        }),
        "matched_search_term": term,
        "eligibility": cohort.get("eligibility"),
        "age_min": cohort.get("age_min"),
        "age_max": cohort.get("age_max"),
        "sex": cohort.get("sex"),
        "cohort_context": cohort.get("cohort_context", []),
        "source": snapshot.reference(),
    }


def discover_program(client, program, page_size=20, *, max_pages=3):
    """Search CT.gov by ranked intervention name and keep exact/partial matches apart."""
    if not 1 <= page_size <= 50 or not 1 <= max_pages <= 5:
        raise ValueError("page_size must be 1..50 and max_pages 1..5")
    label = program.get("label")
    terms = program.get("search_terms") or ([label] if isinstance(label, str) else [])
    terms = list(dict.fromkeys(x.strip() for x in terms if isinstance(x, str) and x.strip()))
    if not terms:
        raise ValueError("CatBoost program has no searchable molecule name")

    exact_by_nct = {}
    candidate_by_nct = {}
    searches = []
    for term in terms:
        try:
            snapshot = client.intervention_search(term, page_size)
            if not isinstance(snapshot.payload.get("studies"), list):
                raise ValueError("Registry response missing studies list")
        except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            searches.append({"term": term, "status": "error", "error": str(exc)})
            continue
        pages = [snapshot]
        tokens = set()
        page_error = None
        token = snapshot.payload.get("nextPageToken")
        while token and len(pages) < max_pages:
            if not isinstance(token, str) or token in tokens:
                page_error = "Invalid or repeated registry page token"
                break
            tokens.add(token)
            try:
                page = client.intervention_search(term, page_size, page_token=token)
                if not isinstance(page.payload.get("studies"), list):
                    raise ValueError("Registry page missing studies list")
                pages.append(page)
                token = page.payload.get("nextPageToken")
            except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                page_error = str(exc)
                break
        exact_count = 0
        candidate_count = 0
        scanned = 0
        for page in pages:
            studies = page.payload.get("studies", [])
            scanned += len(studies) if isinstance(studies, list) else 0
            for study in (studies if isinstance(studies, list) else []):
                protocol = study.get("protocolSection") or {}
                arms = protocol.get("armsInterventionsModule") or {}
                interventions = arms.get("interventions") or []
                names = [
                    item.get("name") for item in interventions
                    if isinstance(item, dict) and isinstance(item.get("name"), str)
                ]
                exact_names = [name for name in names if _normal(name) == _normal(term)]
                partial_names = [
                    name for name in names
                    if _normal(term) and _normal(term) != _normal(name)
                    and (_normal(term) in _normal(name) or _normal(name) in _normal(term))
                ]
                if not exact_names and not partial_names:
                    continue
                card = _trial_card(study, page, term, exact_names or partial_names)
                if not card:
                    continue
                nct = card["nct"]
                if exact_names:
                    exact_count += 1
                    existing = exact_by_nct.get(nct)
                    if existing:
                        existing["matched_search_terms"] = sorted(
                            set(existing["matched_search_terms"] + [term])
                        )
                        existing["matched_interventions"] = sorted(
                            set(existing["matched_interventions"] + exact_names)
                        )
                        existing["matched_intervention_types"] = sorted(set(existing["matched_intervention_types"] + card["matched_intervention_types"]))
                    else:
                        card["matched_search_terms"] = [term]
                        exact_by_nct[nct] = card
                    candidate_by_nct.pop(nct, None)
                elif nct not in exact_by_nct:
                    candidate_count += 1
                    existing = candidate_by_nct.get(nct)
                    if existing:
                        existing["matched_search_terms"] = sorted(
                            set(existing["matched_search_terms"] + [term])
                        )
                        existing["matched_interventions"] = sorted(
                            set(existing["matched_interventions"] + partial_names)
                        )
                    else:
                        card["matched_search_terms"] = [term]
                        candidate_by_nct[nct] = card
        searches.append({
            "term": term,
            "status": "partial" if page_error else "ok",
            "reported_count": snapshot.payload.get("totalCount"),
            "results_scanned": scanned,
            "pages_scanned": len(pages),
            "page_truncated": bool(token),
            "page_error": page_error,
            "page_receipts": [p.reference() for p in pages],
            "exact_matches": exact_count,
            "partial_candidates": candidate_count,
            "source": snapshot.reference(),
        })

    exact = sorted(exact_by_nct.values(), key=lambda row: (row.get("last_update") or "", row["nct"]), reverse=True)
    candidates = sorted(candidate_by_nct.values(), key=lambda row: (row.get("last_update") or "", row["nct"]), reverse=True)
    identity_status = program.get("identity_status", "not_independently_verified")
    return {
        "schema": "pharmaradar.commercial.intervention_search.v1",
        "molecule": label,
        "molecule_id": program.get("molecule_id"),
        "identity_status": identity_status,
        "review_flags": program.get("review_flags", []),
        "searches": searches,
        "exact_matches": exact,
        "candidate_matches": candidates,
        "limitations": [
            "Search is bounded to a small number of returned pages for each term; page coverage is explicit.",
            "Only exact normalized intervention names are promoted; partial matches remain candidates.",
            "An exact intervention-name match does not prove a unique substance, indication, dose or commercial right.",
            "Trial eligibility and enrollment are not a Russian addressable-market estimate.",
            "No prevalence, incidence, treatment share, price, net revenue or cost is inferred.",
        ],
    }


def run_catboost_batch(manifest, cache, offline=False, page_size=20,
                       max_queries=5, max_trials_per_molecule=2, *, timeout=8, workers=4):
    if not isinstance(manifest, dict) or manifest.get("ranking_type") != "catboost_phase_transition":
        raise ValueError("Expected a CatBoost phase-transition manifest")
    try:
        date.fromisoformat(manifest.get("ranking_date"))
    except (TypeError, ValueError) as exc:
        raise ValueError("ranking_date must be YYYY-MM-DD") from exc
    if not 1 <= page_size <= 50 or not 1 <= max_queries <= 15:
        raise ValueError("page_size must be 1..50 and max_queries 1..15")
    if not 1 <= max_trials_per_molecule <= 5:
        raise ValueError("max_trials_per_molecule must be 1..5")
    programs = manifest.get("programs")
    if not isinstance(programs, list) or not 1 <= len(programs) <= 10:
        raise ValueError("Expected 1..10 CatBoost programs")
    if not 1 <= workers <= 4 or not 1 <= timeout <= 30:
        raise ValueError("workers must be 1..4 and timeout 1..30 seconds")
    client = SourceClient(Path(cache) / "clinicaltrials", offline=offline, timeout=timeout)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        rows = list(executor.map(
            lambda program: _run_program(program, client, page_size, max_queries,
                                         max_trials_per_molecule),
            (program for program in programs if isinstance(program, dict)),
        ))
    return {
        "schema": "pharmaradar.commercial.catboost_batch.v1",
        "ranking_source": manifest.get("ranking_source"),
        "ranking_sha256": manifest.get("ranking_sha256"),
        "ranking_type": manifest.get("ranking_type"),
        "ranking_date": manifest.get("ranking_date"),
        "model_event": manifest.get("model_event", MODEL_EVENT),
        "programs": rows,
        "warning": (
            "This MVP links the current CatBoost Top-10 to ClinicalTrials.gov. "
            "It does not calculate market size or revenue until indication, "
            "Russian cohort, comparator, price, costs and rights are independently evidenced."
        ),
    }


def _run_program(program, client, page_size, max_queries, max_trials_per_molecule):
    errors = []
    try:
        discovery = discover_program(client, program, page_size)
    except (SourceError, ValueError, KeyError, TypeError) as exc:
        discovery = None
        errors.append({"stage": "clinicaltrials_search", "error": str(exc)})
    if discovery:
        for item in discovery["searches"]:
            if item.get("status") == "error":
                errors.append({"stage": "clinicaltrials_search", "term": item.get("term"),
                               "error": item.get("error")})
        dossiers = []
        dossier_errors = []
        if program.get("identity_status") == "manual_review_required":
            discovery["literature_skipped_reason"] = "Resolve molecule identity before literature-to-market mapping."
        else:
            selected = discovery["exact_matches"][:max_trials_per_molecule]
            molecule_terms = [program.get("label")] + list(program.get("search_terms") or [])
            for trial in selected:
                try:
                    dossier = discover(
                        client, trial["nct"], page_size, max_queries,
                        molecule_terms=molecule_terms,
                    )
                    dossiers.append({
                        "nct": trial["nct"],
                        "trial_title": trial.get("title"),
                        "discovery": dossier,
                    })
                except (SourceError, ValueError, KeyError, TypeError) as exc:
                    dossier_errors.append({"nct": trial["nct"], "error": str(exc)})
                    errors.append({"stage": "literature_discovery", "nct": trial["nct"],
                                   "error": str(exc)})
        discovery["literature_dossiers"] = dossiers
        discovery["literature_dossier_errors"] = dossier_errors
        discovery["literature_dossier_limit"] = {
            "max_trials_per_molecule": max_trials_per_molecule,
            "exact_matches_found": len(discovery["exact_matches"]),
            "deep_dives_completed": len(dossiers),
        }
    return {
        "id": program["id"],
        "rank": program["rank"],
        "molecule_id": program["molecule_id"],
        "label": program["label"],
        "catboost_score": program["catboost_score"],
        "baseline_phase": program["baseline_phase"],
        "historical_trial_count": program["historical_trial_count"],
        "days_since_last_post": program["days_since_last_post"],
        "identity_status": program["identity_status"],
        "review_flags": program["review_flags"],
        "discovery": discovery,
        "price_evidence": [],
        "scenarios": {"low": None, "base": None, "high": None},
        "commercial": commercial_actions(program, None),
        "errors": errors,
    }


def _e(value):
    return escape(str(value) if value is not None else "Нет данных", quote=True)


def _customer_action(row):
    rank = _e(row["rank"])
    discovery = row.get("discovery") or {}
    exact = discovery.get("exact_matches", [])
    target, button = f"protocols-{rank}", "Открыть данные исследований"
    if row.get("identity_status") == "manual_review_required":
        title = "Подтвердите, что именно изучалось"
        request = "Поручите клинической команде сверить название вмешательства, состав и роль в протоколах."
        review = "Вернитесь к оценке рынка после подтверждения отдельного продукта и показания."
        target, button = f"matches-{rank}", "Открыть совпадения для сверки"
    elif row.get("curator_case"):
        title = "Проверьте порог окупаемости для ретатрутида"
        request = ("Попросите аналитиков оценить годовое число пациентов в РФ, подходящих по TRIUMPH‑1, "
                   "а коммерческую команду — указать ожидаемую цену нетто, затраты и возможный канал оплаты.")
        review = ("Введите согласованные параметры и веса сценариев. Если ожидаемая прибыль и риск убытка "
                  "устраивают команду, а достижимое число назначений покрывает порог, "
                  "проверьте доступность прав и сравните условия разработки, лицензии и трансфера.")
        target, button = "threshold-calc", "Рассчитать порог окупаемости"
    elif not exact:
        title = "Подтвердите препарат по протоколу"
        request = "Запросите у разработчика код препарата, синонимы и номера исследований."
        review = "После сверки выберите показание для оценки и запросите данные по российской когорте."
        target, button = f"matches-{rank}", "Проверить результаты поиска"
    else:
        patient_trials = [trial for trial in exact if any(
            not condition.casefold().startswith("healthy") for condition in trial.get("conditions") or []
        )]
        if not patient_trials:
            title = "Запросите данные исследования у пациентов"
            request = "Попросите разработчика указать целевое показание и предоставить протокол исследования у пациентов."
            review = "Перейдите к оценке российского рынка, когда будут определены показание и критерии когорты."
        else:
            trial = patient_trials[0]
            early = {"EARLY_PHASE1", "PHASE1"}
            early_only = all(set(item.get("phases") or []) <= early and item.get("phases")
                             for item in patient_trials)
            if early_only:
                title = "Запросите клинические данные перед оценкой рынка"
                request = (f"Попросите клиническую команду проверить популяцию и результаты {trial['nct']}. "
                           "У разработчика уточните целевое показание и планы следующей фазы.")
                review = "Если показание подтверждено, оцените российскую когорту и проверьте условия доступа к рынку."
            else:
                title = "Выберите показание и оцените российскую когорту"
                request = (f"Поручите клинической команде сверить критерии {trial['nct']} и другие изучаемые "
                           "показания. Для выбранного показания запросите число подходящих пациентов в РФ за год.")
                review = "С этими данными проверьте доступ, цену и затраты перед выбором коммерческого маршрута."
    return (f'<aside class="customer-action" aria-labelledby="action-{rank}"><h3 id="action-{rank}">'
            f'Что делать дальше · {_e(title)}</h3><p>{_e(request)}</p>'
            f'<p><b>Когда вернуться к решению.</b> {_e(review)}</p>'
            f'<a class="action-link" href="#{target}">{_e(button)}</a></aside>')


def render_catboost(batch, metrics=None):
    """Create a self-contained, offline HTML review page for the CatBoost Top-10."""
    programs = batch.get("programs", [])
    discoveries = [p.get("discovery") or {} for p in programs]
    trials = sum(bool(item.get("exact_matches")) for item in discoveries)
    epidemiology = sum(any(d["discovery"].get("evidence_candidates")
                           for d in item.get("literature_dossiers", [])) for item in discoveries)
    out = [
        '<!doctype html><html lang="ru"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>PharmaRadar · CatBoost Commercial MVP</title>',
        '<style>body{font:16px system-ui;max-width:1180px;margin:28px auto;padding:0 16px;color:#183148}table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #d8dee6;text-align:left;padding:8px;vertical-align:top;overflow-wrap:anywhere}section{margin:26px 0;padding:16px;border:1px solid #cad4df;border-radius:8px}small{color:#536579}a{color:#176193}.warn{background:#fff4d8;padding:10px;border-radius:6px}.pill{display:inline-block;padding:2px 7px;border-radius:12px;background:#edf1f5;font-size:12px}details{margin:10px 0}</style>',
        '<style>.customer-action{margin:16px 0;padding:16px 18px;background:#eaf5f6;border-left:4px solid #17636a;border-radius:6px}.customer-action h3{margin:0}.action-link{display:inline-block;padding:8px 13px;color:#fff;background:#175b63;border-radius:5px;font-weight:600;text-decoration:none}.action-link:hover{text-decoration:underline}.action-link:focus-visible{outline:3px solid #183148;outline-offset:3px}</style>',
        '<style>.entry-grid,.valuation-grid,.valuation-results{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(270px,100%),1fr));gap:12px}.entry-bar{display:grid;grid-template-columns:82px 1fr 60px;align-items:center;gap:8px;margin:8px 0}.entry-bar meter{width:100%;height:18px;accent-color:#17636a}.valuation-grid article,.valuation-results li{border:1px solid #d1dfe0;border-radius:8px;padding:12px;background:#f5f9fa}.valuation-grid h4{margin:0 0 7px}.valuation-grid p{margin:8px 0;font-size:14px}.valuation-results{list-style:none;padding:0}.valuation-results strong{display:block;font-size:20px}.status{display:inline-block;border-radius:12px;padding:2px 8px;background:#dcefee;font:13px monospace}.status.missing{background:#eceff1}.status.benchmark{background:#fff0c4}.status.scenario{background:#e3e9ff}</style>',
        '<h1>PharmaRadar · коммерческий MVP на новом CatBoost Top-10</h1>',
        f'<p>Срез рейтинга: {_e(batch.get("ranking_date"))} · источник: {_e(batch.get("ranking_source"))}</p>',
        f'<p>SHA-256 рейтинга: <small>{_e(batch.get("ranking_sha256"))}</small></p>',
        '<p class="warn">CatBoost v1 ранжирует молекулы по регистрации нового исследования более высокой '
        'фазы в течение двух лет. В отчёте показан балл ранжирования без вероятностной калибровки. '
        'Балл не является вероятностью одобрения, клинической эффективности, '
        'продаж или коммерческого успеха.</p>',
        f'<p>Точные совпадения в ClinicalTrials.gov: <b>{trials} из {len(programs)}</b>. '
        f'Численные фрагменты для проверки в Europe PMC: <b>{epidemiology} из {len(programs)}</b>. '
        'Фрагменты из поиска требуют сверки с первоисточником.</p>',
        render_metrics(metrics),
        render_market_entry(),
        '<h2>Краткий список</h2><table><tr><th>Место</th><th>Молекула</th><th>CatBoost score</th><th>Фаза на дату среза</th><th>Исторические NCT</th><th>Дней с последней публикации</th><th>Точные совпадения CT.gov</th><th>Идентичность</th></tr>',
    ]
    for row in programs:
        discovery = row.get("discovery") or {}
        out.append(
            f'<tr><td>{_e(row.get("rank"))}</td><td><a href="#rank-{_e(row.get("rank"))}">{_e(row.get("label"))}</a></td>'
            f'<td>{_e(row.get("catboost_score"))}</td><td>{_e(row.get("baseline_phase"))}</td>'
            f'<td>{_e(row.get("historical_trial_count"))}</td><td>{_e(row.get("days_since_last_post"))}</td>'
            f'<td>{len(discovery.get("exact_matches", [])) if discovery else "Нет поиска"}</td>'
            f'<td>{_e(row.get("identity_status"))}</td></tr>'
        )
    out.append('</table>')
    for row in programs:
        out.append(
            f'<section id="rank-{_e(row.get("rank"))}"><h2>№ {_e(row.get("rank"))} · {_e(row.get("label"))}</h2>'
            f'<p>CatBoost score: <b>{_e(row.get("catboost_score"))}</b> · '
            f'исходная фаза: {_e(row.get("baseline_phase"))} · '
            f'исторических NCT: {_e(row.get("historical_trial_count"))} · '
            f'дней с последней публикации: {_e(row.get("days_since_last_post"))}</p>'
        )
        out.append(_customer_action(row))
        for flag in row.get("review_flags", []):
            out.append(f'<p class="warn">{_e(flag)}</p>')
        if row.get("curator_case"):
            out.append(render_case(row["curator_case"]))
        discovery = row.get("discovery")
        if discovery:
            exact = discovery.get("exact_matches", [])
            out.append(f'<h3 id="protocols-{_e(row["rank"])}">Точные совпадения по названию вмешательства: {len(exact)}</h3>')
            if exact:
                out.append('<table><tr><th>NCT / исследование</th><th>Показания</th><th>Фаза</th><th>Статус</th><th>Спонсор</th><th>Тип вмешательства</th><th>Совпавшее вмешательство</th></tr>')
                for trial in exact:
                    out.append(
                        f'<tr><td><a href="{_e(trial.get("url"))}" rel="noopener noreferrer">{_e(trial.get("nct"))}</a><br>{_e(trial.get("title"))}</td>'
                        f'<td>{_e(", ".join(trial.get("conditions") or []))}</td>'
                        f'<td>{_e(", ".join(trial.get("phases") or []))}</td>'
                        f'<td>{_e(trial.get("overall_status"))}</td><td>{_e(trial.get("lead_sponsor"))}</td>'
                        f'<td>{_e(", ".join(trial.get("matched_intervention_types") or []))}</td>'
                        f'<td>{_e(", ".join(trial.get("matched_interventions") or []))}</td></tr>'
                    )
                out.append('</table>')
                for trial in exact:
                    out.append(f'<details><summary>{_e(trial.get("nct"))}: критерии и детали протокола</summary>')
                    out.append(f'<p>Возраст: {_e(trial.get("age_min"))} – {_e(trial.get("age_max"))}; пол: {_e(trial.get("sex"))}; обновление: {_e(trial.get("last_update"))}</p>')
                    out.append(f'<p>{_e(trial.get("eligibility"))}</p>')
                    out.append(f'<small>Источник: {_e(trial.get("source", {}).get("url"))} · получено {_e(trial.get("source", {}).get("retrieved_at"))} · SHA-256 {_e(trial.get("source", {}).get("sha256"))}</small></details>')
            elif any(item.get("status") == "ok" for item in discovery.get("searches", [])):
                out.append('<p class="warn">Точного совпадения названия в просмотренных страницах ClinicalTrials.gov не найдено. Это не доказывает отсутствие исследований.</p>')
            else:
                out.append('<p class="warn">Запросы к ClinicalTrials.gov не завершились успешно; отсутствие совпадений не установлено.</p>')
            if discovery.get("literature_skipped_reason"):
                out.append(f'<p class="warn">{_e(discovery.get("literature_skipped_reason"))}</p>')
            dossiers = discovery.get("literature_dossiers", [])
            if dossiers:
                out.append('<h3>Поиск эпидемиологических и лечебных данных в Europe PMC</h3>')
                out.append('<p>Ниже — отдельные досье по выбранным NCT. Численные фрагменты являются кандидатами, а не подтверждёнными оценками рынка.</p>')
                for dossier in dossiers:
                    lit = dossier.get("discovery") or {}
                    hits = lit.get("evidence_candidates", [])
                    out.append(f'<details><summary>{_e(dossier.get("nct"))} · {_e(dossier.get("trial_title"))}: численные кандидаты ({len(hits)})</summary>')
                    if hits:
                        out.append('<table><tr><th>Показатель</th><th>Публикация и цитата</th><th>География</th></tr>')
                        for hit in hits:
                            identifiers = " · ".join(
                                value for value in [
                                    ("DOI " + str(hit.get("doi"))) if hit.get("doi") else "",
                                    ("PMID " + str(hit.get("pmid"))) if hit.get("pmid") else "",
                                ] if value
                            )
                            label = (hit.get("article_title") or "Публикация")
                            if hit.get("publication_year"):
                                label += " · " + str(hit["publication_year"])
                            if identifiers:
                                label += " · " + identifiers
                            out.append(
                                f'<tr><td>{_e(hit.get("parameter"))}: <b>{_e(hit.get("raw_value"))}</b></td>'
                                f'<td><a href="{_e(hit.get("url"))}" rel="noopener noreferrer">{_e(label)}</a><p>{_e(hit.get("quote"))}</p></td>'
                                f'<td>{"Россия упомянута в предложении" if hit.get("russia_mentioned") else "Россия в предложении не упомянута"}</td></tr>'
                            )
                        out.append('</table>')
                    else:
                        out.append('<p>Численные фрагменты не найдены в просмотренных аннотациях. Это не доказывает отсутствие данных.</p>')
                    out.append('<p><small>Проверено запросов: ' + _e(len(lit.get("searches", []))) +
                               '; не выполнено из-за лимита: ' + _e(len(lit.get("unsearched", []))) +
                               '. Контекст, знаменатель, период и соответствие когорте требуют проверки.</small></p>')
                    out.append('</details>')
            if discovery.get("literature_dossier_errors"):
                out.append('<p class="warn">Не удалось завершить часть литературных запросов: ' +
                           _e(len(discovery["literature_dossier_errors"])) + '</p>')
            limit = discovery.get("literature_dossier_limit")
            if limit and limit.get("exact_matches_found", 0) > limit.get("deep_dives_completed", 0):
                out.append('<p><small>Глубокий поиск выполнен для ограниченного числа самых недавно обновлённых точных совпадений: ' +
                           _e(limit.get("deep_dives_completed")) + ' из ' +
                           _e(limit.get("exact_matches_found")) + '. Остальные NCT остаются в таблице для отдельного выбора.</small></p>')
            candidates = discovery.get("candidate_matches", [])
            out.append(f'<details><summary id="matches-{_e(row["rank"])}">Частичные совпадения, требующие проверки: {len(candidates)}</summary>')
            if candidates:
                out.append('<ul>')
                for trial in candidates:
                    out.append(f'<li><a href="{_e(trial.get("url"))}" rel="noopener noreferrer">{_e(trial.get("nct"))}</a> · {_e(trial.get("title"))} · {_e(", ".join(trial.get("matched_interventions") or []))}</li>')
                out.append('</ul>')
            else:
                out.append('<p>Нет частичных совпадений на просмотренных страницах.</p>')
            out.append('</details><details><summary>Журнал поисковых запросов</summary><table><tr><th>Термин</th><th>Статус</th><th>Найдено в реестре</th><th>Просмотрено</th><th>Точных совпадений</th></tr>')
            for search in discovery.get("searches", []):
                out.append(f'<tr><td>{_e(search.get("term"))}</td><td>{_e(search.get("status"))}</td><td>{_e(search.get("reported_count", search.get("error")))}</td><td>{_e(search.get("results_scanned"))}</td><td>{_e(search.get("exact_matches"))}</td></tr>')
            out.append('</table></details>')
            for search in discovery.get("searches", []):
                source = search.get("source") or {}
                if source.get("url"):
                    out.append(f'<small>Поиск "{_e(search.get("term"))}": <a href="{_e(source.get("url"))}" rel="noopener noreferrer">ответ ClinicalTrials.gov</a> · получено {_e(source.get("retrieved_at"))} · SHA-256 {_e(source.get("sha256"))}</small><br>')
        else:
            out.append(f'<p id="matches-{_e(row["rank"])}" class="warn">Поиск не выполнен. Результат и коммерческие поля остаются неизвестными.</p>')
        out.append('<h3>Коммерческая оценка</h3><p>Размер рынка, российская когорта, цена нетто, доля рынка, затраты и выручка пока не рассчитаны. Никакие значения не подставлены автоматически без подтверждённых источников.</p>')
        commercial = row.get("commercial", {})
        route_labels = {
            "development": ("Своя разработка", "Проверить клиническую ценность, свободу действий, бюджет и возможности разработки."),
            "licensing": ("Лицензирование", "Подтвердить клиническую ценность, территориальные права и параметры сделки."),
            "manufacturing": ("Трансфер и локализация", "Установить права на производство, требования к площадке, интерес заказчика и условия контракта."),
        }
        statuses = {"needs_evidence": "Требуются данные", "deprioritize": "Есть документированный барьер",
                    "ready_for_due_diligence": "Готов к предварительной проверке"}
        for route in commercial.get("routes", []):
            label, next_step = route_labels[route["action"]]
            out.append(f'<p><b>{label}.</b> <span class="pill">{statuses[route["status"]]}</span> {next_step}</p>')
        out.append('<p><b>Отказ от проработки.</b> Оснований пока недостаточно. Пересмотреть при '
                   'подтверждённом барьере или неокупаемости доступных вариантов.</p>')
        for error in row.get("errors", []):
            out.append(f'<p class="warn">{_e(error.get("stage"))}: {_e(error.get("error"))}</p>')
        out.append('</section>')
    out.append(
        '<script>document.addEventListener("click",event=>{const link=event.target.closest("a.action-link");'
        'if(!link)return;const details=document.getElementById(link.hash.slice(1))?.closest("details");'
        'if(details)details.open=true;});</script>'
    )
    out.append('<p><small>PharmaRadar MVP · автоматически найденные реестровые записи являются кандидатами для аналитической проверки, а не инвестиционной рекомендацией или готовым коммерческим заключением.</small></p></html>')
    return "\n".join(out)

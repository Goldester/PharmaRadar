"""Native source parsers shared by the research pilot and local workspace."""
import csv
import html
import json
import re
import unicodedata
from collections import defaultdict


def card(source, study_id, snapshot, protocol, results, structured):
    return dict(source=source, study_id=study_id, snapshot=snapshot,
                protocol_text=protocol, result_text=results, structured=structured)


def organization_key(name):
    """Match spelling and typography only. Keep legal names, affiliates and roles distinct."""
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())


def sponsor_role(name, role, field, org_class=None):
    name = (name or '').strip()
    if not name or name.casefold() in {'n/a', 'unknown', 'not applicable'}:
        return []
    return [dict(name=name, key=organization_key(name), role=role, field=field, reported_class=org_class or None)]


UMIN_PROTOCOL = ("Public title", "Scientific Title", "Condition", "Narrative objectives1",
                 "Primary outcomes", "Basic design", "Control",
                 *(f"Interventions/Control_{i}" for i in range(1, 11)))
UMIN_RESULTS = ("Results", "Outcome measures", "Adverse events")
UMIN_STRUCTURED = ("Developmental phase", "Study type", "Randomization", "Blinding", "No. of arms",
                   "Target sample size", "Number of participants that the trial has enrolled",
                   "Date of disclosure of the study information", "Last modified on", "Results date posted",
                   "Date of the first journal publication of results", "Recruitment status", "Study ID_1", "Study ID_2")


def umin_samples(path, wanted, snapshot):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        groups = next(rows)
        header = next(rows)
        columns = defaultdict(list)
        org_cols = defaultdict(list)
        current_group = ''
        for index, heading in enumerate(header):
            columns[heading.partition("/")[2]].append(index)
            if index < len(groups) and groups[index]:
                current_group = groups[index].partition('/')[2]
            field = heading.partition('/')[2]
            if current_group == 'Sponsor' and field.startswith('Institute'):
                org_cols['lead'].append(index)
            if current_group == 'Funding Source' and field.startswith('Organization'):
                org_cols['funder'].append(index)
        id_index, = columns["Unique ID issued by UMIN"]
        for row in rows:
            if len(row) != len(header):
                raise ValueError('Incomplete UMIN row')
            study_id = row[id_index]
            if wanted is not None and study_id not in wanted:
                continue
            def select(names):
                values = {}
                for name in names:
                    # For the paired clinical fields the export order is Japanese, English.
                    for index in reversed(columns[name]):
                        if row[index].strip():
                            lang = ("[ja]" if index == columns[name][0] else "[en]") if len(columns[name]) == 2 else ""
                            values[name + lang] = row[index].strip()
                            break
                return values
            roles = []
            for role, indices in org_cols.items():
                # Last is the English name, followed in preference by free and selected Japanese names.
                idx = next((i for i in reversed(indices) if row[i].strip()), None)
                if idx is not None:
                    kinds = columns['Category of Funding Organization'] if role == 'funder' else []
                    kind = row[kinds[0]] if kinds else None
                    group = 'Sponsor' if role == 'lead' else 'Funding Source'
                    roles += sponsor_role(row[idx], role, f'{group}/{header[idx]}', kind)
            for field, name in select(['Co-sponsor']).items():
                roles += sponsor_role(name, 'collaborator', field)
            structured = select(UMIN_STRUCTURED)
            structured['sponsor_roles'] = roles
            yield card("umin", study_id, snapshot, select(UMIN_PROTOCOL), select(UMIN_RESULTS), structured)
            if wanted is None:
                continue
            wanted.remove(study_id)
            if not wanted:
                return


WHO_PROTOCOL = "Public_title Scientific_title Condition Intervention Study_design Primary_outcome"
WHO_RESULTS = "results_summary results_outcome_measures results_adverse_events"
WHO_STRUCTURED = ("Source_Register Date_registration Date_registration3 Last_Refreshed_on Export_date "
                  "Phase Study_type Target_size Countries Primary_sponsor Secondary_ID Recruitment_Status "
                  "results_yes_no results_date_posted results_date_first_publication")


def who_fields(trial, names):
    fields = {}
    for key in names.split():
        parts = ["".join(el.itertext()).strip() for el in trial.findall(key)]
        raw = "\n".join(part for part in parts if part)
        if raw:
            fields[key] = re.sub(r"<br\s*/?>", "\n", html.unescape(raw), flags=re.I).strip()
    return fields


def cde_samples(path, wanted, snapshot):
    detail = path.with_name('verified_registry_cards.json')
    applicants = {r['registry_id']: r['applicant_zh'] for r in json.loads(detail.read_bytes())['records']
                  if r['source'] == 'CDE' and r.get('applicant_zh')} if wanted is not None and detail.exists() else {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            study_id = row["登记号"]
            if wanted is None or study_id in wanted:
                text = {k: row[k].strip() for k in ("试验通俗题目", "适应症", "药物名称")
                        if row[k].strip() and row[k].strip().upper() != "N/A"}
                roles = sponsor_role(applicants.get(study_id), 'applicant', 'verified_registry_cards.applicant_zh')
                yield card("cde_index", study_id, snapshot, text, {}, {"试验状态": row["试验状态"], 'sponsor_roles': roles})

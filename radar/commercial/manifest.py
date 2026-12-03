"""Read the team's dated clinical-event shortlist, without replacing CatBoost."""
from pathlib import Path
import re

HEADER = re.compile(r"^# Рейтинг клинических событий · (\d{4}-\d{2}-\d{2}) — (\d{4}-\d{2}-\d{2})$", re.M)
RANKED = re.compile(r"^\|\s*(\d+)\s*\|\s*\*\*(.+?)\*\*\s*·\s*(.+?)\s*\|\s*(\d+)\s*\|.*?\|\s*\[(NCT\d{8})\]\(https://clinicaltrials\.gov/study/\5\)", re.M)


def from_shortlist(path, limit=10):
    if not 1 <= limit <= 10:
        raise ValueError("limit must be 1..10")
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    header = HEADER.search(text)
    if not header or "## Все клинические события" not in text:
        raise ValueError("Not a recognized dated clinical-event shortlist")
    section = text.split("## Все клинические события", 1)[1].split("\n## ", 1)[0]
    rows = []
    for match in RANKED.finditer(section):
        rank, label, indication, score, nct = match.groups()
        if int(rank) != len(rows) + 1:
            raise ValueError("Noncontiguous ranking; do not silently skip a program")
        rows.append({"id": f"clinical-event-{rank}-{nct}", "rank": int(rank),
                     "nct": nct, "label": label, "indication": indication,
                     "clinical_score": int(score), "demand_kind": None,
                     "comparators": [], "scenarios": {}, "commercial_evidence": {}})
        if len(rows) == limit:
            break
    if len(rows) != limit:
        raise ValueError(f"Expected {limit} ranked programs, found {len(rows)}")
    return {"ranking_source": str(path), "ranking_type": "clinical_events",
            "ranking_date": header[2], "period_start": header[1],
            "programs": rows,
            "warning": "Clinical-event score is not CatBoost or commercial score. Confirm the requested program list."}

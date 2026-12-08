"""Probe the curated Japanese CKD full-text endpoint without the therapy-map matrix."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from pharmaradar.network import Network
from pharmaradar.therapy import configure_therapy_literature_budget, fetch_curated_oa_full_text
from radar import jp_guideline_facts


class ProbeJob:
    def __init__(self):
        self.last_progress = None
        self.previews = {}

    def progress(self, stage):
        self.last_progress = stage

    def preview(self, title, value):
        self.previews[title] = value


def main():
    docs, rows = jp_guideline_facts.checked_facts({"code": "N18"})
    if len(docs) != 1 or len(rows) != 2:
        raise SystemExit("N18 curated fixture must contain one document and two CQ facts")
    doc = docs[0]
    before = [dict(row) for row in rows]
    pmid = str(doc.get("pmid") or "")
    pmcid = str(doc.get("pmcid") or "")
    url = "https://www.ebi.ac.uk/europepmc/webservices/rest/" + pmcid + "/fullTextXML"
    key = hashlib.sha256(url.encode()).hexdigest()

    with TemporaryDirectory(prefix="pharmaradar-n18-fulltext-") as profile:
        job = ProbeJob()
        net = Network(SimpleNamespace(home=Path(profile)), True, job)
        configure_therapy_literature_budget(net)
        fetch_curated_oa_full_text(doc, net)
        receipt = dict(net.log.get(key) or {})
        summary = {
            "scenario": "N18 curated full-text-only probe",
            "pmid": pmid,
            "pmcid": pmcid,
            "url": url,
            "last_progress": job.last_progress,
            "full_text_status": doc.get("full_text_status"),
            "full_text_source_outcome": doc.get("full_text_source_outcome"),
            "full_text_error": doc.get("full_text_error"),
            "full_text_sha256": doc.get("full_text_sha256"),
            "full_text_license": doc.get("full_text_license"),
            "literature_budget": net.literature_budget_report(),
            "source_receipt": receipt,
            "local_cq_rows": [
                {
                    "locator": row.get("locator"),
                    "review_status": row.get("review_status"),
                    "line_status": row.get("line_status"),
                }
                for row in rows
            ],
            "local_cq_preserved": rows == before and len(rows) == 2,
        }
        print(json.dumps(summary, ensure_ascii=False, sort_keys=True))

        full_text_budget = (summary["literature_budget"] or {}).get("full_text") or {}
        if (
            full_text_budget.get("budget_seconds") != 45
            or full_text_budget.get("per_attempt_timeout_seconds") != 12
        ):
            raise SystemExit("N18 probe does not use the production Europe PMC fullTextXML budget")
        if not summary["local_cq_preserved"]:
            raise SystemExit("N18 local CQ 4-5 / CQ 11-3 facts changed during full-text retrieval")
        if summary["full_text_status"] == "found":
            if summary["full_text_license"] != "https://creativecommons.org/licenses/by/4.0/":
                raise SystemExit("Full-text found without the expected article-level CC BY 4.0 licence")
            if not isinstance(summary["full_text_sha256"], str) or len(summary["full_text_sha256"]) != 64:
                raise SystemExit("Full-text found without a checked SHA-256")
        elif summary["full_text_status"] in {"source_unavailable", "needs_manual_review"}:
            if summary["full_text_sha256"] is not None:
                raise SystemExit("Unavailable/unverified full text must not carry a SHA-256")
        else:
            raise SystemExit("Unexpected full-text status: " + str(summary["full_text_status"]))


if __name__ == "__main__":
    main()

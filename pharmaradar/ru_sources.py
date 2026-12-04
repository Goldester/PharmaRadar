"""Read only the active workspace snapshots; never infer access or finance."""
from datetime import date, datetime, timezone
import re

GRLS = "https://grls.minzdrav.gov.ru/grls.aspx"
FUND = "https://xn--80abfdb8athfre5ah.xn--p1ai/biblioteka-znaniy/perechni/perechen-dlya-zakupok/"
REG_SCHEMA = "pharmaradar.ru_registration_evidence.v1"
ACCESS_SCHEMA = "pharmaradar.ru_access_evidence.v1"
BUNDLE_SCHEMA = "pharmaradar.ru_source_bundle.v1"


def now():
    return datetime.now(timezone.utc).isoformat()


def dated(value):
    return isinstance(value, str) and date.fromisoformat(value) <= datetime.now(timezone.utc).date()


def digest(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[a-f0-9]{64}", value))


def envelope(schema, inn, url, stamp):
    return dict(schema=schema, query=dict(inn=inn, aliases=[]), territory="RU",
                checked_at=stamp, coverage="none", records=[],
                source=dict(url=url, snapshot_date=None, observed_on=None))


REG_STATUSES = {
    "Действующий": "listed_active",
    "Действует на подтверждении государственной регистрации": "listed_pending_confirmation",
    "Действует в иностранных упаковках": "listed_foreign_packaging",
    "Выдано по правилам ЕАЭС": "listed_eaeu_rules",
}


def registration(inn, lookup, normalize, stamp):
    out = envelope(REG_SCHEMA, inn, GRLS, stamp)
    try:
        snap = lookup(inn)
        if snap.get("status") == "not_installed":
            return dict(out, status="source_unavailable", reason="workspace_grls_not_imported")
        coverage = snap.get("coverage", {})
        counts = coverage.get("status_counts", {"Действующий": coverage.get("rows_scanned")})
        rows = snap.get("status_products", snap.get("products"))
        scanned = coverage.get("status_rows_scanned", coverage.get("rows_scanned"))
        source = dict(url=GRLS, snapshot_date=snap.get("as_of"), observed_on=None,
                      sha256=snap.get("sha256"), receipt=snap.get("receipt"),
                      imported_at=snap.get("imported_at"), provenance=snap.get("origin"),
                      sheets=list(counts) if isinstance(counts, dict) else [],
                      legal_currentness_verified=False)
        if source["sheets"] == ["Действующий"]:
            source["sheet"] = "Действующий"
        out["source"] = source
        if (snap.get("status") != "snapshot_parsed" or not dated(source["snapshot_date"])
                or not digest(source["sha256"]) or not source["receipt"]
                or not isinstance(counts, dict) or not counts or set(counts) - set(REG_STATUSES)
                or any(type(n) is not int or n <= 0 for n in counts.values())
                or type(scanned) is not int or scanned != sum(counts.values())
                or not isinstance(rows, list) or len(rows) > scanned):
            raise ValueError("workspace snapshot metadata incomplete")
        records = []
        seen = set()
        by_certificate = {}
        for row in rows:
            label = row.get("status")
            state = REG_STATUSES.get(label)
            row_number = row.get("source_row")
            if (not normalize(row.get("inn") or "") or normalize(row["inn"]) != normalize(inn)
                    or row.get("receipt") != source["receipt"] or row.get("snapshot_date") != source["snapshot_date"]
                    or label not in counts or type(row_number) is not int or row_number < 1
                    or not row.get("registration") or not row.get("product") or (label,row_number) in seen):
                raise ValueError("workspace record identity or provenance mismatch")
            seen.add((label,row_number))
            member_hash = row.get("workbook_sha256")
            if "status_products" in snap and (len(counts) > 1 or row.get("archive_member")):
                if (not digest(member_hash) or not row.get("archive_member") or not row.get("workbook_tab")
                        or row.get("registration_status") != state):
                    raise ValueError("workbook provenance missing or inconsistent")
            locator = dict(sheet=label, row=row_number)
            if member_hash:
                locator.update(file=row["archive_member"], workbook_tab=row["workbook_tab"], workbook_sha256=member_hash)
            # Never turn a date field into a verified current legal status.
            conflict = bool(row.get("cancellation"))
            record = dict(source_record_id=f"GRLS:{source['sha256']}:{label}:{row_number}",
                          territory="RU", source_status=label, registration_status=state,
                          status_as_of=source["snapshot_date"], source_url=GRLS, locator=locator,
                          review_status="needs_manual_review" if conflict else "snapshot_listing_only",
                          match_basis="exact_inn", matched_inn=row["inn"], registration_number=row["registration"],
                          trade_name=row["product"], holder=row.get("holder"), holder_country=row.get("country"),
                          dates=dict(registration_date=row.get("registered"), expiry_date=row.get("stated_expiry"),
                                     cancellation_date=row.get("cancellation")),
                          forms_raw=row.get("forms"), actual_availability=None, original_product=None,
                          access_programs=None, freedom_to_operate=None, manufacturing_readiness=None)
            records.append(record)
            by_certificate.setdefault(normalize(row["registration"]), []).append(record)
        for group in by_certificate.values():
            if len({r["registration_status"] for r in group}) > 1:
                for record in group:
                    record["review_status"] = "needs_manual_review"
        return dict(out, status="found" if records else "not_found_in_checked_snapshot", coverage="partial",
                    records=records, rows_scanned=scanned, checked_status_counts=counts,
                    unchecked_statuses=sorted(set(REG_STATUSES) - set(counts)),
                    limits=["Only imported status categories; not a complete historical register.",
                            "Not current legal status, an indication check or proof of non-registration."])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return dict(out, status="source_unavailable" if isinstance(exc, OSError) else "needs_manual_review",
                    reason=type(exc).__name__)


def access(inn, lookup, normalize, stamp):
    out = dict(envelope(ACCESS_SCHEMA, inn, FUND, stamp), program="Круг добра",
               funded_patients=None, funded_share=None)
    if lookup is None:
        return dict(out, status="source_unavailable", reason="workspace_access_not_imported")
    try:
        result = lookup(inn)
        if not isinstance(result, dict) or result.get("schema") != ACCESS_SCHEMA:
            raise ValueError("invalid access schema")
        source = result.get("source") or {}
        if result.get("status") not in ("found", "not_found_in_checked_edition"):
            # Do not let an error carry stale positive rows or quantities.
            return dict(out, status="source_unavailable" if result.get("status") == "source_unavailable" else "needs_manual_review",
                        reason=result.get("reason") or "access_snapshot_unavailable_or_invalid")
        counts = source.get("counts")
        if (source.get("url") != FUND or not dated(source.get("observed_on")) or not digest(source.get("sha256"))
                or not source.get("library_receipt") or not isinstance(counts, dict) or set(counts) != {"1", "2"}
                or any(type(n) is not int or n <= 0 for n in counts.values())
                or not isinstance(result.get("records"), list)
                or (result["status"] == "found") != bool(result["records"])):
            raise ValueError("access snapshot metadata incomplete")
        # The raw-only workspace adapter cannot establish eligibility or commercial facts.
        records = []
        for row in result["records"]:
            loc = row.get("locator", {})
            group, number = loc.get("list"), loc.get("row")
            dates = row.get("board_meeting_dates")
            if (type(group) is not int or group not in (1, 2) or type(number) is not int
                    or not 1 <= number <= counts[str(group)] or not row.get("raw_name")
                    or normalize(row["raw_name"]) != normalize(inn) or row.get("source_url") != FUND
                    or row.get("status_as_of") != source["observed_on"]
                    or not isinstance(dates, list) or not dates
                    or any(not dated(d) or d > source["observed_on"] for d in dates)):
                raise ValueError("access record identity or provenance mismatch")
            records.append(dict(source_record_id=f"KRUG:{source['observed_on']}:{group}:{number}",
                                territory="RU", program="Круг добра", status="listed_in_checked_snapshot",
                                inn=row["raw_name"], raw_name=row["raw_name"], form=None, brand=None,
                                source_url=FUND, locator=dict(list=group, row=number),
                                board_meeting_dates=dates, status_as_of=source["observed_on"],
                                effective_from=None, effective_until=None, approval=None, eligibility=[],
                                eligibility_coverage="not_reviewed", funded_patients=None, funded_share=None,
                                individual_eligibility=None))
        return dict(out, status=result["status"], coverage="partial", records=records,
                    source=dict(url=FUND, observed_on=source["observed_on"], snapshot_date=None,
                                sha256=source["sha256"], raw_sha256=source.get("raw_sha256"), counts=counts,
                                library_receipt=source["library_receipt"], provenance="workspace_import_not_independently_verified",
                                legal_currentness_verified=False),
                    general_age_rule=None, limits=["Exact name in supplied lists 1 and 2 only; no complete national coverage.",
                                                  "Board dates are not effective dates or individual eligibility."] )
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return dict(out, status="source_unavailable" if isinstance(exc, OSError) else "needs_manual_review",
                    reason=type(exc).__name__)


def collect(inn, *, grls_lookup, access_lookup=None, normalize, identity_basis=None):
    stamp = now()
    reg = registration(inn, grls_lookup, normalize, stamp)
    acc = access(inn, access_lookup, normalize, stamp)
    return dict(schema=BUNDLE_SCHEMA, query=dict(inn=inn, aliases=[], identity_basis=identity_basis,
                                               molecule_link_verified=False), territory="RU", checked_at=stamp,
                registration=reg, access_programs=[acc], funded_patients=None, funded_share=None, finance_ready=False)

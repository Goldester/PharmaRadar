"""Dated, explicitly scoped Russian market evidence and partial calculations.

A curated index is a bounded source of hypotheses, not live procurement or
national registry coverage. No data here enters the approved financial engine.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from .market_reference import concept, key, rub

CHECKED = "2026-12-03"
AD_STUDY = {"doi": "10.37489/2588-0519-2023-2-70-84",
    "url": "https://sbl-group.ru/uploads/webinar/52d79ce368b0265b0b305cd2fdc7c721.pdf",
    "bibliographic_url": "https://repository.rudn.ru/en/records/article/record/105140/",
    "source_date": "2023-06-30", "pages": "75–79", "tables": [5,8,9],
    "retrieved_at": None, "index_checked_date": CHECKED,
    "method": "Published budget-impact model, 2021 population, foreign severity estimates, survey of about 50 specialists."}

# Facts manually checked against contract and matched notice; no claim of direct
# XML replay. Do not mix fixed quantities and ceiling-only framework contracts.
# Each source row has one product/line and explicit physical unit.
CONTRACTS = [
    {"inn":"Дупилумаб","contract_number":"2301506815926000425","region":"Astrakhan",
     "signed_date":"2026-10-27","quantity":"400","unit":"ml","strength":"150","strength_unit":"mg/ml",
     "unit_price_rub":"19413.68","line_sum_rub":"7765472.00","vat_percent":10,
     "execution":"paid_as_reported","accepted_date":"2026-10-28","paid_date":"2026-11-27",
     "url":"https://gosanalitika.ru/zakupki/kontrakt-lekarstvennogo-2301506815926000425/",
     "notice_url":"https://gosanalitika.ru/zakupki/postavki-lekarstvennogo-0825500000726002256/"},
    {"inn":"Дупилумаб","contract_number":"2502406865626003899","region":"Moscow region",
     "signed_date":"2026-10-23","quantity":"3000","unit":"ml","strength":"150","strength_unit":"mg/ml",
     "unit_price_rub":"19374.85","line_sum_rub":"58124550.00","vat_percent":10,
     "execution":"signed_not_confirmed_delivered","accepted_date":None,"paid_date":None,
     "url":"https://gosanalitika.ru/zakupki/kontrakt-lekarstvennogo-2502406865626003899/",
     "notice_url":"https://gosanalitika.ru/zakupki/postavki-lekarstvennogo-0348200081026006071/"},
    {"inn":"Дупилумаб","contract_number":"2150102392426000436","region":"North Ossetia-Alania",
     "signed_date":"2026-10-26","quantity":"16","unit":"ml","strength":"150","strength_unit":"mg/ml",
     "unit_price_rub":"19338.44","line_sum_rub":"309415.04","vat_percent":10,
     "execution":"accepted_as_reported","accepted_date":"2026-11-13","paid_date":None,
     "url":"https://gosanalitika.ru/zakupki/kontrakt-lekarstvennogo-2150102392426000436/",
     "notice_url":"https://gosanalitika.ru/zakupki/postavki-lekarstvennogo-0310200000326003453/"},
    {"inn":"Селексипаг","contract_number":"2391751525326000850","region":"Kaliningrad",
     "signed_date":"2026-10-12","quantity":"4140","unit":"tablet","strength":"0.8","strength_unit":"mg",
     "unit_price_rub":"2662.76","line_sum_rub":"11023809.84","vat_percent":10,
     "execution":"signed_not_confirmed_delivered","accepted_date":None,"paid_date":None,
     "url":"https://gosanalitika.ru/zakupki/kontrakt-lekarstvennyh-2391751525326000850/",
     "notice_url":None},
]

def dec(v):
    try:
        x=Decimal(str(v))
        return x if x.is_finite() and x > 0 else None
    except (InvalidOperation, ValueError):
        return None

def market_context(indication):
    c=concept(indication)
    if c=="pulmonary arterial hypertension":
        return [{"metric":"PAH_specific_therapy_fraction","value":0.699,"unit":"fraction",
            "denominator":470,"geography":"15 Russian expert centres","period":"2012–2017",
            "source":{"url":"https://pubmed.ncbi.nlm.nih.gov/31090367/","source_date":"2019",
                      "index_checked_date":CHECKED},"status":"observed_registry_sample",
            "method":"Published fraction among registry participants, not national access.",
            "limitations":"Historical sample, not ralinepag eligibility or current access. Do not combine with 740-person later cohort.",
            "usable_in_financial_model":False}]
    return []

def indexed_contracts(items):
    """Only names present in the dossier's scoped market queries.
    A sample without records means no observation, not zero purchases.
    """
    names={key(i["query"]):i["role"] for i in items}
    out=[]
    for row in CONTRACTS:
        role=names.get(key(row["inn"]))
        if role is None:
            continue
        q,price,total=map(dec,(row["quantity"],row["unit_price_rub"],row["line_sum_rub"]))
        if None in (q,price,total):
            continue
        # The public display rounds unit price to kopecks; contract line total
        # may use more precise unit prices. Reject discrepancies outside that bound.
        delta=abs(q*price-total)
        if delta>q*Decimal('0.005')+Decimal('0.005'):
            continue
        # Price and quantity are source-reported; VAT normalization assumes the
        # reported rate is included, shown as an explicit analytical conversion.
        out.append({**row,"role":role,"status":"observed_contract_mirror",
            "source":{"url":row["url"],"source_date":row["signed_date"],"notice_url":row["notice_url"],
                      "source_kind":"manual_index_public_EIS_mirror","index_checked_date":CHECKED,
                      "retrieved_at":None,"sha256":None},
            "price_ex_vat_rub_if_included":rub(price/(1+Decimal(row["vat_percent"])/100)),
            "line_total_reconciliation":{"status":"exact" if delta==0 else "within_display_rounding",
                                         "absolute_difference_rub":rub(delta),
                                         "implied_unit_price_rub":str(total/q)},
            "indication_confirmed":False,"manufacturer_net_price":None,
            "limitations":"Selected contract lines, not a market census. Indication not confirmed. Buyer price, not manufacturer net. VAT conversion conditional.",
            "usable_in_financial_model":False})
    return out

def archived_contracts(items):
    """Expose existing parsed local EIS observations without inferring units or patients."""
    rows=[]
    for item in items:
        for o in (item.get("result") or {}).get("procurement_observations",[]):
            if not isinstance(o,dict):
                continue
            if key(o.get("inn"))!=key(item["query"]):
                continue
            rows.append({"role":item["role"],"status":"archived_contract_context",
                         "observation":o,"manufacturer_net_price":None,
                         "indication_confirmed":False,"usable_in_financial_model":False})
    return rows

def ad_payer_price_ranges(contracts):
    """Exact 150mg/ml, ml-priced, confirmed adult reference exposure.
    Separate accepted/paid observations from signed commitments.
    """
    valid=[]
    for x in contracts:
        if (key(x.get("inn"))!="дупилумаб" or x.get("role")!="target"
                or x.get("unit")!="ml" or x.get("strength_unit")!="mg/ml"
                or dec(x.get("strength"))!=Decimal(150)):
            continue
        price=dec(x.get("unit_price_rub"))
        if price is None:
            continue
        valid.append({"contract_number":x["contract_number"],"execution":x["execution"],
                      "price_rub_per_ml":str(price),"reference_ml_52_weeks":52,
                      "payer_rub_52_weeks_as_reported":rub(price*52),
                      "source":x["source"],"vat_percent":x["vat_percent"]})
    out=[]
    for scope,rows in (("signed_or_later",valid),
            ("accepted_or_paid",[x for x in valid if x["execution"] in {"accepted_as_reported","paid_as_reported"}])):
        if not rows:
            continue
        rows=sorted(rows,key=lambda x:Decimal(x["payer_rub_52_weeks_as_reported"]))
        out.append({"scope":scope,"status":"reference_payer_cost_range",
                    "low_rub":rows[0]["payer_rub_52_weeks_as_reported"],
                    "high_rub":rows[-1]["payer_rub_52_weeks_as_reported"],
                    "low_contract":rows[0]["contract_number"],"high_contract":rows[-1]["contract_number"],
                    "observations":rows,"method":"26 administrations x 300 mg / 150 mg/ml = 52 ml; multiply contract RUB/ml. No loading, interruptions or VAT removal.",
                    "limitations":"Selected buyer contract prices with unknown indication mix. Not actual annual expenditure or manufacturer net."})
    return out

def _fact(value,unit,status,method,source=AD_STUDY):
    return {"value":value,"unit":unit,"status":status,"method":method,
            "source":source,"source_date":source["source_date"],"usable_in_financial_model":False}

def published_ad_scenarios(row,items,contracts,ranges):
    """Reprice a coherent *historical published scenario*, not a 2026 forecast.
    Do not apply adult dose to pediatric patients or attach the cohort to NCT.
    """
    if concept(row["indication"])!="atopic dermatitis" or not any(
            i["role"]=="target" and key(i["query"])=="дупилумаб" for i in items):
        return []
    out=[]
    for label,count in (("published_alternative_mix",393),("published_baseline_mix",1235)):
        share=Decimal(count)/1928
        case={"status":"published_model_scenario_repriced","scenario_id":label,
              "scope":{"indication":"atopic dermatitis","geography":"RU",
                       "population":"Adults >60 kg, moderate/severe AD, published systemic-therapy model",
                       "anchor_nct":None,"related_dossier_anchor_nct":row["anchor_nct"]},
              "population_period":"2021 population basis; publication 2023",
              "inputs":{
                "potential_eligible_patients":_fact(None,"patients","unknown","Published maximum adult count not recovered independently; do not reverse rounded estimate."),
                "systemic_therapy_fraction":_fact("0.03","fraction","published_expert_assumption_upper","Expert model assumes at most 3% of potential moderate/severe population receive systemic therapy; not reimbursement/access measurement."),
                "modeled_systemic_therapy_patients":_fact(1928,"patients","published_model_estimate","Table 5, adults >60 kg; already after assumed systemic treatment fraction."),
                "modeled_target_share":_fact(str(share.quantize(Decimal("0.000001"))),"fraction","published_model_assumption","Adult assigned count / 1928, Table 9; not observed market share."),
                "modeled_target_patients":_fact(count,"patients","published_model_estimate","Table 9 adult row."),
                "reference_maintenance_packs":_fact(13,"packs/patient_52_weeks","reference_regimen","26 x 300mg administrations, two syringes per 600mg pack.",
                    {"url":"https://base.garant.ru/410443713/","source_date":"2024-06-27","index_checked_date":CHECKED})},
              "calculation":{"reference_patient_years":count,"pack_equivalents":count*13,
                             "reference_volume_ml":count*52,"manufacturer_revenue_rub":None},
              "payer_cost_scenarios":[],"manufacturer_net_rub_per_pack":None,
              "limitations":["Published modeled counts, not observed 2026 patients or target NCT eligibility.",
                             "Assumes full 52-week maintenance for each modeled adult; excludes loading and attrition.",
                             "Historic cohort repriced with later price observations, not an actual historical or current market total."],
              "usable_in_financial_model":False}
        for pr in ranges:
            if pr["scope"]!="accepted_or_paid":
                continue
            case["payer_cost_scenarios"].append({"kind":"contract_based_reference_expenditure",
                "status":"scenario_only","low_rub":rub(Decimal(pr["low_rub"])*count),
                "high_rub":rub(Decimal(pr["high_rub"])*count),
                "price_reference":pr,"method":"Published assigned adult patient count x observed accepted/paid buyer price x 52 ml."})
        for pr in contracts:
            if (pr.get("role")=="target" and key(pr.get("inn"))=="дупилумаб"
                and pr.get("regimen_id")=="adult_300mg_every_2_weeks"):
                # Legacy target ceiling ranges are separate, VAT excluded.
                case["payer_cost_scenarios"].append({"kind":"ceiling_reference_expenditure_ex_vat",
                    "status":"scenario_only","low_rub":rub(Decimal(pr["low_rub"])*count),
                    "high_rub":rub(Decimal(pr["high_rub"])*count),"price_reference":pr,
                    "method":"Published assigned adult count x target registered ceiling 52-week reference cost."})
        out.append(case)
    return out

def build_market_evidence(row,items,reference_ranges):
    contracts=indexed_contracts(items)
    prices=ad_payer_price_ranges(contracts) if concept(row["indication"])=="atopic dermatitis" else []
    scenarios=published_ad_scenarios(row,items,reference_ranges,prices)
    context=market_context(row["indication"])
    archived=archived_contracts(items)
    generic=generic_procurement_references(items)
    return {"schema":"pharmaradar.commercial.source_market_evidence.v1",
            "status":"partial" if contracts or scenarios or context or archived else "not_covered",
            "scope":{"indication":row["indication"],"anchor_nct":row["anchor_nct"]},
            "procurement_observations":contracts,"archived_procurement":archived,
            "procurement_price_ranges":prices,"published_scenarios":scenarios,"access_context":context,
            "generic_procurement_references":generic,
            "actual_eligible_patients":None,"actual_access_fraction":None,
            "actual_prescribing_share":None,"manufacturer_net_price":None,
            "manufacturer_revenue_rub":None,"usable_in_financial_model":False,
            "limitations":["Manual index, not automated national procurement search; contract pages are mirror observations, not archived primary XML.",
                           "No pooling of indications, no assumption that purchased units equal treated patients.",
                           "Net price requires manufacturer invoices, channel discounts, rebates and rights."]}


def generic_procurement_references(items):
    """Exact-INN archived buyer prices; never pack equivalence or net revenue."""
    from datetime import date
    from hashlib import sha256
    import json
    import re
    accepted, audit, seen = [], [], set()
    for item in items:
        for raw in (item.get("result") or {}).get("procurement_observations", []):
            if not isinstance(raw, dict) or key(raw.get("inn")) != key(item.get("query")):
                continue
            reason = None
            q, p, total = (dec(raw.get(k)) for k in (
                "line_quantity", "unit_price_rub_as_reported", "line_sum_rub_as_reported"))
            signed = str(raw.get("signed_date") or "")[:10]
            try:
                date_ok = date.fromisoformat(signed) <= date.today()
            except ValueError:
                date_ok = False
            if raw.get("allocation_status") != "single_trade_presentation":
                reason = "Shared line cannot be allocated to one presentation"
            elif raw.get("match_basis") != "exact_registration_number" or not raw.get("registration"):
                reason = "Exact GRLS registration required"
            elif not all(isinstance(raw.get(k), str) and raw[k].strip() for k in (
                    "contract_number", "line_unit_code", "line_unit_name", "dosage_form",
                    "strength", "source_url", "download_date_utc")) or not date_ok:
                reason = "Missing explicit contract, date, unit, form or source"
            elif not raw["source_url"].startswith("https://") or not all(
                    re.fullmatch(r"[0-9a-f]{64}", str(raw.get(k) or ""))
                    for k in ("upstream_response_sha256", "local_file_sha256")):
                reason = "Missing source receipts"
            elif None in (q, p, total) or abs(q*p-total) > q*Decimal("0.005")+Decimal("0.005"):
                reason = "Reported quantity times price does not reconcile to line amount"
            if reason:
                audit.append(dict(contract_number=raw.get("contract_number"), decision="rejected", reason=reason))
                continue
            signature = [raw.get(k) for k in ("contract_number", "signed_date", "inn", "registration",
                "trade_name", "dosage_form", "strength", "line_unit_code", "line_unit_name",
                "line_quantity", "unit_price_rub_as_reported", "line_sum_rub_as_reported",
                "upstream_response_sha256")]
            ident = sha256(json.dumps(signature, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if ident in seen:
                continue
            seen.add(ident)
            accepted.append(dict(id=ident, inn=raw["inn"], role=item["role"],
                contract_number=raw["contract_number"], registration=raw["registration"],
                source_date=signed, status="observed_contract_reference",
                source=dict(url=raw["source_url"], retrieved_at=raw["download_date_utc"],
                    sha256=raw["upstream_response_sha256"], local_file_sha256=raw["local_file_sha256"]),
                presentation=dict(form=raw["dosage_form"], strength=raw["strength"],
                    strength_unit=raw.get("strength_unit"), primary_packaging=raw.get("primary_packaging"),
                    pack_quantity_raw=raw.get("pack_quantity_raw"), trade_name=raw.get("trade_name")),
                price=dict(value=str(p), unit="RUB_per_reported_contract_unit",
                    contract_unit_code=raw["line_unit_code"], contract_unit_name=raw["line_unit_name"],
                    status="buyer_price_as_reported", vat=raw.get("vat_name")),
                quantity=dict(value=str(q), unit=raw["line_unit_name"], status="contract_quantity_as_reported"),
                line_total=dict(value=str(total), unit="RUB", status="contract_amount_as_reported"),
                line_reconciliation=dict(absolute_difference_rub=str(abs(q*p-total)),
                    status="exact" if q*p==total else "within_display_rounding"),
                execution_status="not_established", indication_confirmed=False,
                pack_equivalence_verified=False, manufacturer_net_price=None,
                treated_patients=None, usable_in_financial_model=False))
    return dict(status="reference_only" if accepted else "no_compatible_archived_contract",
                observations=accepted, audit=audit, usable_in_financial_model=False,
                limitation="Local archive only. No live EIS coverage, actual supply, consumption, national market size or manufacturer net established.")

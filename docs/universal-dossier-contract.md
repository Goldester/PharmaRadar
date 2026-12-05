# Universal dossier contract (backend handoff)

Schema: \`pharmaradar.commercial.universal_dossier_contract.v1\`

This contract is additive to the existing indication dossier and funnel. It is not a second funnel engine and is not an approval input. The calculation agent should consume \`revenue_contract.actual_estimate\` for source-backed facts and \`revenue_contract.revenue_scenarios\` only for sensitivity analysis.

## Required fields

Every material value is an object with:

- \`value\`: numeric/string value, or JSON \`null\` when unknown
- \`unit\`: explicit unit
- \`status\`: exactly \`verified\`, \`benchmark\`, \`estimate\`, \`scenario\`, or \`missing\`
- \`country\`: ISO country code (RU for the Russian market) or null
- \`date\`: source/observation date or period; preserve year-only precision
- \`date_precision\`: \`day\`, \`month\`, \`year\`, \`multiple\`, or null
- \`source\`: URL plus locator/receipt, or a list of source steps; null for missing
- \`method\`: reproducible extraction or arithmetic; null for missing
- \`assumption\`: explicit scenario assumption, otherwise null
- \`reason\`: explanation for missing/blocked values, otherwise null

A missing value must be \`value: null\`; never replace it with zero, a generic 1,000-patient default, trial enrollment, or a neighbouring molecule's result.

## Contract shape

- \`scope\`: exact indication, NCT anchor, RU territory, observation period and source-defined population ID
- \`actual_estimate\`: eligible patients, access fraction, prescribing share, pack coefficient, manufacturer net price and actual annual-equivalent revenue
- \`benchmarks\`: registered ceiling price and other non-net reference values
- \`scenario_assumptions\`: separate sensitivity assumptions
- \`revenue_scenarios\`: pessimistic/base/optimistic, each with its own inputs, assumptions, result and blocked stages
- \`first_missing_link\`: first actual-revenue dependency that lacks admissible evidence, with required evidence and next action
- \`usable_in_financial_model\`: false until the calculation agent explicitly accepts the contract

Only \`verified\` and \`estimate\` values can enter the actual arithmetic. \`benchmark\` values are reference-only. \`scenario\` values are never facts. A registered ceiling or procurement buyer price is not manufacturer net.

## Example A — indirect RU cohort estimate

The following values are deliberately synthetic and show the shape of an accepted denominator chain, not a real estimate:

\`\`\`json
{
  "scope": {
    "indication": "example inflammatory disease",
    "anchor_nct": "NCT00000000",
    "territory": "RU",
    "period": "2026",
    "population_id": "eligible_adults"
  },
  "actual_estimate": {
    "eligible_patients": {
      "value": 800,
      "unit": "patients_RU",
      "status": "estimate",
      "country": "RU",
      "date": "2026",
      "date_precision": "year",
      "source": [
        {"url": "https://example.invalid/population", "locator": "Synthetic denominator", "source_date": "2026-01-01"},
        {"url": "https://example.invalid/criteria", "locator": "Synthetic age/severity filters", "source_date": "2026-01-01"}
      ],
      "method": "10,000 × 0.8 × 0.4 × 0.25",
      "assumption": null,
      "reason": null
    },
    "access_fraction": {
      "value": null,
      "unit": "fraction_of_eligible",
      "status": "missing",
      "country": "RU",
      "date": "2026",
      "date_precision": "year",
      "source": null,
      "method": null,
      "assumption": null,
      "reason": "No measured eligible-to-accessible transition."
    },
    "annual_manufacturer_revenue": {
      "value": null,
      "unit": "RUB_per_52_week_equivalent_year",
      "status": "missing",
      "country": "RU",
      "date": "2026",
      "date_precision": "year",
      "source": null,
      "method": null,
      "assumption": null,
      "reason": "Actual revenue remains null until every required RU cohort and manufacturer-net input is source-backed."
    }
  },
  "first_missing_link": {
    "field": "access_fraction",
    "stage": "access",
    "required_evidence": "A measured eligible-to-accessible transition for the same RU population.",
    "next_action": "Add a dated access observation with explicit denominator and numerator population IDs."
  }
}
\`\`\`

The indirect estimate is allowed only when each denominator/filter has its own RU territory, period, source receipt, method and population transition. Conflicting estimates are not averaged. The number enrolled in the clinical trial is never the Russian denominator.

## Example B — no admissible population count

\`\`\`json
{
  "eligible_patients": {
    "value": null,
    "unit": "patients_RU",
    "status": "missing",
    "country": "RU",
    "date": "2026",
    "date_precision": "year",
    "source": null,
    "method": null,
    "assumption": null,
    "reason": "No source-defined current Russian eligible cohort or compatible denominator chain."
  },
  "first_missing_link": {
    "field": "eligible_patients",
    "stage": "eligible_population",
    "required_evidence": "A current, dated RU drug-specific eligible cohort count or a compatible denominator chain.",
    "next_action": "Supply a national denominator and sequential source-backed clinical filters; do not use trial enrollment."
  }
}
\`\`\`

## Scenario arithmetic

Scenario values are generated only when a source-defined eligible cohort (point estimate or explicit bounds), a cohort-applicable pack coefficient and an exact price basis are available. When manufacturer net is absent, a registered ceiling can be used only as a labelled scenario proxy (e.g. 50%/70%/90% of ceiling ex VAT), never as observed net. If the population is a range, the base case stays null rather than inventing a midpoint.

The current backend output is a full 52-week-equivalent sensitivity, not a staggered launch-year forecast, and remains \`usable_in_financial_model: false\`.

## Calculation-agent handoff

Consume the following paths without flattening provenance:

- \`indication_dossiers[*].preliminary_potential.revenue_contract.scope\`
- \`...revenue_contract.actual_estimate\`
- \`...revenue_contract.benchmarks\`
- \`...revenue_contract.scenario_assumptions\`
- \`...revenue_contract.revenue_scenarios[*]\`
- \`...revenue_contract.first_missing_link\`

Keep each NCT/indication row separate. Do not aggregate across indications or molecules before explicit deduplication of the underlying patient population.


## Isolated synthetic demo profile

The distributed demo fixture contains synthetic aggregate-only values and uses \`example.invalid\` receipts. It is not epidemiology, a price observation or a commercial forecast. Import it only into a new separate home:

\`\`\`bash
python tools/import_demo_evidence.py --home ./.pharmaradar-demo
PHARMARADAR_HOME=./.pharmaradar-demo python -m pharmaradar
\`\`\`

The importer refuses an existing/nonempty home and refuses the configured live \`PHARMARADAR_HOME\`. The loader filters \`synthetic_demo\` / \`test_fixture\` rows unless the profile marker \`.pharmaradar-demo-profile\` is present. Never copy the demo cache into a production profile.

## Trial-criteria applicability gate

A trial's age, condition/subtype, severity, treatment-line and exclusion criteria are compared with the source-defined target cohort before an RU eligible-patient count is promoted.

- Exact structured protocol criteria are preferred.
- If only registry age/conditions/free-text eligibility are available, the deterministic matcher records which criteria were matched and which remain partial.
- A source-backed cohort count that passes its own denominator-chain checks but lacks a verified protocol match is retained as \`protocol_unverified_candidate\` with status \`benchmark\`; it is not used as \`eligible_patients\`.
- In that case the first missing link is \`protocol_applicability\`, with the criteria gaps and the action needed to close them. Actual revenue and all revenue scenarios remain null.
- Trial enrollment is never used as a Russian patient denominator. Trial criteria filter the applicable group; independent Russian epidemiology supplies the count.

## Criterion applicability for different diseases

A source-defined target definition may mark each criterion as \`required\`, \`not_applicable\`, or \`unknown\` in \`criteria_applicability\`.

- Legacy definitions with a populated value for each of the five criteria are treated as \`required\`.
- Only an explicit source-backed \`not_applicable\` state skips a criterion. Missing or unknown values remain blockers.
- The disease/subtype criterion must remain required; age, severity, treatment line and contraindications can be explicitly non-applicable when the source supports that scope.
- Direct cohort counts and every denominator-chain final filter must match both the criterion text and its applicability map.
- A narrower trial age band is not treated as equivalent to a broader market target age band. The disease name supplied by the user is not evidence that the protocol studied that disease.

## Trial-discovery counts

\`indication_inventory.trial_count_evidence\` describes only the bounded ClinicalTrials.gov result set:

- \`value\`: distinct NCT count
- \`status\`: \`benchmark\`
- \`unit\`: \`studies\`
- \`country\`: \`global\`
- \`date\` / \`date_precision\`: latest available registry update or source receipt date
- \`source\`: the distinct NCT source receipts
- \`method\`: bounded-result count, explicitly not a total-trial-universe count or a patient/population denominator

Finance must never use this count as Russian patients, eligible population, demand or treatment volume.

The edition-date evidence also carries \`edition_status\`: \`verified\` when the edition value has a source URL, \`benchmark\` when a value exists without a source locator, and \`missing\` when no edition value is available. The edition's year/month precision does not populate the first-inclusion date.

A valued RU eligible-cohort candidate tied to a selected study must include a protocol applicability assessment. If the assessment is absent, the finance contract synthesizes a \`missing\` applicability fact, retains the candidate only as \`benchmark\`, and blocks actual eligibility/revenue promotion. If no valued cohort candidate exists, the first missing link remains the earlier missing cohort/denominator stage rather than being incorrectly reported as protocol applicability.

When protocol applicability blocks a candidate, \`first_missing_link\` includes both \`missing_criteria\` and exact \`mismatches\` (target value versus protocol value). Its \`required_evidence\` lists the missing criteria or conflicting fields, and \`next_action\` describes how to resolve them.

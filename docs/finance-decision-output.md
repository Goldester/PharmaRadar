# Commercial route decision output

This page documents the decision fields returned by `pharmaradar.commercial.route_comparison.v1`.

## Study priority is not an investment decision

`decision.first_route_to_study` is the highest-ranked route in the base case among routes with reviewed-positive feasibility and a complete Izvarino cash-flow perspective. The ranking uses Izvarino NPV only; the manufacturing partner remains a separate perspective and its NPV is never added to Izvarino's.

Localization is not eligible to lead the study priority unless its manufacturing-partner cash-flow perspective is complete. A route may still show its available company-side calculation while its blockers remain visible in `decision.route_blockers`. When an explicitly confirmed no-project baseline is present and no route has positive incremental NPV over it, `decision.first_route_to_study` is `no_project`.

`decision.scenario_priority` gives the first-ranked route separately for pessimistic, base and optimistic cases. `decision.sensitivity_drivers` lists the reviewed inputs and cash-flow assumptions that actually vary across those cases. A scenario envelope is not a probability distribution and its cases are not weighted.

## Break-even price and cohort

The price and cohort thresholds are calculated only when the Izvarino sales cash flows are linked to the reviewed patient forecast, company sales are the only company inflows, and no unscaled volume- or revenue-sensitive company cost flow is present.

For the supported linear case:

- `price_break_even = current_net_price × PV(company_outflows) / PV(patient_forecast_sales)`
- `cohort_scale_factor = PV(company_outflows) / PV(patient_forecast_sales)`

The cohort factor is applied separately to every population input named by the patient-forecast contract, preserving stock versus annual-flow units. The resulting price and cohort values are thresholds for NPV = 0 in the recorded company ledger.

An explicitly supplied zero net price is retained as zero and blocks threshold calculation as a zero sales baseline; it is not treated as a missing value. If variable manufacturing cost, royalties or fixed operating costs are missing or supplied but not posted to the owner ledger, the result is marked `lower_bound`. If COGS, royalty, manufacturing-service, commercialization, working-capital or tax cash flows exist without a scaling relationship, no price/cohort threshold is invented. Per-SKU price bases also remain blocked until the per-presentation allocation can be linked to route-level cash flows.

The `blockers` and `next_action` fields identify what an analyst must supply before a full commercial margin can be accepted.

## NPV and probability

`expected_npv` is probability-weighted only when every event that conditions a cash flow has an explicit conditional probability. In the absence of a relevant event probability model, the engine reports deterministic NPV and leaves P(NPV > 0), NPV quantiles and P90 funding null.

The engine never infers probabilities from the three commercial scenarios. Scenario revenue, discounted NPV and each owner's cash-flow schedule remain separate outputs.

## Expert approvals

The two existing approval gates are retained:

1. identity/evidence approval, with its approved-evidence SHA-256;
2. candidate/input approval, with its approved-input SHA-256.

Changing reviewed source evidence or financial inputs invalidates the corresponding digest and requires renewed approval. Synthetic test approvals are confined to automated test fixtures and the isolated demo profile; they are not valid for a working molecule.

The interface exposes the study order, scenario winners, price/cohort thresholds and route blockers; the workbook repeats the same decision fields on the `Приоритет и пороги` sheet.

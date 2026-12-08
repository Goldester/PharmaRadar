# Monte Carlo prototype — conditional on explicit assumptions

## Scope

This is a research prototype layered on the existing finance pipeline. It calls:

1. \`patient_forecast.calculate_forecast\` for each sampled patient/cohort input set;
2. \`patient_cashflow_adapter.attach_patient_forecast_sales\` to post launch-conditioned sales to the owner ledger;
3. \`cashflow_engine.calculate\` for the NPV of each sampled path.

It does not replace \`dossier.build_dossier\` or \`dossier.build_route_comparison\`, change expert-review digests, approve route feasibility, or produce an automatic investment decision. The caller must pass the current \`can_calculate_npv\`, identity approval, commercial approval and input-digest gates. All sampled evidence is marked \`scenario\` and \`usable_in_financial_model=true\`; the prototype blocks if any required forecast input, event probability, discount rate or cash-flow amount is missing or unusable.

## Input contract

\`radar.commercial.monte_carlo.run_monte_carlo(model)\` accepts \`pharmaradar.commercial.monte_carlo.v1\`:

- \`seed\`, \`simulations\`, \`model_label\`, \`data_classification\`;
- \`gate\`: all four booleans must be true: \`can_calculate_npv\`, \`identity_approved\`, \`commercial_approved\`, \`input_digest_valid\`;
- \`routes\`: one or more route packets with \`forecast_kind\`, fully evidenced \`forecast_inputs\`, \`integration\` and \`cashflow_model\`;
- \`variables\`: one record per uncertain input;
- \`event_sampling\`: explicit independence rationale for event uniforms.

A variable declares:

- \`distribution\`: \`constant\`, \`uniform\`, \`triangular\` or \`discrete\`;
- exact \`parameters\`, an explicit \`[minimum, maximum]\` \`bounds\` pair and \`unit\`;
- \`target\`: one forecast input, owner discount rate, cash-flow amount or event conditional probability;
- \`routes\`: \`*\` applies the same draw to every route; a route list scopes a route-specific assumption;
- \`source\` and/or analytical \`assumption\`;
- \`dependence\`: either \`shared_uniform\` with a group and rationale, or \`independent\` with an \`independent_of\` list and rationale.

A \`shared_uniform\` group uses the same percentile in every member distribution. This is perfect rank dependence, not an estimated correlation coefficient. Variables without a shared group get separate seeded streams. The dependence declaration is a modelling choice and must be justified; it is not inferred from three commercial scenarios.

## Event treatment and common random numbers

For each event ID and iteration, one seeded uniform draw is reused across routes. The event's conditional probability is applied once to determine success/failure. The Monte Carlo layer then sends the sampled outcome to the existing cash-flow engine as a deterministic probability of 1 or 0. This preserves the engine's parent/child event logic and avoids multiplying the same probability a second time. Child events are attempted only after parent success.

Variables scoped to \`*\` receive exactly the same sampled value in every route on the same iteration. Route-specific cost variables use separate streams. Pairwise route differences are computed from paired iterations, not from independently sampled route summaries.

## Output

For each modelled owner perspective and route, the result reports:

- arithmetic mean \`expected_npv\`;
- empirical \`probability_positive_npv\`;
- nearest-rank \`npv_p10\`, \`npv_p50\`, \`npv_p90\`;
- \`successful_simulations\`;
- event attempt/success counts.

The result also includes paired route differences, variable distribution metadata and sampled min/mean/max, \`seed\`, and \`runtime_seconds\`. All outputs are conditional on the specified distribution family, parameters, bounds, dependence structure, event model, currency and valuation basis. \`analyst_assumptions\` and \`mixed\` classifications are explicitly marked \`conditional_on_analyst_model=true\`. Synthetic fixtures are marked \`qa_only=true\`.

## Synthetic fixture

Run from the repository root:

\`\`\`bash
python examples/monte_carlo_synthetic.py
\`\`\`

The example is explicitly synthetic / QA ONLY and uses a fixed seed. It compares development, licensing, localization and rights acquisition. It varies the eligible cohort, access, annual incident cohort, prescribing share, net price, launch probability, discount rate and route-specific upfront costs. It also shifts the complete net-price distribution upward by 20% and reports the resulting NPV deltas.

The example dependence model is deliberately explicit:

- opening eligible cohort and access share the \`demand_penetration\` latent percentile (positive rank dependence);
- net price and commercialization spend share \`commercial_scale\` (positive rank dependence);
- annual new eligible patients and prescribing share are independent of the named cohort/access inputs, as separate synthetic quantities;
- discount rate and launch probability are independent of the market inputs;
- route-specific upfront cost draws are independent of launch probability and price;
- root event uniforms are independent of market factors. Child events, if later added, remain conditionally dependent on parent success.

These are fixture assumptions, not empirically estimated correlations. A different disease, market or deal may require a different dependence structure.

## Regression coverage

\`workspace_tests/test_monte_carlo.py\` covers:

1. fixed-seed reproducibility;
2. equality with the ordinary deterministic engine when all inputs are constant and launch is certain;
3. Bernoulli event handling: simulated positive-NPV probability follows the event probability, rather than treating the event-weighted expected NPV as every path;
4. common random numbers: shared market/event draws cancel in a paired route difference when routes differ only by a fixed ledger amount;
5. a one-variable net-price sensitivity;
6. hard blocking for a missing mandatory cohort input or \`can_calculate_npv=false\`;
7. mandatory dependence declarations.

## Integration boundary for B2

After review, B2 can call this module only after the current ordinary dossier gate has passed. The adapter should supply the approved forecast inputs, route cash-flow models and integration metadata; preserve the real evidence/source records; map current identity/commercial approvals and digest validity into \`gate\`; and choose whether each uncertain input is shared across routes or route-specific. Monte Carlo results should be a separate conditional analysis layer, never overwrite the deterministic three-scenario dossier, source evidence, route-feasibility status, approval state or XLSX source ledger.

Before UI/XLSX integration, agree the display contract for: distribution assumptions, dependence rationale, seed, run size/runtime, per-route owner perspective, empirical quantiles, positive-NPV probability, event frequencies and the explicit conditional-model disclaimer.

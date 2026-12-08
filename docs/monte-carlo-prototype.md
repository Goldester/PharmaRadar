# Conditional Monte Carlo prototype

**Status:** prototype for review; no UI/XLSX integration.  
**Base:** financial engine SHA \`5564506111b2ac162a5aca711cb183c186fb0605\`.  
**Data:** synthetic QA-only fixture; not clinical, epidemiological, price, cost, legal-rights or market evidence.

## Run

From the repository root:

\`\`\`bash
python examples/monte_carlo_synthetic.py
\`\`\`

The command prints a JSON result for four synthetic routes and a second result after increasing the full net-price distribution by 20%. It uses \`seed=20261208\` and 2,500 simulations. The JSON contains expected NPV, P(NPV > 0), empirical P10/P50/P90, successful simulation count, event attempt/success rates, paired route differences and runtime.

## Engine reuse

Each draw goes through the existing \`patient_forecast.calculate_forecast\`, \`patient_cashflow_adapter.attach_patient_forecast_sales\` and \`cashflow_engine.calculate\`. No second forecast or cash-flow formula is introduced. The route comparison uses the same sampled common market factors and event uniforms for each route (common random numbers). The patient-sales adapter transfers conditional-on-launch sales revenue only; it does not transfer forecast-side product COGS, royalties or fixed operating costs. Accordingly, the synthetic fixture sets `variable_cost_per_unit`, `royalty_fraction` and `fixed_annual_cost` to zero. Any non-zero costs in a real dossier must be represented as explicit cash-flow ledger rows with the correct economic owner before NPV is interpreted.

A cash-flow event is sampled once per simulation and route. Its conditional probability is replaced with the sampled Bernoulli outcome (0 or 1) before calling the existing cash-flow engine. Thus all flows conditioned on the same event share one outcome and the engine cannot probability-weight that event a second time. Parent events gate child-event attempts; sibling event uniforms are independent.

## Synthetic inputs and dependence

All numeric fixture values are fabricated for software QA. Every variable includes a distribution, parameters, unit, hard bounds, a synthetic source label, an explicit assumption and a dependence declaration.

| Variable | Distribution | Parameters | Unit | Dependence |
|---|---|---|---|---|
| Opening eligible cohort | Triangular | 800 / 1,000 / 1,200 | patients | Shared percentile with access |
| Access fraction | Triangular | 0.30 / 0.45 / 0.60 | fraction | Shared percentile with opening cohort |
| Annual new eligible cohort | Triangular | 60 / 100 / 140 | patients/year | Independent of opening cohort and access |
| Prescribing share | Triangular | 0.10 / 0.20 / 0.30 | fraction | Independent of eligible pool and access |
| Net price | Triangular | 8,000 / 10,000 / 12,000 | RUB/course | Shared percentile with commercialization cost |
| Commercialization cost | Triangular | 3 / 4 / 5 million | RUB | Shared percentile with net price |
| Nominal discount rate | Triangular | 12% / 15% / 18% | fraction | Independent of market and event draws |
| Commercial launch probability | Triangular | 50% / 65% / 80% | fraction | Independent of market and discount-rate draws |
| Development cost | Triangular | 80 / 100 / 120 million | RUB | Route-specific; independent of price and launch |
| Licensing upfront | Triangular | 35 / 45 / 55 million | RUB | Route-specific; independent of price and launch |
| Partner capex | Triangular | 40 / 55 / 70 million | RUB | Route-specific; independent of price and launch |
| Rights acquisition | Triangular | 90 / 120 / 150 million | RUB | Route-specific; independent of price and launch |

Triangular parameter order is minimum / mode / maximum. Shared-percentile dependence means perfect positive rank dependence (same latent uniform percentile), not a measured empirical correlation. Independent streams are justified only as explicit fixture assumptions; they are not asserted as real-world facts. The event outcome uniform is generated on a separate seeded stream from its probability draw.

Four route cases are included: own development, in-licensing, localization with a separately modelled manufacturing partner, and rights acquisition. All routes use the same synthetic one-time-course patient forecast, currency, horizon, nominal basis and tax treatment. Partner and owner perspectives remain separate; internal transfers remain paired and are not netted into a fictitious combined owner.

## Output interpretation

- \`expected_npv\`: arithmetic mean of simulated path NPVs.
- \`probability_positive_npv\`: fraction of successful paths with NPV greater than zero.
- \`npv_p10\`, \`npv_p50\`, \`npv_p90\`: empirical nearest-rank quantiles.
- \`successful_simulations\`: completed valid paths; invalid required inputs fail closed rather than being silently dropped.
- \`paired_route_comparisons\`: route-A minus route-B paired NPV distribution using common random numbers.
- \`event_outcomes\`: attempts and successes; a child event is not attempted when its parent fails.

These outputs are conditional on the supplied probability distributions, bounds, dependence declarations and event model. The three deterministic commercial cases are not used as probability weights or quantiles. When analyst assumptions or mixed data are supplied, the result is explicitly conditional on that chosen model. The included fixture is marked \`synthetic\` and \`qa_only\`.

## Guardrails and current limitations

- A valid current gate is required: \`can_calculate_npv\`, identity approval, commercial approval and input-digest validity must all be true. Monte Carlo does not override expert approval or feasibility.
- Required forecast inputs, route cash-flow amounts, discount rates and event probabilities must be usable, provenance-labelled evidence.
- The prototype supports constant, uniform, triangular and discrete distributions (discrete values are equiprobable). Dependence is either independent streams or a shared uniform percentile group; general copulas, calibrated correlations, time-varying stochastic processes and parameter estimation are not implemented.
- Event probability is conditional on parent success. Sibling events are independent conditional on parent success, matching the current cash-flow engine's event-tree contract.
- The prototype reports path-level NPV statistics; it does not model FX, inflation escalation, tax calculation, terminal value, price/volume feedback, correlated macroeconomic processes, rights feasibility or manufacturing readiness.
- UI and XLSX output are deliberately deferred until B2 reviews the schema and numerical results.

## Handoff contract

B2 can call \`run_monte_carlo(model)\` from \`radar.commercial.monte_carlo\`. The output is JSON-compatible and includes model metadata, variable definitions and sample summaries, per-route/per-owner distributions, event outcomes, paired route comparisons, methodology and runtime. UI/XLSX integration should preserve the \`conditional_monte_carlo\` status and show synthetic/analyst-conditional classification prominently.


## Statistical diagnostics and validation hardening

The prototype additionally reports:

- A normal-approximation 95% confidence interval and standard error for expected NPV. This is an interval for the Monte Carlo estimate of the mean, not a P10/P90 prediction interval.
- A 95% Wilson score interval for the estimated probability of positive NPV.
- Spearman rank associations between each sampled input in scope and each route/owner NPV. These are descriptive monotonic associations under the chosen simulation design, not causal effects; shared dependent inputs can share explanatory variation.
- Paired route comparisons for every economic owner common to both routes, with confidence intervals for the mean NPV difference and Wilson intervals for the probability that route A beats route B.

Before sampling, the prototype validates event ID uniqueness, parent references, cycles, parent-before-child chronology and event probabilities in [0, 1]. It precomputes the validated event order once per route, then binds that order to each iteration's copied cash-flow model so event outcomes never mutate the source model or leak between iterations. Event IDs shared across routes must have consistent parent and year, enabling common random numbers to represent the same event.

Dependence declarations are schema-checked. `independent_of` must reference distinct declared variables and cannot include the variable itself. Shared-uniform groups must contain at least two variables. The route owner map must use the cash-flow engine's supported economic owners and route types; paired comparisons are emitted only for owners common to both routes.

The expected-NPV confidence interval is a normal approximation based on the sample standard error. It may be less reliable for very small samples or highly skewed/heavy-tailed NPV distributions; increase the simulation count and inspect the distribution/quantiles before using it. The Wilson interval is used for the Bernoulli estimate `P(NPV > 0)`.


The caller's input model is treated as immutable: each simulation mutates only the copied cash-flow model returned by the patient-sales adapter. Event validation also enforces the engine's maximum event count and requires event years to fall inside the cash-flow horizon.


Event outcome summaries also include a 95% Wilson interval for the conditional success rate among attempted events. The four-route CI example logs mean-NPV standard errors and confidence intervals, Wilson intervals for P(NPV > 0), and checks that a 20% net-price increase improves each Izvarino owner perspective while leaving the manufacturing partner perspective unchanged.

Event outcome summaries distinguish attempted events, successful and failed attempts, and events not attempted because a parent failed. Wilson intervals are calculated only over attempted events, so the reported conditional success rate is not diluted by parent failures. Regression coverage verifies this parent-gated accounting across the four-route fixture.


Sampled variable metadata includes an explicit provenance tier: `synthetic` for synthetic fixtures, `analyst_assumption` when no source is supplied or the source is explicitly typed as an analyst assumption, and `source` when a source reference is supplied. This prevents a real source reference from being mislabeled as an analyst assumption in the output contract. Empty source strings and empty/unlocatable source objects are rejected; synthetic and analyst-assumption source objects require a non-empty label (or title), while other source objects require a non-empty URL, locator, reference, title or label.

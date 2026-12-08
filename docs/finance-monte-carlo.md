# Monte Carlo prototype

## Scope and status

This is a separate, synthetic-only sensitivity layer over the existing commercial
finance engines. It does not replace the three pessimistic/base/optimistic
scenario cases: those are deterministic sensitivity coordinates, not
probabilities, distributions or quantiles.

The prototype samples explicit analyst-selected distributions, runs each draw
through patient_forecast.calculate_forecast, attaches sales with
patient_cashflow_adapter.attach_patient_forecast_sales, and calculates owner
cash flows with cashflow_engine.calculate. The four route identifiers are
checked against dossier.COMPARISON_ROUTES.

No clinical, regulatory, reimbursement, territorial-rights, manufacturing
capacity or contract feasibility is inferred. The example is not an
INN-specific commercial forecast, route recommendation or investment decision.
Every probability and quantile is conditional on the synthetic model described
below. No UI or XLSX integration is included in this PR.

## Reproducible example

    from radar.commercial.monte_carlo import (
        run_monte_carlo,
        run_sensitivity,
        synthetic_example_spec,
    )

    spec = synthetic_example_spec(seed=20261208, iterations=500)
    result = run_monte_carlo(spec)

    higher_price = dict(spec["shared_distributions"]["net_price_per_pack"])
    higher_price["parameters"] = dict(higher_price["parameters"])
    higher_price["parameters"]["median"] *= 1.25
    sensitivity = run_sensitivity(spec, "net_price_per_pack", higher_price)

The example runner is python tools/run_monte_carlo_example.py. CI uploads the
complete input, result and paired sensitivity report as a short-lived QA
artifact. The report includes runtime and the first three sampled draws.

## Distribution manifest

All source records are explicitly marked
synthetic_analyst_assumption with reference MC-SYNTH-2026-01. They are not
observations or literature-derived probabilities. Bounds are hard sampling
bounds; they are not confidence intervals.

### Shared market and finance inputs

| Variable | Distribution and parameters | Unit | Bounds |
|---|---|---|---|
| Opening eligible cohort | Truncated lognormal, median 1,000, sigma 0.45 | patients | 100–10,000 |
| New-cohort ratio | Scaled Beta, alpha 2, beta 18 | fraction of opening cohort/year | 0–0.30 |
| Access | Scaled Beta, alpha 5, beta 9 | fraction | 0.05–0.80 |
| Prescribing share | Scaled Beta, alpha 2, beta 8 | fraction | 0.01–0.60 |
| Duration | Discrete: 6 / 12 / 24 months with weights 0.20 / 0.60 / 0.20 | months | 6–24 |
| Annual pack intensity | Triangular, low 6, mode 12, high 24 | pack-equivalents/patient/52 weeks | 6–24 |
| Manufacturer-net price | Truncated lognormal, median RUB 10,000, sigma 0.35 | RUB/pack-equivalent | 1,000–100,000 |
| Monthly discontinuation | Scaled Beta, alpha 2, beta 48 | fraction/month | 0.001–0.15 |
| Commercial launch probability | Scaled Beta, alpha 6, beta 4 | probability | 0.05–0.95 |
| Izvarino discount rate | Triangular, low 0.12, mode 0.18, high 0.25 | fraction/year, real | 0.12–0.25 |
| Partner discount rate | Triangular, low 0.12, mode 0.18, high 0.25 | fraction/year, real | 0.12–0.25 |
| Regulatory budget | Triangular, RUB 8m / 20m / 50m | RUB total | 8m–50m |

### Route-specific inputs

All route budgets are synthetic RUB assumptions. Triangular parameters are
low/mode/high.

| Route | Variable | Distribution and parameters | Unit | Bounds |
|---|---|---|---|---|
| Development | Clinical development | Triangular 50m / 120m / 300m | RUB total | 50m–300m |
| Development | COGS ratio | Scaled Beta 4 / 6 | fraction of net price | 0.05–0.65 |
| Development | Fixed cost | Triangular 5m / 15m / 30m | RUB/year | 5m–30m |
| Licensing | Upfront | Triangular 20m / 80m / 200m | RUB total | 20m–200m |
| Licensing | Milestone | Triangular 10m / 40m / 100m | RUB/milestone | 10m–100m |
| Licensing | COGS ratio | Scaled Beta 4 / 6 | fraction of net price | 0.05–0.65 |
| Licensing | Royalty | Scaled Beta 2 / 18 | fraction of net sales | 0.03–0.20 |
| Licensing | Fixed cost | Triangular 5m / 15m / 30m | RUB/year | 5m–30m |
| Localization | Technology transfer | Triangular 10m / 40m / 100m | RUB total | 10m–100m |
| Localization | Partner capex | Triangular 15m / 60m / 150m | RUB total | 15m–150m |
| Localization | Manufacturing service ratio | Scaled Beta 4 / 6 | fraction of net price | 0.10–0.60 |
| Localization | Partner production COGS ratio | Scaled Beta 4 / 6 | fraction of net price | 0.20–0.80 |
| Localization | Fixed cost | Triangular 5m / 15m / 30m | RUB/year | 5m–30m |
| Rights acquisition | Upfront | Triangular 50m / 200m / 500m | RUB total | 50m–500m |
| Rights acquisition | Milestone | Triangular 15m / 60m / 150m | RUB total | 15m–150m |
| Rights acquisition | COGS ratio | Scaled Beta 4 / 6 | fraction of net price | 0.05–0.65 |
| Rights acquisition | Royalty | Scaled Beta 2 / 18 | fraction of net sales | 0.03–0.20 |
| Rights acquisition | Fixed cost | Triangular 5m / 15m / 30m | RUB/year | 5m–30m |

The exact parameter names and machine-readable definitions are in
synthetic_example_spec() and are returned in distribution_manifest.

## Dependencies and independence

- new_eligible_annual = existing_eligible × new_cohort_ratio. This creates
  positive dependence between the opening cohort and new annual cohort; the
  ratio is sampled separately. The cohorts are assumed disjoint.
- units_per_month = packs_per_treated_patient_year ÷ 12, matching the
  existing chronic forecast input contract.
- Absolute route COGS and manufacturing fees are derived as sampled net price
  multiplied by a route-specific cost ratio. Therefore absolute unit costs
  move with price; the ratios are sampled separately.
- Access and prescribing share are independent in this synthetic model:
  availability/reimbursement and prescriber uptake are distinct drivers, and
  no joint calibration data is available.
- Duration and monthly discontinuation are independent: the former is an
  accounting duration cap, the latter a persistence loss. Their empirical
  dependence is unknown.
- Launch probability and route budgets are independent because no calibrated
  relationship is available. Route-specific cost ratios are independent across
  mutually exclusive routes.
- Opening cohort, access, share, duration, pack intensity, net price, monthly
  discontinuation, launch probability, discount rates and regulatory budget
  are sampled once per iteration and reused across all four routes (common
  random numbers). This reduces noise in paired route comparisons.

These are explicit modelling choices, not established empirical relationships.
Changing them can materially change the output.

## Event probability is not double-counted

For each sampled assumption vector, the engine evaluates two launch paths:
success and failure. It calculates the NPV of each path through
cashflow_engine.calculate, then combines them once using the sampled launch
probability:

    expected NPV = p × NPV(success) + (1 − p) × NPV(failure)

    P(NPV > 0) = p × I(NPV(success) > 0) + (1 − p) × I(NPV(failure) > 0)

No second Bernoulli launch draw is made. The prototype also runs the existing
cash-flow engine with the original event probability and asserts that its
expected NPV and probability-positive metric match the two-path combination.
P10/P50/P90 are weighted quantiles over all sampled assumption vectors and
their exact launch paths.

## Output semantics

For each route and owner perspective the result contains:

- mean expected NPV across successful assumption draws;
- P(NPV > 0) across assumption draws and exact launch paths;
- weighted P10/P50/P90 NPV;
- successful and failed assumption-draw counts.

The top-level successful count is the minimum successful count across the
four company perspectives and the localization partner perspective. Partner
NPV is reported separately for localization and is never added to Izvarino
NPV. runtime_ms is the measured wall time for the run. The audit trace retains
the complete shared input vector (including values used to derive cohort size
and monthly dispensing intensity) for the first three draws.

## Sensitivity comparison

The example changes only the median net-price assumption from RUB 10,000 to
RUB 12,500, retains the same seed, and therefore uses paired common random
numbers. The resulting NPV difference is a conditional sensitivity to that
one model change, not evidence that the higher price is achievable.

## Blocking and validation

The run is blocked before simulation if a mandatory distribution is absent,
malformed, unbounded, missing a unit/assumption/source label, or outside the
supported distribution family. A blocked run returns no route metrics and
zero successful simulations. Generated forecast and cash-flow models are
validated by the existing engines on every draw.

## Current limitations

- Synthetic-only input mode; no empirical parameter calibration.
- Chronic patient-forecast mechanics only.
- One commercial-launch event is integrated exactly. Nested/competing events
  and uncertainty in event graphs are deferred.
- No route feasibility, rights, site qualification, manufacturing capacity or
  expert approvals are inferred.
- No UI, XLSX, API or production workflow integration. B2 review is required
  before choosing a downstream contract.

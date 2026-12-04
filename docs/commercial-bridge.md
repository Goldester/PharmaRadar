# Commercial backend — Agent B, RC3

Base: 61302632c9a8382a1c9d62ddb8bf2d13808d2055. Restores the Russian-INN resolver logic from old PR #17 without redistributing its crosswalk data. Source-specific rights remain governed by DATA_LICENSES.md.

## Local evidence
- Optional file `<workspace>/russian_inn_crosswalk.json`: schema `pharmaradar.commercial.russian_inn_crosswalk.v1`, records with russian_inn, international_inn, chembl_id, sources (HTTPS URL and locator). Only use lawfully obtained reviewed records; absence is supported. No file is shipped.
- Existing source-import accepts the normalized cohort evidence schema under europe_pmc. Preserve exact RU indication, population, year, unit, method, source and locator. Imported data is not an approval. Do not copy historical indexes without permission.
- GRLS snapshots and Krug Dobra records remain separate source-dated molecule context, not eligibility, coverage share, or approved indication. The outer registration_access_context shape follows the source stream's pharmaradar.ru_source_bundle.v1 (registration and access_programs); the workspace snapshot adapter retains its products field and original receipt. Crosswalk file digest is retained. EIS purchaser price is not manufacturer net.
- External identity evidence remains a candidate; ambiguous or truncated searches stop. Exact ChEMBL match is checked before joining a local catalog. No rank is inferred.

## API handoff
Existing POST /api/v1/jobs: kind=commercial, query=<Russian INN>, live=true. Healthy-volunteer-only conditions remain in research_contexts and are excluded from commercial dossiers; other conditions remain provisional. The first page of each search and the current three-deep-dive cap remain bounded, with deferred conditions visible. Each indication_dossiers row gains commercial_contract with scope, funnel, reference_scenario_groups, scenarios, registration_access_context, first_blocked_stage, commercial_conclusion, next_action, reconsider_if, review_gates. Existing fields remain unchanged. The new view is preliminary and has null financial results.

For actual financial sensitivity submit kind=finance, operation=scenarios, payload={schema:"pharmaradar.commercial.scenarios.v1",cases:{pessimistic:full_packet,base:full_packet,optimistic:full_packet}}. Each packet is the existing complete dossier request, separately approved with both SHA-256 gates. The existing finance request with no scenarios operation is unchanged. The envelope rejects differing identity evidence, demand kind, route or valuation basis; no probability weights are assigned. It calls the existing full build_dossier for every case. This is not a route comparison.

A foreign price comparison still requires exact comparator indication and regimen, country, currency, observation date, price tier, packaging, FX, VAT, and explicit RU realization scenario. Development/license/localization/refusal require separate rights, FTO, costs, event probabilities and owner-specific cash flows; do not infer from trials or listings.

## Verification
Run python -m unittest discover -s workspace_tests -p test_commercial_bridge.py -v. Tests are provided for synthetic ChEMBL responses (three Russian spellings, ambiguity and crosswalk conflict), scoped local cohort import, real patient_forecast arithmetic and missing gate rejection. No live registry tests, real cohort inputs or actual financial approval are claimed here.

Additional tests cover three one-input synthetic protocol-to-dossier paths, exclusion of healthy volunteers, and the real three-case financial pipeline using the old synthetic-only fixture. These are test definitions, not a reported CI pass.

## Universal discovery
Orthographic variants are bounded and drug-independent. Unresolved Cyrillic names stop with source candidates rather than being merged; a literal Latin research code can be searched without pretending it has a ChEMBL identity. CT.gov searches retrieve up to three pages per term, with per-page receipts, partial errors, truncation and the complete bounded indication inventory. Deep dives remain limited, not a claim of exhaustive search. Tests include additional therapeutic areas and arbitrary synthetic study names.

## Drug-independent market evidence (local only)

The existing `cohort_evidence.json` cache file / normalized Europe PMC import may contain additional `kind: commercial_input` records. Each uses the exact source-defined population_id, INN, indication, clinical criteria, RU territory, period and explicit source_date, source URL + locator, method and status verified/estimate. Field/unit pairs are defined in indication_funnel.MARKET_FIELDS. Basis is 52_week_equivalents (prevalent patients only) or single_course (prevalent stock, annual new eligible patients, episodes or courses). Access must name its eligible denominator and accessible numerator; share must use the same accessible denominator. Pack, dose and net require the same regimen_id and presentation_id; price_basis must be manufacturer_net. No midpoint, conflicting records or payer/ceiling price substituted. The additional scoped_market_funnel is preliminary; it does not write financial approvals. Legacy reference scenarios remain separate. The example in tests uses an arbitrary molecule/condition, not a built-in disease list.

Foreign comparator price references use `kind: foreign_price_reference`, the same target cohort scope, source and dates, plus comparator_inn, country, currency, price_tier, vat_basis, comparable exposure packs, presentation_id, regimen_id, comparability_method and a source-dated FX quote (RUB_per_currency_unit). Result is a foreign RUB-equivalent reference cost per exposure, never a target manufacturer net price. Neither the comparator's clinical equivalence nor Russian price is inferred. Registry pagination changes receipt shape and request URLs: older cached drafts must be regenerated before review.

## No NCT is not no drug

The workspace searches independently imported US product labels by exact active ingredient. When no indication dossier is found in the registry, it additionally attempts bounded DailyMed name/SPL lookups via the existing source cache. Product-label indication text is a separate review candidate with source, setId, edition/date, exact ingredient or combination context and null NCT; it does not turn into approved Russian indications or a financial packet. For an exact Russian registration without confirmed international spelling, the workspace retains registration/price/access context without merging substances or inventing a clinical identity. `evidence_path` distinguishes registry, label-only and no-confirmed-indication states. Interface implementation remains the other stream's responsibility.

The commercial API accepts `max_indications` (1–10, default 3) for deeper processing; the remaining bounded inventory remains available for targeted requests with indication/NCT. Label-source outages are distinct from a checked negative.

Orthographic coverage includes generic recurring international word-part variants (not drug-specific exceptions). These are strictly search hints; any identity collision or missing source confirmation still requires a reviewed selection or locally imported crosswalk. Multilingual names with no resolvable dictionary entry are not guaranteed to resolve automatically.

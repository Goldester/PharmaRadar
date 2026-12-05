# Market-data discovery and model handoff

This path is additive to the shared dossier contract. It does not change `market.py`, XLSX generation or the commercial UI.

## Russian disease denominator

The ordinary molecule profile resolves each selected registry condition through the existing consent-aware ICD-10 resolver. A unique selected code is attached to the indication dossier and used alongside normalized indication aliases to search the built-in and operator-imported official-statistics index.

The built-in national observations include the 2023 CNIIIOIZ/Ministry of Health report, table 2.14, for ICD-10 E11 (type 2 diabetes):
- 2023: 5,168,374 registered patients; 3,529.2 per 100,000.
- 2022: 4,897,749 registered patients; 3,338.3 per 100,000.
- Classification crosswalk: Form 12, row 5.2.4.
- Report scope: population covered by the 2023 report; the report excludes the DPR, LPR, Zaporizhzhia and Kherson regions.

These are `reference_only` registered disease totals, not a drug-eligible cohort, unique treated patients, point prevalence or new starts. The 2023 observation is a historical Ministry-report series, not a 2026 count. A parallel source adapter in PR #14 adds the Diaregistry snapshot dated 01.01.2026 (5,366,995 registered T2D patients; 3,569 per 100,000 across 89 regions). The two sources have different population coverage and remain separate source-specific denominators; they must not be summed or treated as a continuous trend without harmonization.

For every indication, the dossier exposes:
- resolved ICD codes and their resolution status/source;
- matched official-statistics records and source locators;
- disease totals separately from eligible-patient estimates;
- required filters and whether they were quantified;
- protocol criteria as trial-applicability evidence only;
- a null joint-prevalence estimate when compatible same-population marginals are unavailable.

A ClinicalTrials.gov enrollment count is never used as a Russian denominator. When no compatible joint distribution exists, the eligible cohort stays `null`; unrelated marginals are not multiplied.

Operator-supplied official statistics remain available through the existing `official_statistics.v1` workbook import. It requires a source-host allowlist, source labels, rights basis, observation date and checksum; imported records remain reference-only.

## Russian price and pack matching

The ordinary profile continues to use the existing GRLS and Ministry price-register search. A ceiling observation becomes a price anchor only after:
1. exact requested INN;
2. exact registration-number join to GRLS;
3. active price-register marker and dated source receipt;
4. exact presentation-text match to the GRLS form;
5. successful strict normalization of form, strength and units per pack.

A non-exact presentation remains a visible candidate with a reason; it is not promoted to a price anchor. In blister layouts, the count before `шт.` is the total retail-pack unit count; the parenthesized blister count is units per blister, not a second multiplier. Multiple distinct pack variants are retained as separate candidates and do not silently select one pack coefficient.

Dapagliflozin has a 10 mg once-daily, 52-week adult reference exposure for type 2 diabetes, heart failure and chronic kidney disease, sourced from the EMA Forxiga product information (edition 12 March 2026). This is an EU label reference, not a Russian guideline or individualized prescription. It is joined to a Russian price only as a reference calculation. The derived pack-equivalent coefficient is not actual consumption and the registered ceiling is not manufacturer net.

Price types remain separate:
- registered ceiling excluding VAT;
- buyer procurement contract unit price;
- manufacturer net price.

The first two are reference observations unless separately reconciled. Manufacturer net stays `null` until a source supports it.

## Revenue contract

The existing `indication_dossiers[].preliminary_potential.revenue_contract` is preserved. Additive benchmark fields are:
- `benchmarks.russian_disease_denominators`;
- `benchmarks.matched_icd_codes`;
- `benchmarks.clinical_filter_assessment`;
- `benchmarks.registered_ceiling_candidates`.

`benchmarks.registered_ceiling` remains a single exact target presentation benchmark. The `actual_estimate` and `revenue_scenarios` continue to use nulls for missing eligible patients, access, share, pack consumption or manufacturer net. A disease total or ceiling price does not become an actual revenue input.

## Current limitations

This first path does not yet discover foreign list prices live for unregistered molecules, does not query live EIS procurement contracts, and does not infer a joint clinical cohort from unrelated marginal prevalence. Foreign price records already supported by the existing import/FX path can be used as reference-only observations. These are explicit next-source gaps, not silent substitutions.

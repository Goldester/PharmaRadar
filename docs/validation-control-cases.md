# Control-case validation references

These are source-backed test oracles for the generic pipeline, not hardcoded molecule mappings. They must be retrieved through the normal identity and registry adapters. Clinical enrollment is protocol metadata only and must never become a Russian patient count. TRIUMPH-1's 2,335 participants and TRIUMPH-4's 445 participants are not Russian patient denominators.

## Molecule → study → indication → protocol cohort

| Input | Exact study | Indication scope | Protocol filters that must remain attached |
|---|---|---|---|
| Retatrutide | TRIUMPH-1, NCT05929066 | Obesity/overweight; knee OA and OSA are separate subsets | Adults; BMI ≥30, or ≥27 with specified comorbidity; at least one unsuccessful dietary effort; diabetes excluded |
| Dupilumab | NCT01859988 | Atopic dermatitis | Adults with chronic AD for at least 3 years and inadequate response to topical treatment |
| Mavacamten | VALOR-HCM, NCT04349072 | Symptomatic obstructive hypertrophic cardiomyopathy eligible for septal reduction | Adults; symptomatic oHCM; referred/under consideration for septal reduction; LVEF and other protocol restrictions |

**Important registry disambiguation:** NCT05931367 is TRIUMPH-4, not TRIUMPH-1. It must not be attached to a TRIUMPH-1 dossier merely because both studies investigate retatrutide and include obesity/overweight populations.

Sources:

- TRIUMPH-1: https://clinicaltrials.gov/study/NCT05929066
- TRIUMPH-4: https://clinicaltrials.gov/study/NCT05931367
- Dupilumab AD: https://clinicaltrials.gov/study/NCT01859988
- Mavacamten VALOR-HCM: https://clinicaltrials.gov/study/NCT04349072

## Nomenclature → country → therapy → source

| Input | Disease | Russian guideline edition | First documented inclusion |
|---|---|---:|---|
| L20 | Atopic dermatitis | 2024 | null unless an explicit inclusion-history source is found |
| G40 | Epilepsy | 2022 | null unless an explicit inclusion-history source is found |

The 2024 Russian atopic dermatitis guideline lists topical and systemic therapy options, including dupilumab for moderate/severe disease. That is a guideline mention, not proof of registration or current market availability.

The Russian epilepsy guideline covers G40.0–G40.9 and related codes; its edition year is 2022 and the stated review deadline was 2024. Currentness must be checked before representing it as the latest edition.

Sources:

- Atopic dermatitis, L20, Russian guideline approved 27 June 2024: https://base.garant.ru/410443713/
- Epilepsy, G40, Russian guideline 2022: https://base.garant.ru/405185073/
- Alternative official-text mirror for epilepsy: https://minzdrav.clinirec.ru/kr/epilepsiya-i-epilepticheskiy-status-u-vzroslyh-i-detey/

## Interpretation rules

1. Preserve protocol age, severity, prior-treatment and comorbidity filters per NCT; do not transfer a filter to another trial or indication.
2. Keep the study enrollment field in the trial record only. It is not a Russian denominator.
3. Distinguish guideline mention, regulatory registration and commercial availability as three independent statuses.
4. If only a guideline edition year is known, store that year and leave first documented inclusion date null.
5. The three molecule examples are not special cases in the production resolver; the same adapters and schemas must work for an unprepared molecule such as mavacamten.

## Therapy-map evidence separation

Each therapy option in the country map carries independent fields:

- \`guideline_mention\`: \`verified\` for reviewed positive/negative recommendation rows, \`benchmark\` for source-backed candidates/extractions awaiting clinical review, and \`missing\` for label-only or absent guideline evidence.
- \`registration_evidence[]\`: separate per-INN country-registry evidence. A valid active GRLS match is \`verified / registered_active\`; no match in a checked snapshot remains \`missing\`, not a claim of non-registration. An FDA SPL NDA/BLA/ANDA application number is only a \`benchmark\`, not a current approval-status check. JP/CN use locally connected PMDA/CDE registration records when present.
- \`market_availability[]\`: separate per-INN direct availability evidence. It remains \`missing\` unless a dated sales, stock or distribution source directly supports availability.
- \`market_signals[]\`: separate evidence such as a Russian registered-price ceiling. These are \`benchmark\` signals and do not establish manufacturer net price, actual sales or current stock.

All per-INN records retain the molecule name, country, date, source and method so combination therapies cannot silently pool registration or availability evidence. Guideline mention, registration and market availability are never inferred from one another.

## Trial eligibility versus Russian population

The ClinicalTrials.gov eligibility module is retained as protocol evidence and matched against the source-defined target cohort. Age and condition fields are checked separately from severity, treatment-line and exclusion language. If those criteria are not fully mapped, a candidate cohort count remains a benchmark and the first missing link is protocol applicability. No trial enrollment count is transferred to the Russian population.

Research-code aliases are handled as literal search inputs through the same registry adapters, not by a fixed production lookup table. Examples on the control records include retatrutide / LY3437943, dupilumab / REGN668, and mavacamten / MYK-461. The resolver preserves the original code as a clinical-search term when no exact ChEMBL or curated crosswalk identity is confirmed; the study intervention must still verify the candidate.

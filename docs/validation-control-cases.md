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

## Cross-country live source control for L20 and G40 (checked 2026-12-05)

The following are source-discovery controls, not evidence that every document is fully ingested by the local adapter. Edition year and first documented inclusion are separate fields; first inclusion remains \`null\` unless a dated historical source explicitly proves it.

| Country | L20 — atopic dermatitis | G40 — epilepsy | Retrieval / interpretation boundary |
|---|---|---|---|
| RU | Ministry guideline CR265_3, edition 2024; includes topical and systemic treatment and references dupilumab in the appropriate severity context | Ministry guideline CR741_1, edition 2022; covers G40.0–G40.9 and related codes; stated review deadline 2024 | L20 source text available via official-text mirrors and official CR record; G40 official preview did not yield readable text in this check. Do not label the 2022 edition latest without a fresh catalog confirmation. |
| US | AAD systemic-treatment guideline 2023 plus focused update 2025; AAD lists dupilumab among strongly recommended adult systemic options | AES official index lists focused epilepsy guidelines by scope, including 2026 infantile epilepsy and epilepsy surgery, 2018 new-onset and treatment-resistant epilepsy, and 2016 convulsive status epilepticus | Do not collapse the scoped epilepsy documents into one universal G40 recommendation. FDA registration and market availability remain separate. |
| JP | Japanese Dermatological Association / Japanese Allergy Society guideline 2024; biologic options include dupilumab for refractory moderate-to-severe disease | Japanese Neurological Society epilepsy guideline 2018 with 2022 supplement; official index continues to list both | Public JDS and Neurology Society pages are available, but are not yet queried by the automated Asia adapter. The current adapter returns early when Minds permission is absent; PR #4 handoff requests continuing with public JDS/Neurology-JP catalogs while recording Minds as rights-restricted. |
| CN | Chinese Society of Dermatology AD guideline 2020 is the direct AD source found | Chinese Neurology Society sources include the 2025 initial antiseizure medication guideline for newly diagnosed epilepsy, 2025 adult convulsive status guideline, and 2026 neuromodulation guideline | Yiigle and MedNexus/Chinese Journal sources are rights-restricted in the adapter unless explicit permissions are configured. Preserve metadata candidates and access receipts; do not copy full text or mark extracted recommendations verified without authorized review. The 2026 general dermatitis/eczema guideline explicitly excludes AD and must not be used as an L20-specific recommendation source. |

Checked public source catalogs and documents:

- RU L20: https://cr.minzdrav.gov.ru/preview-cr/265_3 and https://base.garant.ru/410443713/
- RU G40: https://cr.minzdrav.gov.ru/preview-cr/741_1 and https://base.garant.ru/405185073/
- US L20: https://www.aad.org/member/clinical-quality/guidelines/atopic-dermatitis
- US G40: https://aesnet.org/clinical-care/clinical-guidance/guidelines
- JP L20: https://www.dermatol.or.jp/medical/guideline/4742/
- JP G40: https://www.neurology-jp.org/guidelinem/tenkan_tuiho_2018_ver2022.html
- CN L20: https://cmab.yiigle.com/uploads/guide_html/%E4%B8%AD%E5%9B%BD%E7%89%B9%E5%BA%94%E6%80%A7%E7%9A%AE%E7%82%8E%E8%AF%8A%E7%96%97%E6%8C%87%E5%8D%97%EF%BC%882020%E7%89%88%EF%BC%89.html
- CN G40: https://cs.medjournals.cn/cn/toc/69199 and https://cs.medjournals.cn/cn/zhsjkzz/collections/6734

For all rows above, the first documented recommendation-inclusion date is unknown in the checked material and must remain \`null\`. The publication/edition date must not be copied into that field.

## ClinicalTrials.gov control record dates and filters

The live ClinicalTrials.gov records were checked on 2026-12-05. Preserve the registry's \`last_update\` separately from the local retrieval/source receipt.

| NCT | Registry update | Actual enrollment | Directly relevant criteria |
|---|---:|---:|---|
| NCT05929066 / TRIUMPH-1 | 2026-06-03 | 2,335 | Age 18+; BMI ≥30 or ≥27 with specified comorbidity; at least one unsuccessful dietary effort; diabetes mellitus excluded. Knee OA and OSA have separate GOA1/GSA1 subset criteria in the same master protocol. |
| NCT01859988 / dupilumab AD | 2017-08-28 | 380 | Adults 18+; chronic AD for at least 3 years; inadequate response to topical treatment or topical treatment inadvisable. |
| NCT04349072 / VALOR-HCM | 2025-05-23 | 112 | Age 18+; symptomatic obstructive HCM; referred/under consideration for septal reduction; LVEF ≥60%; prior invasive septal reduction excluded. |

The TRIUMPH-1 official title names obesity/overweight, while the brief summary identifies knee OA and OSA as subsets. Automatic indication discovery therefore treats obesity/overweight as title-supported candidates and keeps OA/OSA visible as research contexts unless explicitly selected. This is a conservative classification, not an assertion that the subsets are unimportant.

ClinicalTrials.gov enrollment values above are retained only as study metadata. They are never used as Russian prevalence, eligible patients, treatment volume or revenue denominators.

Mavacamten is the independent third-area molecule control without a prepared dossier card. ChEMBL record \`CHEMBL4297517\` resolves the INN \`mavacamten\`; research-code alias \`MYK-461\` is retained as a search term and resolves to the same candidate. The exact VALOR-HCM study identifier \`NCT04349072\` is then verified against the ClinicalTrials.gov record. This proves identity/study discovery only; it does not imply Russian registration or availability.

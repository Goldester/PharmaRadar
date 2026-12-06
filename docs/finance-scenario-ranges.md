# Financial scenario-range contract v1

The helper in \`radar/commercial/scenario_ranges.py\` builds three preliminary input sets without changing the source facts and without calculating NPV.

## Interface for PR #34

\`\`\`python
build_scenario_ranges(
    scope,
    direct_inputs,
    analog_inputs=None,
    benchmark_inputs=None,
    stress_inputs=None,
    route_conditions=None,
    as_of=None,
)
\`\`\`

The result is \`pharmaradar.commercial.scenario_ranges.v1\` and contains:

- \`input_ranges[field]\`: low/base/high, unit, status, provenance tier, source, source date, method, assumption, confidence and missing reason.
- \`scenarios.{pessimistic,base,optimistic}.inputs[field]\`: one scenario value with the original fact status retained separately.
- \`route_conditions\`: route rights and production capability are independent conditions, not numeric cost assumptions.
- \`readiness\`: missing inputs and confidence floor; NPV is always false.

Evidence selection order is exact direct evidence, explicitly compatible same-indication/class analogue, then a sourced broad benchmark. The final optional stress-only tier is labelled \`stress\`, never \`benchmark\`. Unit mismatch, unverified scope and unverified trial applicability are rejected. The helper does not mutate any input object.

## Worked case 1 — ralinepag / Group 1 PAH / NCT03626688

As of 2026-12-06, the following is a traceable preliminary case, not an investment estimate:

| Input | Scenario handling | Basis and limitation |
|---|---|---|
| Russian eligible cohort | Missing in all three scenarios | Russian PAH registry counts are context only. The 2024 Russian guideline cites 740 newly diagnosed PAH patients in the registry; this is not a national prevalence denominator or an eligible ralinepag cohort. |
| Access | Comparable-analogue range, low confidence | In a 2012–2017 Russian PAH registry, 69.9% of 470 PAH patients received PAH-specific therapy. This is not ralinepag access; it can only inform a wide same-indication analogue. |
| Prescribing share | Missing | No ralinepag Russian prescribing share was identified. A different PAH drug's share is not silently transferred. |
| Treatment duration | Missing | NCT03626688 is event-driven with follow-up up to three years. Trial follow-up is not an observed individual treatment duration. |
| Regimen/exposure | Direct clinical reference; no Russian pack coefficient | NCT03626688 used once-daily extended-release ralinepag at 50/250/400 mcg, titrated to the highest tolerated dose. This does not establish a Russian SKU or annual pack coefficient. |
| Manufacturer net price | Missing | No Russian ralinepag net price or exact target presentation was found. |
| Comparable price reference | Reference only | FAS decision of 2026-09-14 lists a 109,101.97 RUB manufacturer ceiling for selexipag 200/800 mcg packs of 60 tablets. It is an analogue ceiling, not ralinepag net price. |
| Development/licensing/localization/rights costs | Missing or stress-only | No verified ralinepag rights, license terms, transfer agreement, qualified manufacturing site, capex or route-specific cost ledger. |

The NCT record reports 687 trial participants, once-daily extended-release dosing titrated to the highest tolerated dose, and event-driven follow-up up to three years. Trial enrollment is not a Russian population denominator. The 2019 Russian PAH registry paper reports 470 adults in 15 expert centres during 2012–2017; 69.9% received any PAH-specific therapy. A separate 2020 Russian PH registry paper reports 1,105 PAH/CTEPH patients across 52 regions through 2019, including 727 newly diagnosed patients. These registry counts are not interchangeable and neither is national prevalence. The 2024 Russian PAH guideline separately cites 740 newly diagnosed PAH patients in the registry. The 2026 FAS decision is a registered ceiling for selexipag, not manufacturer net for ralinepag.

## Worked case 2 — dupilumab / atopic dermatitis / NCT02755649

| Input | Scenario handling | Basis and limitation |
|---|---|---|
| Russian eligible cohort | Missing in all three scenarios | Russian guideline reports 384.7 recorded AD cases per 100,000 population in 2022, all ages. This is disease context, not adult severe/systemic-treatment-eligible patients. |
| Access | Missing or stress-only | No same-denominator Russian access transition was identified. |
| Prescribing share | Missing | No target-market dupilumab share with an explicit eligible/access denominator was identified. |
| Treatment duration | Missing | NCT02755649 is a 16-week trial in adults with severe AD inadequately controlled by or unsuitable for ciclosporin. A study period is not a patient-level treatment duration. |
| Regimen | Direct clinical reference, not a Russian pack fact | NCT02755649 used a 600 mg loading dose, then 300 mg weekly or every two weeks with topical corticosteroids for 16 weeks. This does not establish the Russian pack coefficient or patient treatment duration. |
| Manufacturer net price | Missing | The FAS decision of 2026-10-19 did not approve the requested 71,597.65 RUB ceiling for a two-syringe pack; the rejected proposal is not an approved ceiling or net price. |
| Route costs | Missing or stress-only | No reviewed deal terms, rights, manufacturing capacity, localization capex or route-specific owner ledger. |

The 2024 Russian AD guideline's 2022 all-age rate is retained as population context only. The 2026 FAS price request was rejected and must not be used as a target price. Neither trial enrollment nor all-age disease prevalence is promoted to eligible Russian patients.

## Integration boundary

PR #34 can attach the result under \`candidate.research_context.auto_finance_intake.scenario_ranges\`. The existing \`auto_route_draft\` remains responsible for the four-route × three-scenario conditional cases; the existing forecast and cash-flow engines remain responsible for calculations. The export allowlist must include the helper when B2 wires it into \`auto_finance.py\`.

## Evidence references

- Ralinepag Phase 3 trial NCT03626688: https://clinicaltrials.gov/study/NCT03626688
- Russian PAH registry, 470 adults and 69.9% receiving PAH-specific therapy (2012–2017): https://pubmed.ncbi.nlm.nih.gov/31090367/
- 2024 Russian pulmonary-hypertension guideline citing 740 newly diagnosed PAH patients in the registry: https://base.garant.ru/410482488/
- Russian PAH/CTEPH registry report (1,105 patients; 727 newly diagnosed; 52 regions): https://pubmed.ncbi.nlm.nih.gov/32626754/
- FAS-approved selexipag 200/800 mcg N60 ceiling, 14 September 2026: https://base.garant.ru/483673643/
- Russian atopic-dermatitis guideline and 2022 all-age prevalence: https://base.garant.ru/410443713/
- LIBERTY AD CAFÉ, NCT02755649, 325 randomized adults, 16-week treatment: https://doi.org/10.1111/bjd.16156
- FAS rejection of the requested dupilumab two-syringe-pack ceiling, 19 October 2026: https://base.garant.ru/483676867/

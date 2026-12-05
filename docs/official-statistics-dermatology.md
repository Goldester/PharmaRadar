# Российская статистика атопического дерматита (L20)

## Adult prevalence and incidence

The State Research Centre of Dermatovenereology and Cosmetology's 2024 article
"Дерматовенерология в Российской Федерации: итоги 2023 г." reports, for the
Russian Federation in 2023, adult (18+) atopic-dermatitis prevalence of 131.4
and first-diagnosis incidence of 41.4 per 100,000 corresponding adult
population. The observations are rates, not absolute patient counts. The
source does not provide the exact adult denominator in persons in Figure 23;
the application must not back-calculate counts from the rounded rate.

Source: https://vestnikdv.ru/jour/article/view/16795/ru_RU
DOI: https://doi.org/10.25208/vdv16795
Locator: Figure 23, printed page 23, row "Российская Федерация".

## Child prevalence and incidence (0–17)

The same 2024 article reports, for the Russian Federation in 2023, atopic
dermatitis prevalence of 1,430.4 and first-diagnosis incidence of 621.0 per
100,000 children aged 0–17 (Figure 22, printed page 22). This aggregate age
band overlaps the separate 0–14 first-diagnosis series below. The observations
must not be added, and 15–17 values must not be inferred by subtraction.

Source: https://vestnikdv.ru/jour/article/view/16795/ru_RU
DOI: https://doi.org/10.25208/vdv16795
Locator: Figure 22, printed page 22, row "Российская Федерация".

## 2024 pediatric age bands: secondary guideline extraction

The pediatric clinical recommendation's epidemiology section reports 2024
Federal Statistical Observation rates:
- age 0–14: prevalence 1,464.9 per 100,000;
- age 15–17: prevalence 1,129.0 and first-diagnosis incidence 364.9 per 100,000.

The recommendation cites the Ministry/TSNIIOIZ statistical collections
references 16–19. These three values are marked as secondary transcriptions;
the underlying 15–17 and total-morbidity books are not yet loaded as primary
records in this adapter. No absolute patient counts are inferred.

Source: https://www.pediatr-russia.ru/information/events/program/%D0%90%D1%82%D0%94%20%D0%9A%D0%A0-%D0%B4%D0%B5%D1%82%D0%B8_%D0%B2-%D0%9C%D0%97.pdf#page=10
Locator: section 1.3, printed page 9, references 16–19.

These 0–14 and 15–17 bands are distinct. Do not add them to the overlapping
0–17 aggregate series or convert rates to absolute counts without a dated,
matching age-specific population denominator.

## Child first diagnoses

The Ministry of Health / TSNIIOIZ statistical collection for children aged
0–14 reports first-time atopic-dermatitis diagnoses:

| Year | Persons | Per 100,000 children |
|---|---:|---:|
| 2023 | 169,659 | 669.7 |
| 2024 | 159,860 | 636.3 |

Source: https://mednet.ru/images/materials/statistika/2025/05_%D0%97%D0%B0%D0%B1%D0%BE%D0%BB%D0%B5%D0%B2%D0%B0%D0%B5%D0%BC%D0%BE%D1%81%D1%82%D1%8C%20%D0%B4%D0%B5%D1%82%D1%81%D0%BA%D0%BE%D0%B3%D0%BE%20%D0%BD%D0%B0%D1%81%D0%B5%D0%BB%D0%B5%D0%BD%D0%B8%D1%8F%20%D0%A0%D0%BE%D1%81%D1%81%D0%B8%D0%B8%20%280-14%20%D0%BB%D0%B5%D1%82%29%20%D0%B2%202024%20%D0%B3%D0%BE%D0%B4%D1%83%20.pdf#page=169
Locator: table 5.82, page 169, row "Российская Федерация".

These are incident diagnoses, not prevalent disease stock. They must not be
added to adult observations or interpreted as eligible patients. For 2024 the
published rates use the population denominator as of 01.01.2024; the source
excludes the Donetsk People's Republic, Luhansk People's Republic, Zaporizhzhia
and Kherson regions.

## Contract and limitations

- Exact asserted indication code: L20. No inheritance to L20 subcodes.
- Adult 18+, child 0–17, child 0–14 and adolescent 15–17 are separate
  population scopes; 0–17 overlaps 0–14 and 15–17 and must not be aggregated.
- Adult and pediatric prevalence observations are rates only; no absolute
  prevalent-patient count is asserted.
- The 0–14 table 5.82 absolute counts and rates are first diagnoses, not
  prevalent stock.
- All records are reference-only. eligible_population remains null and the
  records are not financial-model inputs.
- No severity, age-within-adult, prior systemic therapy, contraindication or
  reimbursement filters are quantified. No eligible dupilumab cohort can be
  derived from these facts.

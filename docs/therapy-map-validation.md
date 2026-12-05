# Cross-area therapy-map source validation

Checked: **2026-12-05**. The new, previously untested therapeutic-area case was selected before the source lookups: **G20, Parkinson disease**. Control cases are **E11**, **C34**, and **I27.0**. I27.0 means primary pulmonary hypertension; it is not a synonym for every PAH or pulmonary-hypertension subtype.

## Source inventory from the first source pass

The dates below distinguish guideline edition/publication date from the date the document was found. The discovery date for this pass is 2026-12-05. A metadata match is not a verified recommendation.

### G20 — Parkinson disease (new case)

| Country | Document | Edition / publication date | Treatment scope and search state |
|---|---|---|---|
| Russia | Ministry of Health clinical recommendation, ID 716_2 | 2022 | Official rubricator metadata fallback only; scope also includes secondary parkinsonism and related syndromes, so it is not a G20-only eligible cohort. Current live adapter Рекомендации РФ returned one G20 candidate; its receipt omits an explicit status, so the record remains manual-review metadata and no Russian directive text is counted as verified. [Official entry](https://cr.minzdrav.gov.ru/view-cr/716_2); [developer catalogue](https://minzdrav.clinirec.ru/razrabotchiki/nacionalnoe-obschestvo-po-izucheniyu-bolezni-parkinsona-i/). |
| United States | AAN, *Dopaminergic Therapy for Motor Symptoms in Early Parkinson Disease* | 2021-11-16 | Five paraphrased, source-checked evidence rows: levodopa preferred initial therapy (1b, Level B); dopamine agonist alternative only for selected patients under 60 at higher dyskinesia risk (1c, Level C); avoid dopamine agonists in higher adverse-effect-risk profiles (1d, Level B); immediate-release levodopa preferred at initiation (2a, Level B); MAO-B inhibitors optional for mild motor symptoms (6b, Level C). Early PD motor symptoms only. The AAN history record documents levodopa in the 1993 parameter and dopamine agonists as initial options in 2002; dates for the specific 2021 recommendation wording, IR formulation preference and MAO-B 6b remain unestablished. [AAN guideline](https://www.aan.com/Guidelines/Home/GetGuidelineContent/1048), [PubMed 2021](https://pubmed.ncbi.nlm.nih.gov/34782410/). |
| United States | AAN, *Practice parameter: initiation of treatment for Parkinson's disease* (retired historical guideline) | 2002-01-08 | PubMed abstract only. It states the 1993 AAN parameter considered levodopa the most effective PD drug; in 2002 either levodopa or a dopamine agonist could be used to initiate symptomatic therapy, and selegiline had very mild symptomatic benefit. Historical option evidence only, not current prescribing advice; full-text recommendations were not extracted. [PubMed 2002](https://pubmed.ncbi.nlm.nih.gov/11781398/). |
| Japan | Japanese Society of Neurology, *Parkinson's Disease Clinical Practice Guideline 2018* | 2018 | Official catalogue page found. It lists chapters on L-dopa, dopamine agonists, MAO-B/COMT inhibitors, other medicines, surgery and rehabilitation. The society page prohibits printing/reproduction and limits AI reuse; metadata only, no recommendation extraction. [Official page](https://neurology-jp.org/guidelinem/parkinson_2018.html). |
| China | *Chinese Guidelines for the Treatment of Parkinson's Disease*, fifth edition | 2026-06-08 | Found. The abstract describes stage-specific care, motor/non-motor symptoms, pharmacological and non-pharmacological treatment; individual regimens were not extracted. [DOI](https://doi.org/10.3760/cma.j.cn113694-20260101-00001). |

### K50 — Crohn disease (additional held-out case)

The PR27 live matrix added K50 as a second unfamiliar therapeutic-area case. The US runtime catalogue now includes these two official metadata fallbacks; neither creates a recommendation row until clinical and rights review is complete.

| Country | Document | Edition / publication date | Treatment scope and search state |
|---|---|---|---|
| United States | ACG, *Clinical Guideline: Management of Crohn's Disease in Adults* | 2025; catalogue updated June 2025 | Official 2025 highlights metadata found. Adult suspected, newly diagnosed or established Crohn disease, including luminal, fistulizing and stricturing phenotypes. Metadata only in this fallback; no treatment statements extracted. [ACG catalogue](https://gi.org/guidelines/); [2025 highlights](https://gi.org/wp-content/uploads/2018/04/ACG_CrohnsHighight2025.pdf). |
| United States | AGA, *Pharmacological Management of Moderate-to-Severe Crohn's Disease* | Published 2025-11-20; living guideline reviewed 2026-03 | Official page metadata found. Adult outpatients with moderate-to-severely active Crohn disease only; the March 2026 panel review issued no new or amended recommendations. Not a default source for paediatric or mild disease. Metadata only in this fallback; no treatment statements extracted. [AGA guideline](https://gastro.org/clinical-guidance/pharmacological-management-of-moderate-to-severe-crohns-disease/). |

### E11 — type 2 diabetes (control)

| Country | Document | Edition / publication date | Treatment scope and search state |
|---|---|---|---|
| Russia | Ministry of Health, *Type 2 diabetes in adults*, ID 290_2 | 2022 | Official rubricator metadata fallback only; adult E11.2–E11.9 scope, not every possible parent-category case. Current Рекомендации РФ receipt returned eight E11 candidate documents (three catalogue checks) without an explicit status; candidates remain manual-review, not verified recommendations. [Official rubricator](https://cr.minzdrav.gov.ru/view-cr/290_2). |
| United States | ADA, *Standards of Care in Diabetes—2026*, pharmacologic approaches | 2026 | Official chapter metadata fallback found. Therapy selection depends on cardiovascular/renal comorbidity and glycaemic status; this pass did not extract drug-by-line recommendations. The live dynamic app search returned 84 documents and 32 label records but zero reviewed guideline recommendations. [ADA chapter](https://diabetesjournals.org/care/article/49/Supplement_1/S183/163934). |
| Japan | Japan Diabetes Society consensus algorithm for pharmacotherapy in type 2 diabetes, second edition | 2024-09 | Found at metadata/abstract level. Abstract notes updates for safety, fatty-liver comorbidity and tirzepatide; exact treatment placement needs source review. [DOI](https://doi.org/10.1111/jdi.14202). |
| China | *Guideline for the Prevention and Treatment of Diabetes Mellitus in China*, 2024 edition | 2024 edition; exact publication date not established in the retrieved record | Found at metadata level. The indexed record identifies a 20-chapter guideline including type 2 diabetes and pharmacological treatment. [Sinomed record](https://www.sinomed.ac.cn/article.do?ui=2025169706). |

### C34 — bronchus/lung malignancy (control)

| Country | Document | Edition / publication date | Treatment scope and search state |
|---|---|---|---|
| Russia | Ministry of Health, *Malignant neoplasm of bronchus and lung*, ID 30_5 | 2025 | Official rubricator metadata fallback only for C34. Stage, histology, molecular markers and treatment line still need matching; current Рекомендации РФ receipt returned five C34 candidate documents (two catalogue checks) without an explicit status; candidates remain manual-review, not verified recommendations. [Official preview](https://cr.minzdrav.gov.ru/preview-cr/30_5). |
| United States | ASCO Living Guideline, *Therapy for Stage IV NSCLC With Driver Alterations*, version 2026.3.4 | 2026-10-29 | Official metadata fallback found; only stage IV NSCLC with driver alterations. It is not a complete C34 treatment map. Dynamic US discovery returned no matched document in the live app run. [ASCO thoracic guidelines](https://www.asco.org/thoracic-cancer-guidelines). |
| Japan | Japanese Lung Cancer Society, *Lung Cancer Clinical Practice Guidelines* | 2026 web edition | Official catalogue lists the 2026 edition and 2025/2024 archives. Histology, stage, biomarkers and line must be resolved before a regimen is applicable. [Official catalogue](https://www.haigan.gr.jp/publication/guideline/examination/). |
| China | Oncology Society of Chinese Medical Association, *Guideline for Clinical Diagnosis and Treatment of Lung Cancer* | 2026-09-23 | Found. Abstract reports updated perioperative/stage III treatment and molecularly stratified EGFR, ALK, KRAS G12C, HER2 and MET strategies. Regimens require full-text and patient-stratum review. [DOI](https://doi.org/10.3760/cma.j.cn112152-20260511-00228). |

### I27.0 — primary pulmonary hypertension (control)

| Country | Document | Edition / publication date | Treatment scope and search state |
|---|---|---|---|
| Russia | Ministry of Health, *Pulmonary hypertension, including chronic thromboembolic pulmonary hypertension*, ID 159_2 | 2024 | Official rubricator metadata fallback only; broad PH/CTEPH scope, not an I27.0-only or group-1-PAH recommendation set. Current Рекомендации РФ receipt returned three I27.0 candidate documents (three catalogue checks) without an explicit status; candidates remain manual-review, not verified recommendations. [Official rubricator](https://cr.minzdrav.gov.ru/view-cr/159_2). |
| United States | CHEST, *Therapy for Pulmonary Arterial Hypertension in Adults: Update of the CHEST Guideline and Expert Panel Report* | 2019 | Official PubMed metadata fallback found; adult group-1 PAH scope only. Dynamic US discovery returned no matched document in the live app run. [PubMed](https://pubmed.ncbi.nlm.nih.gov/30660783/). |
| Japan | JCS/JPCPHS, *2025 Guideline on Pulmonary Hypertension and Pulmonary Embolism/Deep Vein Thrombosis* | 2025 edition; published 2026-09-25 | Found. Broad PH/PE/DVT scope, not I27.0-only. The full-text page is CC BY-NC-ND 4.0; metadata only. [J-STAGE](https://www.jstage.jst.go.jp/article/circj/90/10/90_CJ-25-1144/_article). |
| China | *Chinese Guidelines for the Diagnosis and Treatment of Pulmonary Hypertension* | 2021-01-05 | Found; general PH source includes PAH, but the haemodynamic/WHO-group subtype must be checked. [DOI](https://doi.org/10.3760/cma.j.cn112137-20201008-02778). |
| China | CTEPH diagnosis and treatment guideline | 2024-06-25 | Found as a related document only; CTEPH is not interchangeable with primary/idiopathic PAH. [DOI](https://doi.org/10.3760/cma.j.cn112137-20240116-00117). |
| China | Adult congenital-heart-disease-associated PAH guideline | 2026-01-24 | Found as a related subtype only; do not project it to all PAH. [DOI](https://doi.org/10.3760/cma.j.cn112148-20251003-00690). |

## First-inclusion dates and document dates

- Edition and publication date are separate fields. A year-only edition is not a publication day.
- Checked/discovery date is 2026-12-05 and is not the document publication date.
- **Levodopa:** first documented in the AAN Parkinson treatment-parameter history in **1993** (year precision). The 2002 PubMed abstract explicitly says the 1993 AAN parameter considered levodopa the most effective PD drug. This dates historical drug inclusion, not the 2021 wording that preferentially recommends levodopa for early motor symptoms.
- **Dopamine agonists:** first documented as an option for initiating symptomatic therapy in the AAN 2002 practice parameter, published **2002-01-08**. This supports the positive initial-option row (1c) only. It does **not** date the negative high-adverse-effect-risk recommendation (1d), whose first-inclusion date remains null. The 2021 age/risk restrictions must not be backdated to 2002.
- The 2002 abstract also mentions sustained-release versus immediate-release levodopa and selegiline's mild symptomatic benefit, but it does not establish the first inclusion of the specific 2021 immediate-release recommendation (2a) or MAO-B recommendation (6b). Those remain null.
- The historical source is a PubMed abstract for a retired guideline, not a full-text extraction. Its scope is explicitly recorded in `timing.basis` and `timing.scope`; a document's publication date is not automatically the first-inclusion date.
- Metadata-only JP/CN documents are returned with needs_manual_review; they must not create recommendations rows.

## Numeric evidence and finance handoff

The therapy-map response contract keeps the following separate:

- countries.documents, recommendations, guideline_evidence, guideline_candidates, and discovery.sources;
- recommendations.guideline_mention, registration_evidence, market_availability, and market_signals;
- population_context.literature, reference_observations, and official_statistics;
- the molecule dossier's cohort_estimate fields: protocol criteria/source, denominator observations, geography, period, unit, status, limitations, usable_in_financial_model;
- price anchors with price/value, currency, unit, pack, date/period, source, locator and reason.

Do not turn disease prevalence, an ICD group total, or clinical-trial enrolment into an eligible treatment cohort. Do not mix adult and paediatric populations, different disease stages, lines of therapy, periods or geographic coverage.

Current Russian seed example for E11: **5,366,995 registered T2D patients**, unit persons, geography Russia across 89 regions, source date 2026-01-01, status benchmark. The source record explicitly excludes undiagnosed patients and is **not** a clinically eligible cohort or finance-ready denominator; the seed marks network status as not checked at runtime. The rate record is 3,569 per 100,000 and has the same scope limitation.

Specific denominator gaps for this first pass:
- G20: no exact Russian Parkinson disease denominator in the checked seed; neurological group totals are not a Parkinson-specific cohort.
- C34: no stage/histology/biomarker/line-matched Russian eligible population was established here.
- I27.0: no exact primary-PAH denominator was established; broader PH/CTEPH statistics are not interchangeable.
- E11: the registry observation is a national registered total, not a treated/eligible cohort; need age, complications, renal/cardiovascular profile, therapy line and access filters before financial use.

Foreign prices are not inferred from guidelines. For every price passed to finance, retain price type (list, tender, reimbursement, ex-factory, etc.), currency, date, pack/strength, geography, source, comparison basis and limitation. If those fields are absent, the price remains a gap rather than a normalized comparable value.

## Live adapter acceptance

G20 (Parkinson disease) was selected as the new therapeutic-area case before the first live run; E11, C34 and I27.0 were controls. The therapy-only live matrix resolves all four codes. Current Рекомендации РФ receipts returned candidates for all four (E11 checked 3/matched 8; C34 2/5; I27.0 3/3; G20 1/1), but the receipts omit an explicit status. Those candidates therefore remain manual-review records, not verified recommendation rows. An earlier Mendeley request returned ValueError; that historical failure does not mean the current Russian adapter returned no candidates. Official rubricator fallbacks are separately marked found_metadata_only. US dynamic discovery found four G20 documents, mainly physiotherapy, and missed the AAN dopaminergic guideline; the source-checked AAN fallback supplies five early-PD evidence rows. US E11/C34/I27.0 and K50 records are metadata-only fallbacks; JP/CN publisher metadata is preserved without extracting restricted text.

tools/accept_therapy_map_cases.py runs G20 plus E11/C34/I27.0 in a clean profile. PR27 adds K50, English disease-name resolution and an intentionally ambiguous diagnosis to the extended held-out map matrix. The independent tools/accept_commercial_inn_cases.py workflow checks levodopa, macitentan, canakinumab and ralinepag with a 180-second bound per INN; timeout and partial literature/dossier failures remain explicit. It reports identity, registration, access, cohort criteria, denominator observations, units, geography, period, price anchors and limitations.

A successful job means the app completed the search and returned a resolution. It does not mean every country supplied a usable recommendation or finance-ready cohort; source_unavailable, not_found_in_checked_search, needs_manual_review and missing numeric fields remain explicit outcomes.

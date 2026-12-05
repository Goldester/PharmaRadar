# Finance demo profile

The financial demonstration is available only through the isolated demo profile. It uses the existing finance operation and route-comparison engine; it does not introduce a separate calculation path.

## Open the demo

From an exported workspace:

- macOS/Linux: \`sh start.sh --demo\`
- Windows: \`Windows.cmd --demo\`

From a standalone archive:

- macOS/Linux: \`./PharmaRadar --demo\`
- Windows: \`PharmaRadar.exe --demo\`

The launcher creates or validates the separate \`PharmaRadar-Demo\` home. It uses the existing \`cohort_evidence.import_demo_profile\` importer and the single \`.pharmaradar-demo-profile\` marker. The working \`PHARMARADAR_HOME\` is never used as the demo write target. Set \`PHARMARADAR_DEMO_HOME\` only when a test needs a temporary demo directory.

The demo includes a dated synthetic ranking snapshot (2026-12-05), US L20/E11 locators imported through the existing library ingestion path, a synthetic Retatrutide/obesity cohort and registry-cache fixture, and the financial example loaded by the existing **Загрузить пример** button through \`finance / demo-package\`. It does not use a URL flag to enable approvals or a hand-copied JSON file.

All values, reviewers, source locators, cohort definitions, route feasibility statements and approval records are synthetic. The identity shown is **Retatrutide / obesity**, paired with placeholder \`NCT99999999\` in a synthetic-only ClinicalTrials API cache. The finance package uses the reserved \`example.org\` domain and is explicitly marked \`synthetic_demo\`; no real trial record or protocol text is represented. The placeholder is not evidence that a corresponding registered trial exists. The L20/E11 locators use \`example.invalid\` and remain \`needs_manual_review\`; no guideline text or recommendation is redistributed. Demo approvals are marked \`demo_profile: true\`, labelled **DEMO ONLY**, and rejected by the normal calculation path. They must never be copied into a working dossier.

The first run of \`start.sh\` may need internet to install Python dependencies. After dependency warmup, the demo scenario replays its packaged ranking, therapy locators, cohort and registry fixtures locally without network access.

## Expected base-case checks

All amounts are RUB. The demo uses an explicit 0% discount-rate assumption to make the arithmetic transparent; this is not a recommended company hurdle rate.

| Route | Pessimistic NPV · Izvarino | Base NPV · Izvarino | Optimistic NPV · Izvarino | Partner NPV (pessimistic / base / optimistic) |
|---|---:|---:|---:|---:|
| Development | 1,870,000 | 2,370,000 | 2,870,000 | Not modelled |
| Licensing | 1,550,000 | 2,050,000 | 2,550,000 | Not modelled |
| Localization | 1,880,000 | **2,370,000** | 2,860,000 | 37,000 / **45,000** / 53,000 |
| Rights acquisition | -100,000 | **400,000** | 900,000 | Not modelled |
| No-project baseline | 0 | **0** | 0 | Not modelled |

Localization includes a 30,000 technology-transfer payment, contract-manufacturing fees of 40,000 / 50,000 / 60,000, partner CAPEX of 25,000, production cost of 8,000 / 10,000 / 12,000 and two paired internal transfers. Rights acquisition includes a 1,700,000 upfront payment and a 400,000 milestone payment. The Retatrutide / obesity placeholder uses the chronic patient-month forecast (12-month duration, zero discontinuation) with a synthetic net-price coefficient calibrated only to the 2,000,000 / 2,500,000 / 3,000,000 RUB scenario revenue inputs before route costs. These are arithmetic fixtures, not a dosing recommendation, observed price or real forecast.

The dossier cohort revenue contract is a separate preliminary calculation. It is labelled as revenue rather than NPV and is not passed into the financial engine as an approved cash flow. The finance package independently supplies 12 signed cases (three scenarios × four routes) to the existing calculation engine.

## Acceptance checks

From the clean export:

\`\`\`sh
python -m unittest discover -s workspace_tests
python tools/package_workspace.py ../desktop
\`\`\`

The packaged-app smoke checks the profile marker, isolated home, ranking date, L20 map row, offline Retatrutide/obesity dossier, a second molecule with a partial result, four routes, three scenarios, the difference between revenue and NPV, XLSX, approval-digest rejection after tampering, ordinary-profile isolation and absence of outbound network calls. The Linux Playwright test separately follows the user interface from the radar to XLSX on the extracted standalone archive.

To reset the demo, remove only the separate \`PharmaRadar-Demo\` directory. Do not remove the ordinary working profile. A nonempty demo directory without the valid profile marker is not overwritten automatically.

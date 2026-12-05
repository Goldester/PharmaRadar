# Finance demo profile

The financial demonstration is launched only through the isolated demo profile.

## Open the demo

From an exported workspace:

- macOS/Linux: \`sh start.sh --demo\`
- Windows: \`Windows.cmd --demo\`

From a standalone archive:

- macOS/Linux: \`./PharmaRadar --demo\`
- Windows: \`PharmaRadar.exe --demo\`

The launcher creates or validates the separate \`PharmaRadar-Demo\` home using the existing \`cohort_evidence.import_demo_profile\` importer and the single \`.pharmaradar-demo-profile\` marker. It installs the dated synthetic ranking package, imports synthetic L20/E11 locators through the existing library ingestion path, and replays the synthetic Retatrutide/obesity registry fixture from the local cache. The finance sample is served by the existing \`finance / demo-package\` operation.

All values, reviewers, source locators, cohort definitions, route feasibility statements and approval records are synthetic. The identity shown is **Retatrutide / obesity**, paired with placeholder \`NCT99999999\` in a synthetic-only ClinicalTrials API cache. The placeholder is not evidence that a corresponding registered trial exists. No real trial record, protocol text, guideline text, patient data, epidemiology or price observation is distributed. Demo approvals are marked \`demo_profile: true\`, labelled **DEMO ONLY**, and rejected by the normal calculation path. Never copy them into a working dossier.

The ordinary \`PHARMARADAR_HOME\` is never used as the demo write target. Set \`PHARMARADAR_DEMO_HOME\` only when a test needs a temporary demo directory. To reset, remove only that separate demo directory.

## Expected base-case checks

All amounts are RUB. The finance fixture uses an explicit 0% discount-rate assumption to make arithmetic transparent; this is not a recommended company hurdle rate.

| Route | Pessimistic NPV · Izvarino | Base NPV · Izvarino | Optimistic NPV · Izvarino | Partner NPV (pessimistic / base / optimistic) |
|---|---:|---:|---:|---:|
| Development | 1,870,000 | 2,370,000 | 2,870,000 | Not modelled |
| Licensing | 1,550,000 | 2,050,000 | 2,550,000 | Not modelled |
| Localization | 1,880,000 | **2,370,000** | 2,860,000 | 37,000 / **45,000** / 53,000 |
| Rights acquisition | -100,000 | **400,000** | 900,000 | Not modelled |
| No-project baseline | 0 | **0** | 0 | Not modelled |

The three scenario revenue inputs are 2,000,000 / 2,500,000 / 3,000,000 RUB before route costs. They are scenario revenue, not NPV. The dossier's cohort revenue contract is a separate preliminary calculation and is not passed into the financial engine as an approved cash flow.

## Acceptance checks

From the clean export:

\`\`\`sh
python -m unittest discover -s workspace_tests
python tools/package_workspace.py ../desktop
\`\`\`

The packaged-app smoke checks the profile marker, isolated home, ranking date, L20 map row, offline Retatrutide/obesity dossier, a second molecule with a partial result, four routes, three scenarios, the difference between revenue and NPV, XLSX, approval-digest rejection after tampering, ordinary-profile isolation and absence of outbound network calls after dependency warmup. The Linux Playwright test separately follows the user interface from the radar to XLSX on the extracted standalone archive.

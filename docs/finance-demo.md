# Finance demo profile

The financial demonstration is deliberately isolated from working approvals.

## Open the demo

Use the isolated demo profile marker from the data/demo-profile importer (PR #5). Do not enable the demo with a URL query parameter or in the working profile.

1. In a fresh directory, import the synthetic demo evidence: `python tools/import_demo_evidence.py --home ./.pharmaradar-demo`.
2. Start a separate application process against that home: `PHARMARADAR_HOME=./.pharmaradar-demo python -m pharmaradar`.
3. Confirm `GET /api/v1/status` returns `demo_profile: true`. The server checks the same `.pharmaradar-demo-profile` marker; a request flag alone cannot enable test approvals.
4. Open **Коммерческий анализ → Проверка и расчёт**. The **Загрузить пример** button appears only in this isolated profile.
5. Press **Загрузить пример**. The server returns a complete JSON route-comparison package with 12 independently digested cases (three scenarios × four routes).
6. Press **Проверить и рассчитать**. The ordinary `build_route_comparison`, `build_scenarios`, `build_dossier` and `cashflow_engine.calculate` pipeline performs the calculations.

All values, reviewers, source locators, cohort definitions, route feasibility statements and approval records are synthetic. The identity shown is **Retatrutide / obesity**, paired with placeholder `NCT99999999` in a synthetic-only ClinicalTrials API cache. Its source link uses the reserved `example.org` domain and is explicitly marked `synthetic_demo`; no real trial record or protocol text is represented. The placeholder is not evidence that a corresponding registered trial exists. Demo approval records are marked `demo_profile: true`, labelled **DEMO ONLY**, and rejected by the normal calculation path. They must never be copied into a working dossier.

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

## Checks for the build agent

From a clean checkout on the finance branch:

```sh
python -m unittest workspace_tests.test_finance_demo workspace_tests.test_commercial_export
python -m unittest discover -s workspace_tests
cd web
npm ci
npm run build
npm run e2e
cd ..
python tools/export_workspace.py ../pharmaradar-finance-candidate
cd ../pharmaradar-finance-candidate
python -m unittest discover -s workspace_tests
```

The clean export is the distribution candidate: `tools/export_workspace.py` copies `radar/commercial/demo_finance.py`, the tests, docs and freshly built `web/dist` into `pharmaradar/static`. Package and smoke-test only from that clean export; never build a desktop bundle from the private research checkout.

Launch the app with `PHARMARADAR_HOME=./.pharmaradar-demo`, open **Коммерческий анализ → Проверка и расчёт**, load the sample and verify the Retatrutide / obesity placeholder identity, four-route matrix, all 12 cases, separate owner NPVs, both visible demo review gates, the two base control values above, and the XLSX download. Then launch the ordinary working profile and verify the same demo package is rejected.

After the frontend build, sync the generated `pharmaradar/static` assets using the repository's normal packaging/build workflow. Do not copy any personal profile, cache, database, JSON input or exported workbook into the distribution archive.

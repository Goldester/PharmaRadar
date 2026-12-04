# Agent B — card and acceptance (RC3)

Base: 61302632c9a8382a1c9d62ddb8bf2d13808d2055. Draft PR #3. RC2 reviewed at 8709b07aa1c1277e0da95582cdc6a701e3254eb1; Desktop PR18 head 90a05ded26652ea8571d8da62a97c87a93d98cc2.

## Implemented

- Shared preliminary card projection and XLSX: six stages, grouped scenarios, distinct comparator positioning, cohort ranges without an invented midpoint, historical programme-specific funnels, evidence status/date/links and decision conditions. Unknown is not zero. Preliminary values are never copied into approved finance.
- Actual GRLS snapshot status is distinct from exact match/absence in checked snapshot. Not installed and unavailable are not negative registration evidence; access list inclusion is not funded share.
- Excel uses literal strings and a numbered overflow sheet for long text. Batch workbook retains ranking provenance.
- Two explicit human review forms use the existing server digests. Reapproving identity clears commercial approval; stale identity rejects the second gate. Existing finance validation remains authoritative.
- Ranking Top-N (1–100) selects all matching ranks, checks the dated model and retains independent item outcomes. Explicit external-source consent, default offline. Individual JSON/card/XLSX; review package for selected indication.
- Fresh Vite bundle tracked in pharmaradar/static, no Node required for ordinary launch. Original stale bundle replaced in commit 8208c5b63d8bee014328f48ab13a4d4bc0f66197.

## Actual acceptance on 4 December 2026

CI run 47247804039, tracked-zip job 144756267695, checked out exactly 8208c5b63d8bee014328f48ab13a4d4bc0f66197. All three jobs completed successfully. Fresh npm ci/build matched all four tracked static files byte-for-byte. Exact git archive unpacked, sh start.sh launched on clean Python 3.12 profile; no web/dist fallback. Playwright 5/5 passed (11.2 s). Both successful Top-3 entries survived the synthetic failure; multi-indication switching, full downloaded XLSX parity, explicit review/stale digest rejection and ordinary launch passed. The previous export-only run 47246915464 also passed 5/5.

Artifact: https://github.com/Goldester/PharmaRadar/actions/runs/47247804039/artifacts/15798665136
Inner ZIP SHA256: c2e9b5b6214cb5e1b077c3eb825e00d13ad19542924996625945d60ce31046dd.
Downloaded artifact digest and inner ZIP receipt verified locally. All four static hashes verified. Extracted exact ZIP: 17/17 B Python tests passed locally under Python 3.13 (supplemental, not supported release runtime). Earlier export full workspace suite: 47 passed, 13 skipped (optional numerical dependencies). No Windows/macOS execution in this B acceptance.

### Live requests on the same ordinary README process

Only Russian INN submitted, live=true; no NCT or indication preselected. Raw external replies remained in the ephemeral profile. Both jobs done, preliminary_not_approved, API workbook compared to card JSON with complete parity, 201 rows each. Not a real financial forecast.

| Input | Job | Identity | Indications / anchor |
|---|---|---|---|
| ралинепаг | 475c098f74024eddad1b989a3cfc0b7a | unresolved, search term ralinepag | PAH; Pulmonary Hypertension; Hypertension, Pulmonary — all NCT03626688 |
| дупилумаб | c8d8d8b84ffe4355be60bca210330b77 | unique_source_candidate, DUPILUMAB / REGN-668 / REGN668 / SAR-231893 / SAR231893 | Atopic Dermatitis NCT02755649; Asthma NCT06191315; Bullous Pemphigoid NCT05649579 |

All six indication rows: actual funnel partial; first blocked stage eligible, missing eligible_patients. All six actual values null, all three scenarios insufficient_evidence. Access status not_installed. No zero substituted for unknown. Shared NCT labels are not independent markets and must not be summed. Identity unresolved is a separate review blocker even when a search hint yields protocols. Registry candidate is not human approval. No source response licenses or snapshots redistributed. Raw XLSX files are not stored in CI artifacts.

### Exact handoff to PR #1 and PR #2

- PR #2: reproduce identity with query ралинепаг and clean profile, compare resolve_molecule return search terms / status / matched candidate/source coverage. Three strings for NCT03626688 need cohort-aware alias grouping or explicit distinct-scope justification; do not deduplicate solely by NCT. PR #2 also owns indication-specific applicability and population inputs to build_potential / build_indication_funnel, not approval of guessed values.
- PR #1: on clean profile, access index not_installed. The source adapter must provide a dated exact RU registration/access result and cohort evidence or explicit absence/unavailability. For both INNs provide evidence for eligible_patients by indication and cohort, not general prevalence, and applicable population period/denominator. RC3 bundle consumes imported published_cohorts/cohort_input. Do not invent access fraction, current treated counts or manufacturer net price.
- PR #3: display and export are verified with real result, further usability work is distinct from proving source data or financial validity.

### Financial assumptions: original RC3 gap

candidate.review_decisions kind/selected evidence/reviewed assumptions; patient_forecast inputs base year/horizon, existing/new eligible, access/share and profiles, dose, duration/discontinuation, net price, costs/royalties; integration currency, treatment unit, price basis, launch event; cashflow_model cash flows, routes, owner, events, probabilities, tax, discount rate and money basis; cashflow_coverage for both perspectives. The two review forms did not originally edit or populate these. The structured editor described below closes the ordinary scalar-input path.

## Reproduce

From repository root with Node 24 and Python 3.12:
```sh
cd web
npm ci
npm run build
npx playwright install --with-deps chromium
cd ..
python tools/b_acceptance_zip.py ../b-acceptance --tracked
```
Use --live only with explicit network consent. Live acceptance can also be run against an ordinary local server using python tools/b_live_acceptance.py http://127.0.0.1:PORT ../live-report --live. Reports stay local. The exact ZIP requires committed static assets equal to the build. The previous temporary static-publication job has been removed from the branch workflow; subsequent PR runs have contents:read only and fail on stale assets. Manual dispatch may opt into live sources (default false). No repeated automatic live queries on PR synchronization.

Remaining: merge coordination with A; full integration with PR #1 and #2 on their accepted SHAs; seeded-profile retest with dated actual authorized source inputs; real batch and durable resume; broader platform regression. The successful ZIP is a tested RC3 candidate, not approval of a market forecast or release merge.


## Structured financial input editor — 4 December 2026

The editor now covers scalar demand/forecast evidence, explicit publication review, separate units/currency/price basis, routes, tax and discount for both owners, economic coverage, events/probabilities and individually owned cash flows including internal transfers. It edits the existing packet; no new finance engine or invented market defaults. Applying an edit preserves the clinical identity bundle and clears commercial approval. Unapplied edits disable confirmation/calculation/download of the old packet. An old calculation is hidden when its submitted packet differs from the current one. Changing a literature candidate clears the previous source attestations. RC3's evidence-object input contract does not yet accept annual profile arrays; no automatic conversion. Advanced JSON import/export remains available.

CI [47250611662](https://github.com/Goldester/PharmaRadar/actions/runs/47250611662) built and launched but failed the sixth browser test on exact accessible select name; prior five passed. Explicit accessible labels corrected. CI [47251921041](https://github.com/Goldester/PharmaRadar/actions/runs/47251921041), export source 7648341414ba974b28bcbcb107fe32312d1fedec: clean README launch, eight Playwright tests passed (19.3 s). New tests cover dirty state, preserving identity/evidence, zero versus missing, source candidate change, complete synthetic form entry from an uploaded pending packet, two genuine approval API calls, real finance engine and rejection after a price change. Synthetic year-2027/28/29 revenues 7800/6600/0 RUB; the matching real HTTP regression expects NPV 12445.454545454544 RUB and manufacturing partner not_modelled. No financial market conclusions.

Downloaded export artifact [15802357137](https://github.com/Goldester/PharmaRadar/actions/runs/47251921041/artifacts/15802357137); inner ZIP SHA256 c77b6cc42ac986e2ef308e6bff8128dc279ba9d917925cd7c7296fbabb6ccd3b. On extracted full candidate tree, supplemental Python 3.13 B suite 18/18 passed; real HTTP test covers rejection before both approvals, success, stale commercial digest, reapproval and rejection of access fraction 2. The new test file matches Git blob ac47a3b1c04db1332721d22f4a09eeab80b686a5. Local Chromium navigation blocked by environment policy; browser evidence comes from CI on supported Python 3.12/Node 24.

Static commit c84dfede09ffce658eebb496823f29f53cc11bc0: all four tracked static Git blobs match the verified export (JS 92be5c26f223eb1767a4fd91245c58d2c2914591). Exact git archive verification (job 144770765190) completed successfully on c84dfede09ffce658eebb496823f29f53cc11bc0: fresh build equals all four tracked static files, clean README launch passed, Playwright 8/8 passed (20.1 s). [Tracked ZIP artifact 15802477464](https://github.com/Goldester/PharmaRadar/actions/runs/47251921041/artifacts/15802477464), inner SHA256 5e5597f9baa8c2c521880e37c80e8fbb42ee1c3f13481ec531edff0480c4aab8. Downloaded outer and inner hashes and receipt verified; archive_mode tracked_git_archive, tracked_static_matches_build true. Temporary static-publish job retired again at bcf9218a264289cf7fb1edd9305c92816f68c9c7; ordinary CI read-only. No repeat live data collection in this cycle. PR #1 and #2 integration and source-backed commercial forecast remain separate outstanding gates.


## Three-stream integration preflight — pinned 4 December 2026

Agreed base 61302632c9a8382a1c9d62ddb8bf2d13808d2055. Inspected PR1 1e90795662060f1e8bfea3fe1e9cded274e9052f and PR2 78ce29e73aceacd82d85cdc4269c4e6462bab627. These are pinned producer snapshots, not moving branch names or a merged application. The read-only CI uses git merge-tree and separate detached worktrees; no shared refs modified.

Actual merge-tree results in [47253917719](https://github.com/Goldester/PharmaRadar/actions/runs/47253917719):
- PR1+PR2: content conflicts in pharmaradar/commerce.py and radar/commercial/cohort_estimate.py.
- PR1+PR3: export_workspace.py, static/index.html and compiled JS rename/delete conflict (old index-DhHGOb8W.js / PR1 index-DOP8KxYD.js).
- PR2+PR3: clean textual merge only; does not prove semantic compatibility or full integration.

Integration handoff to A: reconcile source collection and commercial caller in commerce.py (preserve PR1 ru_source_bundle, local reference/official-statistics coverage and cohort search, plus PR2 identity, market evidence and review operation). Reconcile cohort_estimate.py with both reference-only contexts and normalized historical/scoped calculations; keep them separate. Union module/tool/test export allowlists, retain existing API review and card/batch routes, keep both React source changes and rebuild one Vite bundle after integration; never concatenate/minify-merge generated JS. Re-run full workspace and upstream suites in addition to B acceptance. No merge requested.

B projection now recognizes optional ru_source_bundle (dated registration statuses and all supported access programs), scoped_market_funnel fixed-exposure rows with independent native units and explicit cohort/indication/NCT checks, conditional regimen/pack exposure, foreign-price reference only, reference/official statistics and publication candidates. RC3 legacy funnel remains distinct; no sums, no substitution of reference prices for net or registered population for eligible patients. Comparator suppression retains original stage paths; reason objects converted to literal text for XLSX.

[47253917719](https://github.com/Goldester/PharmaRadar/actions/runs/47253917719) and corrected [47254439947](https://github.com/Goldester/PharmaRadar/actions/runs/47254439947): actual isolated pinned producer probes succeeded. PR1 real collect -> found / not_found_in_checked_snapshot / unavailable access, actual funnel remains unknown. PR2 actual regimen and scoped funnel -> 100 eligible, 50 accessible, 10 exposure equivalents, 500 mg, 50 pack equivalents; revenue unknown with ceiling, 4000 synthetic RUB only for explicit manufacturer net; foreign 10000 reference separate; exact card/XLSX parity. No real market evidence in probes. Synthetic contract tests are not a three-way merged E2E test.

Supported-runtime ZIP test runner now requires B Python regression before Playwright. Initial check exposed Starlette TestClient's missing httpx2 on ordinary installation; test-only stdlib loopback HTTP + Uvicorn replaces TestClient, no application dependency added. Local matched source blobs (projection 82bc5da2, test projection 1ca5010a, client ec0bd86f, test card API 9c5bf8a4, finance API f9999562) 20/20 passed on supplemental Python 3.13. [47254270802](https://github.com/Goldester/PharmaRadar/actions/runs/47254270802) ZIP job on e2fb3d1d1a34e6f0a6be8499e9dc82dfc646ba89: exact archive clean README launch, 20/20 Python tests and 8/8 Playwright on Python 3.12. Its isolated probe failed import radar after canonical indication guard; fixed in f8103b6, next isolated probe passed. Later projection refines numeric official statistics with native units and observation year; final CI of latest HEAD is separate. No new live queries or approved source data. All workflows contents:read.

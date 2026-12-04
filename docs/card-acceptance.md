# Agent B — card and acceptance (RC3)

Base RC3: 61302632c9a8382a1c9d62ddb8bf2d13808d2055. RC2 reviewed at 8709b07aa1c1277e0da95582cdc6a701e3254eb1; Desktop PR18 head 90a05ded26652ea8571d8da62a97c87a93d98cc2.

## Implemented

- Common card projection and XLSX, six stages, scenario groups, distinct comparator positioning, cohort ranges without invented midpoint, historical programme-specific funnels, source status/date/links, and decision/next action/change conditions.
- Actual RC3 GRLS snapshot_parsed is distinguished from exact match / absence in checked snapshot; original source status is retained. Not installed and unavailable are not negative registration evidence. Access inclusion is not funded share. No preliminary value is copied into approved finance.
- XLSX uses literal strings, a separate numbered overflow sheet for fields beyond Excel's UTF-16 cell limit, and ranking provenance for batch items. Do not interpret a reference to the overflow sheet as a missing value.
- Two review forms record explicit human decisions via POST /api/v1/review-approval: reviewer, date, rationale, identity evidence locator and three checks; then commercial assumptions confirmation. Actual existing backend digest functions are called, redoing identity clears commercial approval, stale identity rejects the second gate. Existing finance validation stays authoritative. Recording a review is not successful finance validation.
- One-click ranking Top-N via POST /api/v1/commercial-batch. Server selects all matching ranks <= N (1–100), not just one page, and checks score date/model hash. One queued job processes individual stable IDs, retains each status/error/result and ranking provenance; failures do not discard other results. Explicit external-source consent, default offline. Individual JSON, card and XLSX available; the selected indication can prepare the normal review package. Ranking scores are not finance probabilities.

## Verified locally

16/16 Python tests passed in an isolated extracted-route harness: eight card/XLSX tests, three review tests, three batch tests and two HTTP tests. The HTTP tests exercised real FastAPI request/response handling, a copied RC3 queue/catalog and the exact new card/batch modules against synthetic collection; the full app bootstrap and source adapters were not used. The test module and new business modules matched remote Git blob hashes. Tested card projection, review approval and batch modules and test files were copied from connector-visible code and matched to remote Git blob hashes. Local harness used the exact digest functions extracted from RC3 dossier.py and the Cancelled class, not a full RC3 import. No live clinical/regulatory calls. Test MNN labels, NCT identifiers, amounts and sources are synthetic. No old restricted indexes copied.

## First outstanding step

A full private-repository checkout and dependency installation are unavailable in the local container. Run the real application suite on a clean branch checkout with Python 3.12 and web dependencies. Rebuild browser assets (do not hand-edit checked-in bundles). No manual Actions dispatched. The HTTP integration tests passed only on the extracted local route harness. The actual complete application, release export and Playwright tests are not run here. A packaging allowlist omission of card_projection, commercial_batch and review_approval was fixed; the export allowlist regression test is added.

Suggested commands from repository root, after installing the supported environment:
- python -m unittest discover -s workspace_tests -p 'test_b_*.py' -v
- cd web && npm ci && npm run build && npm run e2e

## Remaining acceptance

1. Run existing regression suite and the new HTTP/Playwright tests. The new browser tests download XLSX and compare numbers/nulls/zero, units, status, dates, links, paths, contexts, all scenario groups and multiple indications; execute them in the supported environment. Reassemble overflow chunks by row/column/part before parity comparison. The original Playwright smoke test checks card and export link. A new independent fixture-server suite starts the actual app with a temporary SQLite ranking and mocked collector, checks visible row parity for two INNs, multi-indication selection, real XLSX download/readback, Top-3 partial failure and both approval forms. It requires built web/dist and Python test dependencies.
2. Live: enter only ралинепаг, then дупилумаб. Check empty/seeded caches separately; require explicit network consent. Record job ID, resolved name, NCT, indication, source/date/status, deferred indications and first failure. Expected ralinepag candidate CHEMBL3301604 and PAH from old test; dupilumab atopic dermatitis. Do not force anchor or treat errors as absence.
3. Check actual human-readable status, programme cohort/age restrictions, registration dates and source receipts with the current source adapter. Structured context is retained but further field-by-field UX improvements may be required.
4. Run review form UI and verify server rejects incomplete assumptions, pending, one gate only, stale hashes, invalid data. The financial assumptions editor remains JSON; the two confirmation forms are not a complete financial-input form. Existing server financial gates remain unchanged.
5. Run real batch Top 3/5/10 and >50 in a seeded local ranking. Check selected filters, model snapshot, cancellation, incomplete sources and partial failures. Current implementation is capped at 100 and retains completed results in the job queue; retry-failed-only and durable persistence/resume across app restarts are not implemented. A cancelled batch does not publish a complete result.
6. Verify decision action/changes with evidence, not ranking score. No automatic licensing or financial recommendation.

No main changes, no merge. All additions require application build and live acceptance before release.

Focused browser run after building: cd web && npx playwright test tests/b-card-e2e.spec.ts. The suite starts its own localhost fixture server and requires no external source calls. PHARMARADAR_PYTHON may specify the supported Python executable. The current private-repository workspace workflow skips its jobs on pull_request; an authorized manual workflow_dispatch or local checkout is required for full build verification.

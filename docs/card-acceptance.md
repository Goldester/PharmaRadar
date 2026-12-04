# Agent B — card and acceptance (RC3)

Base: 61302632c9a8382a1c9d62ddb8bf2d13808d2055. RC2 reviewed at 8709b07aa1c1277e0da95582cdc6a701e3254eb1; Desktop PR18 head 90a05ded26652ea8571d8da62a97c87a93d98cc2.

## Scope and verified results

- Common projection for preliminary commercial card and XLSX; six stages, scenario groups, registration/access status, explicit unknowns and preliminary next action. Sources, dates, units, paths and contexts retained; no promotion of preliminary values to finance.
- Four Python unit tests ran successfully in a separate local prototype (two synthetic Russian INNs; exact row parity; scope/ambiguity; comparator; formula injection). No live clinical or registration claim follows from synthetic fixtures.
- Browser fixture smoke test added, not executed. Actual application build and live end-to-end acceptance remain pending. Existing static assets not rebuilt.
- Local container cannot clone the private GitHub repository. Changes transferred via repository connector to an isolated feature branch, with RC3 source anchors checked. No main changes or manual Actions dispatch.

## Acceptance checklist

1. Build web assets and run existing tests; do not hand-edit bundled assets. Verify actual funnel scope, source receipts, date and status vocabulary with backend/source streams. Registration and access records are currently displayed as structured raw context; improve human-readable fields. Large provenance cells must fail explicitly rather than silently truncate; add a split provenance sheet if necessary.
2. Live: enter only ралинепаг, then дупилумаб. Test empty/seeded caches separately, explicit network consent. Record job ID, resolved name, NCT, indication, source/date/status, deferred indications, first failure. Ralinepag expected candidate CHEMBL3301604 and PAH from old test; dupilumab atopic dermatitis. Do not force an anchor or treat source error as absence.
3. Real fixture end-to-end: stub source client, not just browser routes; use actual jobs API, render card, click download, read XLSX, compare numbers/nulls/zero, units, status, dates, sources, paths, contexts, all scenario groups, multiple indications and stale jobs. No formula cells. Existing browser test only asserts card/link.
4. Gate 1: reviewer, date YYYY-MM-DD, rationale, evidence locator, explicit molecule/intervention/indication checks. Server identity_sha256 must be stored in candidate.identity_review.approved_evidence_sha256. Gate 2: only after gate 1, independent reviewer/date/rationale and evidence/assumption review, fresh candidate_sha256 stored in candidate.review.approved_input_sha256. Editing reviewed inputs invalidates applicable gates; server build_dossier remains authoritative. Pending, one gate only, stale digest and invalid inputs must be rejected. The form is not implemented in this branch.
5. Decision block: explicit first blocker, next action and evidence that can change the decision. Present block is basic diagnostic; no automatic recommendation from model rank.
6. Top-N integration point: web/src/lists.tsx ranking -> existing one-molecule entry in web/src/dossier.tsx -> web/src/commerce.tsx draft.submit. Proposed commercial_batch operation requires selected stable IDs, actual rank/model/snapshot, network consent, per-row result/error/status, bounded queue/cancel, deduplication and selection across pages. Test 3/5/10 and >50, partial success and retry failed only. Not implemented.

No old restricted indexes copied. Test NCTs, sources and values are invented. No financial estimates may be inferred from them.

# PR #4 source-stream integration map

Comparison baseline: release candidate `codex/b-release-candidate` at
`c2b298264386a5eba561f7fc84bd06fb2a1b3f36`; source stream PR #4 at
`31c2d0995267e64de9a59c780539287e9bb817f1`. The two PRs had 12 production/configuration overlaps plus 3 additional
test/acceptance overlaps. This is a controlled port, not a merge of PR #4: its branch is
diverged and contains older implementations of several shared files.

## Twelve overlapping files

| File | Decision | Reason / carried change |
|---|---|---|
| `.github/workflows/workspace.yml` | Keep candidate | Candidate workflow owns the three-OS build, data-free export, standalone and installed-demo acceptance. PR #4's structured Gitleaks report is not required for source semantics; replacing the workflow would drop the release journey. |
| `pharmaradar/api.py` | Keep candidate | Candidate owns the dossier/finance API contract. PR #4 batch/card and review-approval routes depend on `commercial_batch.py`, `card_projection.py` and `review_approval.py`, which are not part of this candidate. No partial endpoints were copied. |
| `pharmaradar/commerce.py` | Selective port | Added PR #4's `cohort-definition-review` operation, routed through the existing review job and candidate identity resolver. Kept the candidate's existing Russian-source bundle and local cohort imports; did not replace them with PR #4's older helper extraction. |
| `pharmaradar/therapy.py` | Keep candidate | Candidate implementation is newer and already includes official Asia adapters, rights-aware local guideline loading and population-context assembly. PR #4's file is materially older. |
| `pyproject.toml` | Keep candidate | Candidate's pinned runtime/test dependencies remain authoritative. PR #4's extra `httpx2` dependency belongs to its separate HTTP test harness, which is not used by this candidate. |
| `radar/commercial/cohort_discovery.py` | Keep candidate | Candidate extends PR #4 discovery with Russian terms, conservative numeric-candidate extraction and explicit query-coverage/truncation reporting. It does not promote lexical candidates into financial inputs. |
| `radar/commercial/cohort_estimate.py` | Keep candidate | Candidate has the additional protocol-applicability gate and keeps an unverified protocol count as a benchmark instead of promoting it to eligible patients. The new chain assembler feeds the existing exact selector. |
| `radar/commercial/cohort_evidence.py` | Selective port | Added the reviewed target-definition packet validator and generic population-chain assembler. Preserved candidate demo-record isolation, explicit criterion-applicability states, dated evidence checks and protocol applicability. Final transition criteria must match both values and applicability states. |
| `radar/commercial/molecule_dossier.py` | Keep candidate | Candidate includes indication partitioning and title-supported indication checks absent from PR #4's older file. No overwrite. |
| `radar/therapy_map.py` | Keep candidate | Candidate retains edition-precision logic and the rights-aware redirect guard; PR #4's implementation is older. |
| `tools/export_workspace.py` | Keep candidate | Candidate exporter builds the isolated demo assets and keeps the release package reproducible. PR #4's exporter removes that demo build. The candidate's test globs include `workspace_tests/test_*.py`, so the new chain tests are part of the exported CI tree. |
| `web/src/commerce.tsx` | Keep candidate | PR #4's card/review/finance-input UI depends on components and API endpoints absent from this candidate. Copying it alone would create broken imports and routes. |


## Additional test and acceptance overlaps

These three files are also shared by the PRs, but are test/acceptance tooling
rather than production/configuration intersections:

- `tests/test_cohort_discovery.py` — keep the candidate's Russian-count and
  coverage-summary regression tests.
- `tools/accept_sources_live.py` — keep the candidate's bounded held-out
  C34/osimertinib live check and its structured source/cohort receipts.
- `web/tests/analyst.spec.ts` — keep the candidate's later dossier/finance
  browser contract; PR #4 targets its older card UI.

## Source files already identical on both sides

The following PR #4 source/evidence blobs were already present in the candidate
with identical SHA-1 blob IDs; no duplicate copy was necessary:

- `pharmaradar/ru_sources.py` — `e860938b05de613e6324d2ac1124fe0815ce08b8`
- `pharmaradar/asia_sources.py` — `60bd5e649f9bca86c71b4308a9dfe299fb77a2c1`
- `radar/commercial/official_statistics.py` — `3310d1e400fc834bfd3fff54882b7ff187f57e8c`
- `radar/commercial/cohort_reference.py` — `8ac0dafb081c7ee45b6a1a2cfb0b142e16995616`
- `radar/ru_access.py` — `5a8b12315fa55ddf5ad858c69f54b79623b10a43`
- `radar/ru_source_contract.py` — `c5453e31c5ba7f2f66667432cbca74ef3fdef57e`
- `radar/source_profile.py` — `e2ee1a19ec36232e004760fc72e8b8f5600f79e7`

The Russian/Asia source adapters, official-statistics normalization and cohort
reference records therefore remain in the release tree without importing PR #4's
diverged branch wholesale.

## Additional source/cohort changes carried

- `radar/commercial/cohort_discovery.py`: expanded Russian disease, subgroup,
  treatment-access and geography terms; extracts explicit reported counts only
  as unverified candidates; reports truncated metadata pages and coverage totals.
  These candidates remain non-financial and do not become national denominators.
- `radar/commercial/cohort_evidence.py`: validates expert-reviewed RU target
  definitions (molecule, indication, year, HTTPS source/locator, criteria,
  reviewer and explicit checks); assembles only exact, dated RU prevalent-stock
  denominators and conditional clinical-eligibility transitions. It excludes
  access/share transitions, rejects cycles and bounded-search overflow, and
  leaves conflicts unaveraged.
- `pharmaradar/commerce.py`: exposes the definition review through the existing
  `kind=review` job. A prepared definition is explicitly not a financial
  approval; independent numeric evidence and both financial approvals remain
  separate.

Synthetic regression tests cover arbitrary indications, missing/mismatched
scope, conflicting chains, direct-count precedence, definition-review
provenance and the review-job entry point. They are not evidence of a real
Russian eligible-patient denominator.

PR #4 remains open and untouched. PR #9 remains Draft; no change is made to
`main`, no merge or release publication is performed.

# Phase 3D.5.3 Ground-Truth Review and Verified Publication

**Status** — APPROVED — Project-owner approved. Independent residual re-audit completed at 100/100 with 17/17 mandatory gates passed and zero blocking defects.

## 1. Phase introduction and architecture fit

Phase 3D.5.3 adds human review, adjudication, independent verification and publication to the version-1 ground-truth contracts. The project owner authorized this work and formally approved Phase 3D.3 at 99/100 and Phase 3D.5.2 at 100/100. The independent audit dated 2026-12-29 records those engineering results. No human-reviewed corpus or extraction accuracy result was produced by the implementation tests.

The initial Phase 3D.5.3 independent audit recorded 95/100 and 11 of 17 mandatory gates passed. The independent re-audit on 2026-12-29 recorded 98/100 and 13 of 17 gates passed. Both verdicts were CORRECTIONS REQUIRED. The re-audit confirmed the JSON fix (F-3D53-02) and the path fix (F-3D53-03) and identified F-3D53-01-R1. The residual independent re-audit dated 2026-12-29 approved the correction at 100/100 with all 17 mandatory gates passed and zero blocking defects. The project owner subsequently approved Phase 3D.5.3.

## 2. Objectives and requirements

The roadmap places this work in Phase 3 extraction evaluation. Requirements 76–78 of the independent traceability matrix define the detailed scope. They cover annotation transitions, source inspection and adjudication, and verified reference publication with regression tests. Retain exact source text and provenance and keep every evaluation record training-ineligible. The subsequent subphases own CER/WER, page and order scoring, segmented reporting, and accuracy gates.

## 3. Technical concepts and fundamentals

A fixture identity selects a source and its draft. The source SHA-256 binds source bytes. The manifest and draft checksums bind the generator input, and a revision identifier binds a review event and the exact reference it records. A page or block locator identifies where the reviewer checked the source. Human attestation establishes the claimed inspection, while validation checks evidence scope and structure.

## 4. Technology and library selection

The workflow reuses Pydantic validation, version-1 models, and the version-2 fixture reader. Python's standard SQLite driver supplies transactions, concurrent write coordination and a local recovery journal. JSON provides reproducible UTF-8 snapshots. The command-line interface uses installed dependencies.

## 5. Internal backend execution

The ledger checks the fixture manifest, source and original draft bytes at each source-sensitive operation. SQLite BEGIN IMMEDIATE reserves the writer before reading the current revision, so the expected-revision comparison and append share one transaction. The transaction commits before success is returned. Export flushes a temporary file on the destination filesystem and installs it under a fresh filename. Windows uses a no-replace rename and POSIX uses a no-replace hard link.

## 6. Implemented architecture diagram

```mermaid
flowchart TD
    A[Version-2 synthetic fixture with version-1 draft] --> B[Checked intake]
    B --> C[Human source inspection and annotation]
    C --> D{Open disagreements}
    D -->|Yes| E[Preserve alternatives and record adjudication]
    E --> D
    D -->|None| F[Independent verification of exact revision]
    F --> G[Publish verified selection in one transaction]
    G --> H[Export a checked historical snapshot]
    F -->|Later correction| C
```

## 7. Complete execution workflow

Intake checks a fixture against the existing corpus verifier and enrolls its authored draft. The reviewer uses inspect to locate the matching source and capture its revision and checksum. After checking the source, the reviewer records page locators and may supply a corrected draft or flag a dispute. A disagreement retains the prior reference, reason, evidence and any alternative. An adjudicator resolves one disagreement per decision. A verifier reviews the annotated result once all disagreements are closed.

| Operation | Required role and evidence | Effect |
|---|---|---|
| Annotate | Source review and evidence for each page | Creates an annotated revision and clears any earlier verification. |
| Dispute | Source evidence and an optional alternate reading | Records the competing reading alongside the challenged snapshot. |
| Adjudicate | An independent decision maker, the open dispute ID and evidence for each page | Resolves one dispute. The last decision makes the reference eligible for separate verification. |
| Verify | A reviewer independent of all recorded annotation, dispute and adjudication contributors | Verifies the exact current annotated revision. |

## 8. Folder structure and responsibilities

- src/evaluation/ground_truth/review_models.py defines the versioned review, selection and publication records.
- src/evaluation/ground_truth/review.py implements checked source intake, history, review and export.
- scripts/review_ground_truth.py exposes the local operator commands.
- tests/test_ground_truth_review.py covers the workflow with synthetic inputs and test-only reviewer identities.
- tests/test_ground_truth_review_corrective.py covers conflicting adjudicators, subprocess diagnostics and unsafe JSON paths.
- tests/test_ground_truth_review_residual.py covers contributor provenance across interleaved disputes.
- reports/evaluation_reviews/ holds separate, Git-ignored workspaces. Existing fixture corpora remain read-only inputs.

## 9. Source code interfaces

ReviewStore.intake() enrolls a fixture. history() retrieves complete revisions, and source_for() checks the source for the expected revision. record() applies annotation, dispute, adjudication or verification. publish() persists an explicit selection of current verified revisions. read_publication() checks historical snapshots against the ledger, and export_publication() writes validated snapshot bytes.

## 10. State transitions and integrity

The annotation lifecycle remains draft → annotated → verified. The workflow uses the existing transition method for annotation and verification. A new annotation creates a successor with the prior verification cleared. A dispute puts the working copy back into draft state. Closing the final disagreement creates an annotated revision that a separate verifier must review. The workflow compares actor identifiers case-insensitively and refuses verification by anyone who annotated, disputed or adjudicated that reference.

Adjudication checks independence inside the SQLite write transaction. The ledger supplies the disputant, the responsible reviewer at dispute opening, and contributors to the challenged snapshot. The check also traces units in the effective decision back to recorded edits and adopted alternatives, including contributions made after the dispute opened. Omitting the proposal uses the current reference. An explicit equivalent proposal checks the same units.

Text is compared exactly within its page or block. Geometry, reading order, block type, empty-page state and language have separate units, so a text edit preserves the provenance of retained metadata. Matching stored alternatives are attributed to their proposers. New units authored by an adjudicator are attributed to that reviewer. An edit that disappears from the effective reference still counts if it was part of the challenged snapshot. A reviewer who only adopted another contributor's reading can still resolve a dispute opened before that decision if they have no other conflict. Actor IDs retain the existing ASCII and case-insensitive rules. A rejected decision leaves the ledger and open disputes intact.

## 11. Revision and publication representation

Each append-only revision stores its parent, action, exact reference, source binding, timestamp, reason, evidence locators and actor when applicable. An adjudication identifies the dispute revision it resolves. A publication stores a version-1 ground-truth manifest and exact UTF-8 reference JSON strings with source bindings, verified revision IDs and their reviewed parent IDs. Reference hashes cover the encoded string contents. The manifest date derives from the latest verification time in the selection, and documents are sorted by identity.

The annotation ID in an adjudicated reference names the reviewer responsible for the resulting annotation, including when the decision keeps the prior text. To determine who originally wrote or proposed a reading, follow the parent and dispute links in the history.

## 12. Worked example

An annotator reviews the fictional Harbor mixed PDF against its draft. A disagreement about one block's transcription links to the source page and records an alternative reading. An adjudicator inspects that page and records the choice and rationale. Earlier readings remain available. A separate verifier checks the completed pages, including the intentionally empty page, and verifies the exact annotated revision. A publication lists that verified revision. A later correction creates new review history while readers can still retrieve the original snapshot.

## 13. Computational resources

Review runs locally without loading a model. It hashes the supplied synthetic files, parses JSON and uses SQLite. Workflow tests ran in the existing CPU-only inference environment. Phase 3D.3 cold timing and production memory figures describe extraction. Phase 3D.5.3 adds no extraction workload or deployment-performance claim.

## 14. Implementation choices

The ledger stores whole reference snapshots so each revision preserves and exposes its exact Unicode, whitespace, intentionally empty pages and reading order. Existing draft verification and source path validation stay in the fixture layer. The workflow consumes these checks and preserves production extraction and version-1 wire contracts.

## 15. Tests and validation

Permanent tests cover exact text, whitespace, source and reference identity, missing evidence, empty pages, conflicting alternatives, disputed publication, role independence, verification invalidation, stale and concurrent updates, interruption, deterministic exports, corruption, safe CLI errors, and the training-ineligible contract. Tests use fictional sources and test-only reviewer identifiers. Source reviews by actual independent humans remain separate.

The corrective tests reproduce the original three self-adjudication cases and use unchanged SQLite dumps to check rejected operations. They cover multiple open disputes, historically adopted alternatives, valid independent decisions, actor ID boundaries, both JSON file arguments in subprocesses, and the null-byte path through the API and CLI.

The residual tests reproduce C6i_CASE7 and exercise opening and resolution order, implicit and explicit decisions, retained and removed contributions, exact reintroduction, repeated text in another block, and metadata retained across a text edit. The exact reproduction compares the database bytes after rejection and then verifies and publishes with separate reviewers.

## 16. Errors and recovery

The CLI emits the fixed error and exit status below. Errors omit raw inputs, paths and tracebacks. A stale revision requires reinspection of the current head. A source or draft mismatch requires investigation. If a write aborts, SQLite rolls back the unfinished transaction. If export stops, the committed ledger snapshot remains available for retry. Export accepts an existing file only when its bytes match the snapshot. A process kill may leave a hidden staging file outside the publication naming convention.

| Condition | Error | CLI exit |
|---|---|---:|
| Disputant or applicable contributor attempts adjudication | adjudicator_not_independent | 1 |
| Malformed evidence or selection JSON, or input beyond the JSON decoder's recursion limit | invalid_review_input | 1 |
| JSON path contains an embedded null or fails workspace path checks | unsafe_review_input | 1 |
| Proposal fails the existing reference validator | invalid_reference | 1 |
| Caller supplies a stale revision | stale_revision | 1 |
| Invalid command-line syntax | invalid_arguments | 2 |

## 17. Privacy and security

Inputs are checked synthetic fixture corpora. Workspaces live under the Git-ignored review directory or a temporary root. The CLI emits status and identifiers. Explicit exports contain reference data. Evidence and reasons should identify the source evidence without private information. Use trusted local operator identities and protect workspace access. Machine checks enforce identity separation and byte integrity. Human authentication and protection against an operator rewriting the database are outside the local workflow contract.

## 18. Actual results

The focused workflow and schema suite passed 61 tests in 34.20 seconds. The full module command passed 477 tests in 306.81 seconds and the standalone command passed 477 tests in 316.34 seconds. Warnings were 0, 1 and 1, respectively. The original 456 test IDs were retained. Verification results are recorded in reports/verification/phase_3d5_3_implementation/. The implementation report distinguishes procedural test fixtures, historical integrity checks and human verification. No extraction accuracy score was measured for this phase.

The corrective focused run passed 79 tests in 59.55 seconds. Both complete regressions passed 495 tests, in 304.82 seconds for the module entry point and 282.70 seconds for pytest.exe. They retained all 477 pre-correction test IDs and added 18 cases. The before-correction run reproduced all three findings. Collection, dependency and Git whitespace checks passed. See reports/verification/phase_3d5_3_corrective/ for the run logs and corrective traceability.

The residual pass reproduced C6i_CASE7 before editing. The corrected focused run passed 94 tests in 70.40 seconds. Both full commands passed 510 tests, in 288.35 seconds for python -m pytest and 299.29 seconds for pytest.exe. The 495 prior test IDs were retained and 15 were added. Collection, dependency and Git whitespace checks passed. Residual evidence is recorded in reports/verification/phase_3d5_3_residual_corrective/.

## 19. Limitations and future improvements

Human inspection must establish that transcription and reading order are correct. The independent audit observations remain relevant:

| Observation | Verified behavior and limitation |
|---|---|
| O-3D53-01 | Adjudication records who accepts responsibility for the resulting annotation. The complete ledger preserves original authors and exact prior text, including the unchanged-text case. |
| O-3D53-02 | Reviewers can correct language, page text, dimensions, frame and blocks. Version-1 validators constrain the edited data. The reference and source identities, checksum, source format, schema version, creation time and bound page count remain fixed. Human review establishes whether the allowed edits match the source. |
| O-3D53-03 | Whole-corpus verification is cached per ReviewStore instance by manifest digest. The selected fixture's manifest, source and draft are checked at each source-sensitive action. A cached store does not re-audit unrelated artifacts, including negatives, when the manifest bytes are unchanged. |
| O-3D53-04 | Append-only application operations and byte and parent checks detect the audited corruption cases. The trusted local workspace relies on filesystem access controls. Direct database writers can truncate an unpublished tail or rewrite data and hashes. |
| O-3D53-05 | Windows no-replace export was exercised. Path comparison uses Windows case semantics within the workspace. POSIX hard-link export remains unverified on this host. |
| O-3D53-06 | The workflow, error and limitation tables extend the existing 24-section guide. |
| O-3D53-07 | Test identities exercise the workflow. Genuine human source review, identity authentication and extraction accuracy measurement remain outside this evidence. |

Contribution matching uses exact values at page or block scope. It does not infer lineage for a paraphrase, a substring or text moved to a different scope.

## 20. Connection with the next phase

Phase 3D.5.4 may consume verified snapshots after separate authorization. It will need to bind extraction artifacts to the same source hashes and define raw and normalized comparison views. English stays the initial review language. Unicode references and caller-supplied language tags support later multilingual workflows.

## 21. Reproduction guide

```powershell
$workspace = 'reports/evaluation_reviews/review-session'
$fixtures = 'reports/evaluation_fixtures/corrective-final-a'
$python = '.venv-inference/Scripts/python.exe'
& $python -m scripts.review_ground_truth --workspace $workspace --fixtures $fixtures intake harbor-mixed
& $python -m scripts.review_ground_truth --workspace $workspace --fixtures $fixtures inspect ref-harbor-mixed
& $python -m scripts.review_ground_truth --workspace $workspace --fixtures $fixtures record --help
& $python -m pytest -q --tb=short tests/test_ground_truth_review_residual.py tests/test_ground_truth_review_corrective.py tests/test_ground_truth_review.py tests/test_ground_truth_schema.py
```

Open the relative source path returned by inspect under the fixture root. Evidence JSON is a list of entries with a locator and optional page_number and block_id. Supply a page-level entry for each page during annotation, adjudication and verification. For a correction, copy the draft JSON to the review workspace, keep its identity and edit its text and blocks against the source. Use real reviewer identities and the returned revision and source digest when calling record. The publish command takes a workspace JSON list of document_id and revision_id pairs. Export writes the snapshot under publications/ in the review workspace.

## 22. Technical glossary

**Revision** — A historical snapshot and its review event. **Dispute** — An unresolved challenge to a reference. **Adjudication** — A reasoned decision that closes a named dispute. **Verified revision** — An annotated revision accepted by a separate reviewer. **Publication** — A fixed selection of verified references bound to exact source and reference hashes.

## 23. Technical interview and viva

What prevents a lost update? SQLite serializes write transactions and the review command compares the caller's expected revision with the current head. Why record both checksum types? The source checksum binds the evidence and the reference checksum binds the evaluated transcription. What proves accuracy? Independent source review supplies references. A subsequent reproducible comparison supplies accuracy measurements.

## 24. Verified references

- [Project roadmap](../../roadmap.md)
- [Ground-truth schemas](../../../src/evaluation/ground_truth/schemas.py)
- [Synthetic fixture contracts](../../../src/evaluation/fixtures/corpus.py)
- [Independent Phase 3D.5.3 scope, requirements 76–78](../../../reports/verification/phase_3d_critical_path_independent_reaudit/corrective_requirement_traceability.csv)
- [Phase 3D.5.3 implementation and verification evidence](../../../reports/verification/phase_3d5_3_implementation/)
- [Independent Phase 3D.5.3 audit](../../../reports/verification/phase_3d5_3_independent_audit/Independent_Phase_3D_5_3_Audit_Report.md)
- [Targeted corrective evidence](../../../reports/verification/phase_3d5_3_corrective/)
- [Independent targeted re-audit](../../../reports/verification/phase_3d5_3_corrective_independent_reaudit/Independent_Phase_3D_5_3_Reaudit_Report.md)
- [Residual corrective evidence and current traceability](../../../reports/verification/phase_3d5_3_residual_corrective/)

- [Independent residual re-audit and acceptance](../../../reports/verification/phase_3d5_3_residual_independent_reaudit/Independent_Phase_3D_5_3_Residual_Reaudit_Report.md)

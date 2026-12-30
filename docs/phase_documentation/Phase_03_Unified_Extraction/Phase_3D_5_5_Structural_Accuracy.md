# Phase 3D.5.5 Structural Accuracy

**Status** — APPROVED. Project-owner approval recorded following the consolidated independent engineering verdict of 100/100 (2026-12-29). Official extraction accuracy acceptance remains blocked.

## 1. Phase introduction and architecture fit

This phase compares observed pages, blocks and order with their reference counterparts.

## 2. Objectives and requirements

Requirements 82–84 cover pagination, unmatched and empty semantics, reading order and deterministic alignment tests.

## 3. Technical concepts

A physical page ordinal binds content to the corresponding source page. A logical singleton provides document scope for formats such as TXT.

## 4. Technology and library selection

Python provides deterministic iteration and Unicode handling. Pydantic validates versioned policy values. The evaluation modules reuse existing validated CommonDocument, storage manifests and ground-truth models. No new runtime dependency is required.

## 5. Internal execution

The evaluator projects persisted CDR offsets and page ordinals into ordered token units. No rendering or coordinate guessing is performed by the alignment engine.

## 6. Implemented workflow

```mermaid
flowchart LR
 A[Reference and extracted pages] --> B[Pair source ordinals]
 B --> C[Align block token sequences]
 C --> D[Keep unmatched evidence]
 C --> E[Count order pairs]
```

## 7. Execution trace

A paired page first consumes exact token sequences in stable occurrence order. Remaining contiguous groups are checked for exact splits and merges.

## 8. File responsibilities

src/evaluation/structure_accuracy.py owns page and block alignment. tests/test_evaluation_structure_accuracy.py supplies independent fixtures.

## 9. Source interfaces

compare_structure reports page coverage, block matches, unplaced and unspanned output, candidate duplicates, and concordant and comparable order pairs.

## 10. Algorithms and edge cases

Block whitespace is ignored for structural matching. Punctuation, case and token characters are retained. Reading-order accuracy uses all expected unordered block pairs as the denominator. The report retains the smaller denominator for order comparisons supported by aligned groups.

## 11. Data representation

Missing and extra block indices are zero-based document indices. Page numbers start at one. Logical multi-page alignment is explicitly unmeasured.

## 12. Worked synthetic example

A reference block containing alpha beta matches two adjacent output blocks containing alpha and beta. A merged output can cover two reference blocks without proving internal block order.

## 13. Computational resources

The seven production diagnostic batches processed 66 inputs in 52.61 seconds of manifest-reported batch time. Peak observed process-tree RSS was 1519.7 MiB and peak host-normalized CPU was 94.69%. There were zero reported memory-budget violations. These runs did not verify a hard CPU ceiling or an 8 GB deployment.

## 14. Implementation choices

Exact lexical matching minimizes incorrect matches and exposes unmatched units. A repeated identical token sequence uses stable occurrences. Unmatched repeats are flagged as duplicate candidates.

## 15. Tests and validation

Golden cases cover inversion, repeat counts, splits, merges, unplaced text, missing pages and empty pages with text or unresolved extraction.

## 16. Errors and recovery

Text on an empty page is recorded separately. A blank page with unresolved OCR or unplaced text has uncertain empty-page fidelity.

## 17. Privacy and controls

Reports omit source text, filenames, reviewer identities and raw diagnostics. Synthetic excerpt evidence lives in an ignored verification directory. Manifest and artifact checks bind scores to source bytes. Evaluation records stay training-ineligible.

## 18. Measured diagnostic results

Provisional results paired 58/58 physical pages and matched 402/406 reference blocks. There were 1,421 concordant pairs out of 1,527 expected. No empty page met the confirmation rule out of five marked intentionally empty.

The consolidated software regressions passed 536 tests through both commands. python -m pytest took 291.89 seconds and pytest.exe took 307.98 seconds. The runs retained all 510 historical cases.

The corrective extraction pass repaired the source-order stage, preserving the evaluator's expected-pair denominator. The provisional score increased from 1,421 to 1,495 concordant pairs out of 1,527. All 1,495 comparable pairs were concordant. Four OCR transcriptions still prevent complete comparison.

## 19. Limitations

Exact structural alignment can leave OCR typos unmatched. Repeated phrases can make the identity of aligned blocks ambiguous. Unmatched output is a candidate for investigation, and table cell association still requires human inspection.

## 20. Phase interoperability

Segmented reports preserve structural coverage and keep it distinct from transcription and operational success.

## 21. Reproduction

```powershell
.venv-inference/Scripts/python.exe -m pytest tests/test_evaluation_structure_accuracy.py
```

## 22. Glossary

Completeness is measured from matched reference units. Precision is measured from matched output units. Both use explicit denominators.

## 23. Technical interview

How can block recall be high while order is weak? Matching recognizes intact blocks even when the extractor emits an incorrect sequence.

## 24. Verified references

[Project roadmap](../../roadmap.md)

[Requirements 79–88](../../../reports/verification/phase_3d_critical_path_independent_reaudit/corrective_requirement_traceability.csv)

[Consolidated implementation evidence](../../../reports/verification/phase_3d5_4_to_7_implementation/)

[Diagnostic report](../../../reports/verification/phase_3d5_4_to_7_implementation/diagnostic/report.md)

[Consolidated independent engineering audit](../../../reports/verification/phase_3d5_4_to_7_independent_audit/Consolidated_Phase_3D_5_4_to_7_Independent_Audit_Report.md)

[Final extraction corrective evidence](../../../reports/verification/phase_3d_extraction_accuracy_corrective/corrective-implementation/)

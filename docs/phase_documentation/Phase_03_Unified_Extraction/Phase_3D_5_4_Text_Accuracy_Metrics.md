# Phase 3D.5.4 Text Accuracy Metrics

**Status** — APPROVED. Project-owner approval recorded following the consolidated independent engineering verdict of 99/100 (2026-12-29). Official extraction accuracy acceptance remains blocked.

## 1. Phase introduction and architecture fit

This phase adds versioned character and word error rates for the validated extraction and evaluation contracts.

## 2. Objectives and requirements

Requirements 79–81 cover reusable edit counts, Unicode and tokenization policies, and source-bound comparisons with independent test oracles.

## 3. Technical concepts

CER counts Unicode code-point edits. WER counts token edits. Insertions, deletions and substitutions are counted independently.

## 4. Technology and library selection

Python provides deterministic iteration and Unicode handling. Pydantic validates versioned policy values. The evaluation modules reuse existing validated CommonDocument, storage manifests and ground-truth models. No new runtime dependency is required.

## 5. Internal execution

The evaluator reads the exact persisted string from the checked envelope. Python walks the strings or token lists and updates a dynamic-programming row.

## 6. Implemented workflow

```mermaid
flowchart LR
 A[Bound reference and extraction] --> B[Raw comparison]
 A --> C[Normalized comparison]
 B --> D[Edit counts and denominators]
 C --> D
```

## 7. Execution trace

The evaluator locates an explicit document ID, checks its source digest against the reference and checks the exact output bytes against the persisted checkpoint.

## 8. File responsibilities

src/evaluation/text_accuracy.py owns tokenization, normalization and edit counts. src/evaluation/accuracy_report.py binds artifacts to fixture and publication identities.

## 9. Source interfaces

compare_text returns four edit-count sets. critical_token_counts reports exact occurrence counts only for explicitly tagged verified blocks.

## 10. Algorithms and edge cases

Levenshtein uses unit-cost edits. Version 1 trims shared ends and resolves remaining ties by substitution, deletion then insertion. Rows use storage proportional to the shorter sequence. Empty references have undefined rates and retain insertion counts.

## 11. Data representation

Reference page strings are joined with the declared separator. The raw extraction string is unchanged. The normalized view defaults to NFC and collapse of Unicode whitespace. Preserving whitespace and choosing Unicode word/punctuation tokens are configurable. No case-folding or transliteration is applied.

## 12. Worked synthetic example

kitten to sitting yields two substitutions and one insertion over six reference characters. A missing hypothesis for nonempty text yields deletions.

## 13. Computational resources

The seven production diagnostic batches processed 66 inputs in 52.61 seconds of manifest-reported batch time. Peak observed process-tree RSS was 1519.7 MiB and peak host-normalized CPU was 94.69%. There were zero reported memory-budget violations. These runs did not verify a hard CPU ceiling or an 8 GB deployment.

## 14. Implementation choices

Common prefixes and suffixes reduce work while preserving the optimal edit distance. Case, punctuation and meaningful text differences remain visible in the raw view.

## 15. Tests and validation

Known edit counts and an exhaustive independent edit-graph oracle verify short-string distances. Other tests cover Unicode, tokenization, empty units, artifact integrity and critical occurrence counts.

## 16. Errors and recovery

Identity and digest mismatches leave the reference unscored. The report preserves its expected units and records the categorical reason.

## 17. Privacy and controls

Reports omit source text, filenames, reviewer identities and raw diagnostics. Synthetic excerpt evidence lives in an ignored verification directory. Manifest and artifact checks bind scores to source bytes. Evaluation records stay training-ineligible.

## 18. Measured diagnostic results

Authored-draft micro CER was 6.15% raw and 5.93% normalized. Micro WER was 6.95% in both views. This is provisional diagnostic evidence from 61 inputs.

The consolidated software regressions passed 536 tests through both commands. python -m pytest took 291.89 seconds and pytest.exe took 307.98 seconds. The runs retained all 510 historical cases.

Critical-token policy v2 uses exact lexical spans, optional NFC and independent multiplicity counts. Unexpected recognizable candidate shapes are counted in annotated categories. Shape candidates are not semantic field labels. Programmatic policy v1 remains available, and the evaluation CLI defaults to v2.

## 19. Limitations

Code points differ from grapheme clusters. Whitespace and punctuation tokenizers are generic language policies. Critical matching finds exact document-wide occurrences and does not establish field relationships or location.

## 20. Phase interoperability

The report carries edit counts and the exact policy fingerprint forward to segmented reporting and acceptance.

## 21. Reproduction

```powershell
.venv-inference/Scripts/python.exe -m pytest tests/test_evaluation_text_accuracy.py tests/test_evaluation_accuracy_report.py
.venv-inference/Scripts/python.exe -m scripts.evaluate_extraction --help
```

## 22. Glossary

An edit count is an integer. An error rate divides total edits by the number of reference units and can exceed one.

## 23. Technical interview

Why record both raw and normalized measurements? Normalization can reconcile representation differences while raw metrics preserve their cost.

## 24. Verified references

[Project roadmap](../../roadmap.md)

[Requirements 79–88](../../../reports/verification/phase_3d_critical_path_independent_reaudit/corrective_requirement_traceability.csv)

[Consolidated implementation evidence](../../../reports/verification/phase_3d5_4_to_7_implementation/)

[Diagnostic report](../../../reports/verification/phase_3d5_4_to_7_implementation/diagnostic/report.md)

[Consolidated independent engineering audit](../../../reports/verification/phase_3d5_4_to_7_independent_audit/Consolidated_Phase_3D_5_4_to_7_Independent_Audit_Report.md)

[Final extraction corrective evidence](../../../reports/verification/phase_3d_extraction_accuracy_corrective/corrective-implementation/)

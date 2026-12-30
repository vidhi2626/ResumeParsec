# Phase 3D.5.6 Segmented Accuracy Reporting

**Status** — APPROVED. Project-owner approval recorded following the consolidated independent engineering verdict of 100/100 (2026-12-29). Official extraction accuracy acceptance remains blocked.

## 1. Phase introduction and architecture fit

This phase reports metrics and availability per document and across declared synthetic fixture groups.

## 2. Objectives and requirements

Requirements 85–86 cover format-level accuracy, group denominators, coverage, missing evidence and uncertainty.

## 3. Technical concepts

Micro rates divide pooled edits by pooled reference units. Macro rates average the defined per-document rates. Empty references retain their insertions and undefined rates.

## 4. Technology and library selection

Python provides deterministic iteration and Unicode handling. Pydantic validates versioned policy values. The evaluation modules reuse existing validated CommonDocument, storage manifests and ground-truth models. No new runtime dependency is required.

## 5. Internal execution

Fixture verification reads the archived source and reference bytes. The report reads validated extraction manifests and envelopes and processes their exact text in memory.

## 6. Implemented workflow

```mermaid
flowchart LR
 A[Manifest and source identity] --> B[Document measurements]
 B --> C[Segment counts]
 C --> D[JSON and Markdown]
```

## 7. Execution trace

The report binds source digests and identity, scores the eligible cohort and records negative test outcomes separately. Publication scope can restrict the diagnostic cohort and its exclusions stay visible.

## 8. File responsibilities

src/evaluation/accuracy_report.py produces the report and scripts/evaluate_extraction.py exposes the command line.

## 9. Source interfaces

evaluate_corpus returns JSON-ready measurements. markdown_report summarizes segments, coverage, edits and any measured critical categories.

## 10. Algorithms and edge cases

Aggregation retains failed or partial persisted artifacts and counts missing or invalid artifacts as unscored. Report denominators name unscored reference units separately. Feature groups can overlap.

## 11. Data representation

Report version 1 carries the fixture manifest, publication and reference set hashes, pipeline versions, run manifest fingerprints, policy, provenance state and document-level scores.

## 12. Worked synthetic example

One matched TXT source contributes to its format, plain-text layout and exact-whitespace feature. An unmatched source still contributes its expected units and a categorical availability outcome.

## 13. Computational resources

The seven production diagnostic batches processed 66 inputs in 52.61 seconds of manifest-reported batch time. Peak observed process-tree RSS was 1519.7 MiB and peak host-normalized CPU was 94.69%. There were zero reported memory-budget violations. These runs did not verify a hard CPU ceiling or an 8 GB deployment.

## 14. Implementation choices

The same measured rows support all views. Sorted keys and stable identities produce reproducible outputs for unchanged inputs.

## 15. Tests and validation

Tests exercise real production TXT artifacts, a real test-only ledger publication, mismatched SHA-256, tampered checkpoint bytes, unmatched entries and reproducible output.

## 16. Errors and recovery

Evaluation rejects ambiguous duplicate run entries. Content-free diagnostics identify unavailable and mismatched artifacts without exposing an arbitrary extraction identity.

## 17. Privacy and controls

Reports omit source text, filenames, reviewer identities and raw diagnostics. Synthetic excerpt evidence lives in an ignored verification directory. Manifest and artifact checks bind scores to source bytes. Evaluation records stay training-ineligible.

## 18. Measured diagnostic results

All 61 authored references were scored because all bound artifacts were persisted and verified. Five negative cases had outcomes without text denominators. The worst multi-case layouts were ruled table at 37.88% raw micro CER, borderless table at 32.88%, and two-column at 26.76%.

The consolidated software regressions passed 536 tests through both commands. python -m pytest took 291.89 seconds and pytest.exe took 307.98 seconds. The runs retained all 510 historical cases.

The corrective bundle retains the historical report and adds a policy-matched before/after comparison for each of 61 documents and all 97 reporting groups, including the overall result. The official accuracy gate remains blocked.

## 19. Limitations

These fixtures do not establish performance on a population. Small group sizes remain visible. Features and block labels do not establish semantic field accuracy. Critical token categories lack actual verified evidence.

## 20. Phase interoperability

Accuracy gates consume the identical evidence cohort and policy. Engineering checks and measured acceptance remain distinct.

## 21. Reproduction

```powershell
.venv-inference/Scripts/python.exe -m scripts.evaluate_extraction --help
.venv-inference/Scripts/python.exe -m pytest tests/test_evaluation_accuracy_report.py
```

## 22. Glossary

A segment is a group selected by a declared format, layout, condition, category, language or feature.

## 23. Technical interview

Why show detected format and source format? Detector behavior and expected corpus coverage answer different diagnostic questions.

## 24. Verified references

[Project roadmap](../../roadmap.md)

[Requirements 79–88](../../../reports/verification/phase_3d_critical_path_independent_reaudit/corrective_requirement_traceability.csv)

[Consolidated implementation evidence](../../../reports/verification/phase_3d5_4_to_7_implementation/)

[Diagnostic report](../../../reports/verification/phase_3d5_4_to_7_implementation/diagnostic/report.md)

[Consolidated independent engineering audit](../../../reports/verification/phase_3d5_4_to_7_independent_audit/Consolidated_Phase_3D_5_4_to_7_Independent_Audit_Report.md)

[Final extraction corrective evidence](../../../reports/verification/phase_3d_extraction_accuracy_corrective/corrective-implementation/)

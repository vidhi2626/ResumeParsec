# Phase 3D.5.7 Accuracy Regression Gates

**Status** — APPROVED. Project-owner approval recorded following the consolidated independent engineering verdict of 99/100 (2026-12-29). Official extraction accuracy acceptance remains blocked.

## 1. Phase introduction and architecture fit

This phase applies versioned acceptance and baseline-comparison rules to eligible evidence.

## 2. Objectives and requirements

Requirements 87–88 cover configurable thresholds, frozen baseline identities, fail-closed validation and explicit acceptance decisions.

## 3. Technical concepts

An absolute threshold limits the allowed measured result. A maximum regression also limits deterioration from a matched baseline.

## 4. Technology and library selection

Python provides deterministic iteration and Unicode handling. Pydantic validates versioned policy values. The evaluation modules reuse existing validated CommonDocument, storage manifests and ground-truth models. No new runtime dependency is required.

## 5. Internal execution

The CLI recomputes the current report from checked artifacts. The comparison validates policy, baseline bytes and publication scope before applying metric rules.

## 6. Implemented workflow

```mermaid
flowchart LR
 A[Fresh evaluation] --> C[Evidence checks]
 B[Approved policy and frozen baseline] --> C
 C --> D[Blocked evidence]
 C --> E[Threshold and regression result]
```

## 7. Execution trace

The operator supplies an approved policy digest, a pinned baseline and an independently issued human-review attestation covering the exact published cohort.

## 8. File responsibilities

src/evaluation/accuracy_gates.py defines the policy and decisions. scripts/evaluate_extraction.py runs the optional gate.

## 9. Source interfaces

compare_gates returns blocked, passed or failed. Engineering evidence issues are recorded separately from threshold outcomes.

## 10. Algorithms and edge cases

The gate requires full coverage, finalized runs and verified checkpoints. Rules cover raw CER and WER in each primary group. An empty-only group instead requires measured empty-page fidelity. Overall non-success rate also requires an explicit threshold.

## 11. Data representation

The policy pins the evaluation policy hash, verified publication, attestation, baseline report bytes and expected reference count. Each rule supplies the axis, metric, minimum documents and minimum units.

## 12. Worked synthetic example

A candidate can meet an absolute threshold while exceeding the allowed change from baseline. Tests exercise both outcomes with fictional values.

## 13. Computational resources

The seven production diagnostic batches processed 66 inputs in 52.61 seconds of manifest-reported batch time. Peak observed process-tree RSS was 1519.7 MiB and peak host-normalized CPU was 94.69%. There were zero reported memory-budget violations. These runs did not verify a hard CPU ceiling or an 8 GB deployment.

## 14. Implementation choices

No thresholds ship as approved defaults. Operational readiness does not establish extraction accuracy.

## 15. Tests and validation

Tests cover absolute thresholds, regressions, digest mismatch, incompatible evaluation policy, missing approval, changed reference sets and insufficient segment coverage.

## 16. Errors and recovery

Blocked evidence produces exit 1 with categorical reasons. A validated but failing measurement also exits 1 and has a distinct status. Invalid CLI input exits 2.

## 17. Privacy and controls

Reports omit source text, filenames, reviewer identities and raw diagnostics. Synthetic excerpt evidence lives in an ignored verification directory. Manifest and artifact checks bind scores to source bytes. Evaluation records stay training-ineligible.

## 18. Measured diagnostic results

The synthetic diagnostic gate was blocked. It requires verified publication evidence, independent human review, an approved threshold policy and a pinned baseline.

The consolidated software regressions passed 536 tests through both commands. python -m pytest took 291.89 seconds and pytest.exe took 307.98 seconds. The runs retained all 510 historical cases.

Gate decision version 2 requires micro rules for mandatory primary metrics. Threshold and regression boundaries use exact decimal representations of serialized rates and policy values. Embedded nulls in output paths return the categorical CLI error.

## 19. Limitations

The trusted local operator must establish actual human review and approve the exact policy digest. A workflow publication alone conveys procedural status. Current synthetic metrics remain provisional.

## 20. Phase interoperability

An independent audit can review the gate implementation before an official measurement campaign supplies genuine ground truth.

## 21. Reproduction

```powershell
.venv-inference/Scripts/python.exe -m scripts.evaluate_extraction --help
.venv-inference/Scripts/python.exe -m pytest tests/test_evaluation_accuracy_gates.py
```

## 22. Glossary

A baseline is an immutable report selected for comparison. Coverage is both a document count and a metric-unit count.

## 23. Technical interview

Why block changes to the verified reference set? Otherwise a score can change because the evaluated material changed.

## 24. Verified references

[Project roadmap](../../roadmap.md)

[Requirements 79–88](../../../reports/verification/phase_3d_critical_path_independent_reaudit/corrective_requirement_traceability.csv)

[Consolidated implementation evidence](../../../reports/verification/phase_3d5_4_to_7_implementation/)

[Diagnostic report](../../../reports/verification/phase_3d5_4_to_7_implementation/diagnostic/report.md)

[Consolidated independent engineering audit](../../../reports/verification/phase_3d5_4_to_7_independent_audit/Consolidated_Phase_3D_5_4_to_7_Independent_Audit_Report.md)

[Final extraction corrective evidence](../../../reports/verification/phase_3d_extraction_accuracy_corrective/corrective-implementation/)

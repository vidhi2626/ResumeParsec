# ResumeParsec engineering policy

## Accuracy first

- Prioritize extraction accuracy, completeness, contextual correctness, and fidelity to the source. Execution time, memory use, CPU utilization, and token efficiency are secondary objectives.
- Preserve original text, Unicode, contextual relationships, and source-span provenance. Represent missing information as missing.
- Preserve required processing, source information, validation, and meaningful test coverage when optimizing. Evaluate every accuracy-sensitive optimization against verified ground truth before accepting it. If accuracy and performance conflict, prioritize accuracy and report the resulting performance limitation.
- Report measured accuracy separately by supported file format, document layout, and information category. Identify weak categories and any categories for which evidence is unavailable.
- Treat engineering audit scores, successful execution, regression-test results, and processing speed as engineering evidence only. Claim that a phase achieved an accuracy target only when reproducible, independent evaluation evidence establishes it.
- Develop English-first and keep the architecture ready for multilingual extension.

Follow the existing [phase documentation policy](.agents/rules/documentation-policy.md).

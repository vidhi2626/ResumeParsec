# Phase 3D Extraction Accuracy Corrective Pass

**Status** — Implemented. Consolidated independent re-audit pending.

## 1. Phase introduction and architecture fit

The final Phase 3 accuracy correction aligns existing extraction blocks and strengthens evaluation policy without introducing an additional extraction backend.

## 2. Objectives and requirements

The owner authorized layout, blank-page and graphics handling, source whitespace preservation and fixes for O-3D54-01, F-3D57-01, O-3D57-01 and O-3D57-02.

## 3. Technical concepts

Reading order assesses whether existing blocks appear in their expected sequence. Transcription accuracy assesses the text inside those blocks. A block can be accurate even when it is misplaced.

## 4. Technology and library selection

The pipeline reuses PDFium, PaddleOCR, Pillow, NumPy, LibreOffice and python-docx. Python's decimal arithmetic handles gate comparisons.

## 5. Internal execution

Digital and OCR paths supply text boxes in display orientation. OCR can project boxes for sorting using corroborated edge slopes and same-row evidence. The original polygons are retained for the final output.

## 6. Implemented workflow

```mermaid
flowchart LR
 A[Digital or OCR blocks] --> B[Geometry and row evidence]
 B --> C[Order inside page sections]
 C --> D[Rebuild original text and offset spans]
 D --> E[Compare bound artifacts]
```

## 7. Execution trace

A heading separated by a vertical gap stays ahead of its body. Within the body a ruled grid or repeatedly aligned cell rows support a row-major order. Persistent separated text lanes support column-major order.

## 8. Project paths

src/extraction/reading_order.py, pdf_extractor.py and ocr.py implement layout and raster routing. text_accuracy.py, accuracy_gates.py and scripts/evaluate_extraction.py implement evaluation changes.

## 9. Source interfaces

reading_order returns the same block objects in a new order. TextAssembler writes new spans for the final text. The extraction fingerprint revision separates new runs from historical resumable checkpoints.

## 10. Algorithms and edge cases

Row and column decisions are based on bounds, spacing, repeated alignment and raster rule intersections. A uniform near-white raster can establish absence of text. A single oversized filled candidate needs corroborating isolated ink before classification as a graphic.

## 11. Data representation

The CDR retains original page numbers, boxes, polygons and provenance. Proven no-text graphics have an explicit OCR status. Critical-token policy 2 and gate version 2 preserve evidence identity.

## 12. Worked synthetic example

If a page contains a localized table and a heading, the heading precedes the table and cells are emitted by row. An intervening confidently blank PDF page preserves its page boundary between nonempty pages.

## 13. Computational resources

Seven frozen synthetic batches used 42.21 seconds of manifest-reported extraction time. Observed process-tree RSS peaked at 1428.4 MiB. Peak host-normalized CPU was 95.86%. Observed memory-limit violations were zero.

## 14. Implementation choices

The correction preserves DOCX text from the parser with its edge whitespace. The LibreOffice conversion step can still change source spacing. No recognition code guesses punctuation, substitutions or missing characters.

## 15. Testing and validation

Permanent synthetic checks cover independent table and column arrangements, genuine small and adjacent symbols, blank raster and PDF states, DOCX whitespace, Unicode critical-token boundaries, null paths and exact gate comparisons.

## 16. Errors and recovery

An embedded null in a CLI output path returns the categorical evaluation error. A uniform dark page receives no blank shortcut. The negative fixture dispositions remain failed or unsupported, depending on their original routing.

## 17. Privacy and controls

The comparison uses the same source and reference hashes with all fixture artifacts accounted for. Historical files, publication scope and candidate metadata are preserved. Result files remain training-ineligible.

## 18. Provisional production results

The frozen comparison reduced raw CER from 468/7,615 to 10/7,615 and normalized CER from 449/7,578 to 4/7,578. Raw and normalized WER fell from 84/1,208 to 5/1,208. Reading order reached 1,495/1,527 expected pairs, and empty-page fidelity reached 5/5.

The consolidated software regressions passed 545 tests through both commands. python -m pytest took 322.05 seconds and pytest.exe took 326.42 seconds. The runs retained all 536 historical cases.

## 19. Limitations

Four OCR recognition issues and six raw RTF conversion differences remain. Exact content alignment still matches 402/406 blocks. Unruled column layouts and aligned tables can share the same geometry. An isolated oversized symbol without nearby text can also be visually indistinguishable from a graphic. The approved engineering scores apply to the audited baseline. Official accuracy awaits genuine human-reviewed references and approved gate inputs.

## 20. Phase interoperability

Comparable before and after reports both use critical-token policy 2. Historical policy 1 reports remain available for reproduction. No official critical-token categories were measured.

## 21. Reproduction

Use the evidence bundle's archived run IDs and production checkpoint paths with scripts.evaluate_extraction. Run tests/test_phase_3_accuracy_corrective.py for focused regressions.

## 22. Glossary

Concordance counts correctly ordered reference pairs. Comparable pairs have aligned evidence on both sides. Empty-page fidelity requires confirmed evidence without emitted text.

## 23. Technical interview

Why does perfect concordance among comparable pairs leave the primary score below 100%? Unmatched text prevents some expected pairs from being compared, and they remain in the denominator.

## 24. Verified references

[Consolidated independent audit](../../../reports/verification/phase_3d5_4_to_7_independent_audit/Consolidated_Phase_3D_5_4_to_7_Independent_Audit_Report.md)

[Before and after evidence](../../../reports/verification/phase_3d_extraction_accuracy_corrective/corrective-implementation/)

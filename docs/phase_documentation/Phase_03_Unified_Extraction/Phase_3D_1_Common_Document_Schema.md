# Phase 3D.1 Common Document Schema

## 1. Phase introduction and architecture fit

ResumeParsec uses one Pydantic model for extraction results. This phase extends the existing CommonDocument and keeps its original text, blocks, page metadata, diagnostics, methods and performance fields. PDF and images can supply page geometry. DOCX and its converted DOC and RTF inputs supply logical blocks without fixed pages. TXT supplies unpaginated text. The release remains English-first and the schema preserves any source characters already returned by digital extractors.

## 2. Objectives and requirements

Represent extraction results with original text, page references, geometry, typed provenance and diagnostics. Preserve English-first OCR and any Unicode already returned by digital parsers.

## 3. Technical concepts and fundamentals

A document owns the source identity and string. Blocks reference spans in that string. Page metadata identifies available geometry, empty pages and failures.

## 4. Technology and library selection

Pydantic supplies validation, JSON serialization and schema generation. Plain dictionaries would require custom boundary validation. Python type annotations alone would leave runtime data unchecked.

## 5. Internal backend execution

Native PDFium or Paddle components and the other extractors supply content through their Python bindings. Pydantic validates Python values and serializes with its native core. This phase adds no native extraction dependencies.

## 6. Architecture diagram

```mermaid
flowchart LR
    A[Source file] --> B[File router]
    B --> C[Digital parser]
    B --> D[Local OCR]
    B --> E[Conversion then parsing]
    C --> F[CommonDocument validation]
    D --> F
    E --> F
    F --> G[In-memory model or JSON representation]
```

## 7. Execution trace

The router selects the extractor by signature. A synthetic mixed PDF contributes one digital page, one OCR page and a failed third page. The model preserves usable text, page indices and the failure.

## 8. Folder structure and responsibilities

src/schemas/document.py defines the contract. src/extraction/base_extractor.py assembles blocks and supplies fallback IDs. tests/test_document_schema.py exercises the contract.

## 9. Source code and entry points

Use CommonDocument.model_validate_json(payload) to parse input and model_dump_json() to export it. TextAssembler calculates offsets before adding each block. The router revalidates its updated output.

## 10. Algorithms and validation

Each block references a half-open character span in original_extracted_text. Offsets count Unicode code points, using Python string indices. Unique block IDs and increasing reading-order values guard against duplicate or out-of-order entries. Slices cannot overlap and must exactly match block text. Separators can sit between slices. Optional page references must resolve to supplied page metadata. A null page reference means the source has no known fixed pagination.

A block carries digital, ocr or converted provenance and retains its extraction_method. Existing known methods map to provenance during validation when older payloads omit it. A legacy unknown method can leave the provenance null. Converted blocks retain the inner parser method and the enclosing document retains conversion details. Only OCR can supply recognition confidence, and OCR confidence may be absent.

Bounding boxes preserve their reported coordinate frame and polygons must fit inside their boxes. Image coordinates are pixels and displayed PDF coordinates are points, both measured from the top left in current extraction. Optional frame, dimensions, rotation and counts can remain null when unavailable. Page metadata is available for pages with zero blocks.

## 11. Data representation and storage

Callers may supply an existing document ID. Otherwise, extraction derives a deterministic UUID from the normalized absolute source path. Repeated runs and relative versus absolute paths resolve to the same ID on the same host. Distinct directories with identical filenames receive different IDs. Moves, alternate links and path aliases can change identity, and replacing a file in place retains the path ID. Callers needing portable or persistent identity should supply their own ID. The filename is preserved separately from the declared and detected formats. Unknown detections can stay unknown.

Pages can distinguish empty, OCR-required, partial, failed and successful extraction. A page can carry local warnings and errors while document-level diagnostics remain available. Existing document OCR statuses retain their routing meaning. The generic partial document status is available to callers that need it. A failed scanned page beside usable digital pages can still produce partial_ocr_required and a list of pages needing attention.

The router and conversion adapters validate updated documents at their public boundaries. Page properties may be filled during extraction. Consumers that modify a model should revalidate its serialized representation before using it as an interchange payload. The schema can round-trip through JSON with Pydantic. Phase 3D.1 supplies the in-memory contract and serialization, with persistence outside this phase.

## 12. Synthetic example

The following fixture has a digital page, a recognized page without a confidence score and a failed third page. Omitted optional fields use their schema defaults.

```json
{
  "document_id": "synthetic-01",
  "source_filename": "synthetic.pdf",
  "source_format": "pdf",
  "detected_format": "pdf",
  "original_extracted_text": "Skills\nPython",
  "extraction_method": "pypdfium2+PaddleOCR",
  "extraction_status": "partial_ocr_required",
  "ocr_required": true,
  "ocr_required_pages": [3],
  "errors": ["Page 3: Raster could not be read"],
  "pages": [
    {"page_number": 1, "extraction_status": "success"},
    {"page_number": 2, "extraction_status": "success"},
    {"page_number": 3, "extraction_status": "failed", "ocr_required": true,
     "errors": ["Page 3: Raster could not be read"]}
  ],
  "blocks": [
    {"block_id": "b0", "text": "Skills", "page_number": 1,
     "reading_order": 0, "char_start": 0, "char_end": 6,
     "extraction_method": "pypdfium2", "extraction_provenance": "digital"},
    {"block_id": "b1", "text": "Python", "page_number": 2,
     "reading_order": 1, "char_start": 7, "char_end": 13,
     "extraction_method": "PaddleOCR", "extraction_provenance": "ocr",
     "confidence": null}
  ]
}
```

```python
from src.schemas.document import CommonDocument

document = CommonDocument.model_validate_json(payload)
round_trip = CommonDocument.model_validate_json(document.model_dump_json())
assert round_trip == document
```

## 13. Computational resources

The schema operates on the assembled document in memory. No isolated latency or RSS measurement was taken for 3D.1. The inherited targets are CPU-only operation on an 8 GB host and ten resumes within ten seconds.

## 14. Optimization

The model reuses extractor output and validates each supplied span in document order. Content-level deduplication and persistence are beyond the 3D.1 boundary.

## 15. Testing and validation

Synthetic tests cover digital, OCR and converted blocks, Unicode offsets, optional metadata, empty pages, a partial PDF failure, malformed input and JSON round trips. DOC and RTF adapter tests supply a synthetic conversion result. The pre-existing integration suite exercises LibreOffice and the local OCR models. Use the project's Python 3.11 environment.

```powershell
python -m pytest -q tests/test_document_schema.py --tb=short
python -m pytest -q --tb=short
python -m pip check
```

The focused run passed 24 tests in 0.62 s. The final full run passed 125 tests in 35.53 s, with zero failures or skips and one optional Paddle ccache warning. It included all 101 prior tests. An earlier full run exposed a misencoded Unicode fixture. The corrected fixture uses an explicit Unicode escape. pip check found no broken requirements. The example JSON was validated and round-tripped.

The document contract validates structural integrity. It cannot confirm reading order against a visual source, extract a page number from an unpaginated file, calibrate OCR confidence or recover text omitted by an extractor. TXT retains the existing assembled text representation. No separate latency or memory benchmark is part of this schema verification.

## 16. Errors and debugging

An encoding issue in a fixture initially caused offset mismatches. An explicit Unicode escape fixed the fixture. For real offset errors, check code-point indexing and separator lengths.

## 17. Security and privacy

Only fictional fixtures were used. Diagnostic text may contain source context. Avoid printing full validation exceptions or document text to operational logs.

## 18. Actual measurements

The focused suite passed 24 tests in 0.62 s. The full suite passed 125 in 35.53 s with one optional ccache warning. pip check passed.

## 19. Limitations

Pagination is unavailable for unpaginated formats. Path IDs are host-local. Structural checks cannot establish recognition accuracy, recover omitted text or validate visual reading order.

## 20. Connection to the next phase

The validated model is the interchange boundary for persistent extraction. The schema phase introduces no storage workflow.

## 21. Reproduction

```powershell
python -m pytest -q tests/test_document_schema.py --tb=short
python -m pytest -q --tb=short
python -m pip check
```

## 22. Glossary

Provenance records how content was extracted. A half-open range includes its start and excludes its end. OCR recognizes text from raster pixels.

## 23. Interview questions

Why use explicit page failures? Consumers can retain text from good pages. Why can OCR confidence be null? Some extractors have no calibrated or reported score. Why revalidate adapters? Pydantic model_copy updates bypass full validation.

## 24. Verified references

See src/schemas/document.py, src/extraction/file_router.py, tests/test_document_schema.py and the Phase 3C verification report for the inherited OCR boundary.

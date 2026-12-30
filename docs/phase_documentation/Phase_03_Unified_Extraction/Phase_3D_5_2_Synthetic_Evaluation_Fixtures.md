# Phase 3D.5.2 — Synthetic Evaluation Fixtures

**Status** — APPROVED — Project-owner approved. Independent engineering audit passed — 100/100 (2026-12-29).

## 1. Phase introduction and architecture fit

Phase 3D.5.2 creates a local corpus of fictional source files and v1 ground-truth drafts for later extraction evaluation. The fixture package sits beside the approved ground-truth package. It has no dependency on the extraction pipeline, storage, quality checks, OCR models or training code. Phase 3D.5.1 has recorded owner approval and an independent audit score of 98/100. Phase 3D.3 has a separate approval entry in the phase index.

Anty's original independent verdict was **APPROVE WITH NON-BLOCKING OBSERVATIONS**, with **97/100**, four low-severity findings and three informational observations. No critical, high or medium findings were recorded. Historical results were 41 focused tests, 297 tests in each full command and 128 of 128 identical same-machine artifacts. The original score and verdict remain the historical record. The Phase 3D.5.1 index date now matches its recorded 2026-12-27 approval. The approval status and the phase's technical documents are unchanged.

The first corrective re-audit recorded **96/100 — REJECT — CORRECTIONS REQUIRED**. The second corrective implementation passed 109 focused cases and both full commands with 365 cases. It retained 61 authored references, 18 families, five negatives and 128 outputs, and ran 3,200 deterministic parser mutations. The subsequent full Phase 3D independent audit recorded **97/100 — CORRECTIONS REQUIRED**. The latest independent cross-phase re-audit recorded **provisional 97/100 — AUDIT INCOMPLETE — NOT APPROVED**. Fixture byte reproducibility passed, and the active documentation and final implementation report were incomplete. That provisional score is retained as a historical result. The original 97/100 verdict above remains part of the historical record.

The final targeted independent re-audit dated 2026-12-28 scored **98/100 — CORRECTIONS REQUIRED**. The independent audit dated 2026-12-29 passed all applicable gates with zero blocking defects. The project owner recorded formal approval on 2026-12-29 in the Phase 3D.5.3 authorization. Audit evidence is recorded in reports/verification/phase_3d_critical_path_independent_reaudit/Independent_Critical_Path_Reaudit_Report.md. The Phase 3D.3 latency gate does not apply to this fixture phase.

## 2. Objectives and requirements

The corpus covers every supported source extension and includes true digital, raster-only, page-mixed and same-page hybrid PDFs. Stable fixture IDs link source bytes, expected pages and ordered blocks, exact reference JSON and their SHA-256 digests. The initial evaluation scope is English. One non-Latin TXT specimen establishes Unicode serialization compatibility.

## 3. Technical concepts and fundamentals

An authored family defines the text, logical order, positions, styles and non-text marks. A fixture selects a rendering and optional controlled transform for that family. The same specification supplies a separate reference branch. Physical pagination is defined for PDFs and images. DOCX, DOC, RTF and TXT use one logical reference page per specimen, irrespective of reader pagination.

## 4. Technology and library selection

| Source | Local construction and independent check |
|---|---|
| PDF | Deterministic PDF objects, Helvetica WinAnsi text and embedded JPEG images. PDFium checks page size, object types and the expected digital layer. |
| DOCX | python-docx writes heading styles, paragraphs and a native table. ZIP order and metadata are fixed. Tests open the actual document and inspect those structures. |
| DOC | Installed LibreOffice exports MS Word 97 OLE. The verifier checks the CFBF container, Word FIB and text piece, then compares the decoded lines to the authored specification. Tests also round-trip both files. |
| RTF | Native paragraphs and cell controls, signed UTF-16 Unicode escapes and tabs. Tests assert the actual RTF controls. |
| TXT | UTF-8 bytes with authored LF or CRLF. Golden tests assert the exact bytes. |
| PNG, JPG, JPEG | Pillow renders and encodes the source. The verifier checks format, dimensions and decoded channel mode. |

No dependencies were installed. The project renderer writes the documentation DOCX. Arial regular, bold and italic use Windows font files for raster drawing. The PDF uses the PDF base Helvetica faces. The two rendering paths can differ in glyph metrics.

The defensive CFBF reader uses the standard library because no suitable installed parser was available. The supported legacy export is produced by LibreOffice 26.8.4.1 with the MS Word 97 filter. Its observed Word FIB declares 0x0101, the Word 2002 field-layout revision, with no supplementary version words. The filter name does not identify every binary revision it can emit.

## 5. Internal backend execution

Generation validates the destination and seed, creates a private sibling staging directory, and renders one source at a time. It computes the source digest, constructs the reference from the authored specification, serializes it and hashes the resulting bytes. Negative specimens use a separate directory. A verification pass checks the staged corpus before generation claims the output directory and publishes the manifest last.

## 6. Implemented architecture and workflow diagrams

```text
Authored fixture specification (text, anchors, sequence)
    |                          |
    v                          v
Source-format renderer     Draft reference builder
    |                          |
    v                          v
Source bytes + SHA-256     GroundTruth v1 JSON + SHA-256
    |                          |
    +----------+---------------+
               v
     Integrity + source structure checks
               |
               v
    Publish sources, references, negatives, then manifest
```

PDFium inspects only the rendered digital layer during integrity checks. The reference builder uses authored text, order and font geometry.

## 7. Execution trace

Harbor mixed PDF has three physical pages. The first contains three text objects. The second is deliberately empty. The third contains a single raster image and no text objects. The authored repeated header belongs on both pages 1 and 3. Global block order skips the blank page without collapsing its page identity. Linen hybrid PDF contains two digital lines and two raster lines on the same page, with a decorative mark in the embedded raster region.

The Delta, Juniper and Linen specifications share a gray ellipse at top-left bounds (590, 655) to (666, 731). Digital PDFs use a cubic ellipse path projected into bottom-left coordinates. Raster sources retain the original ellipse pixels, which are embedded for scans and transformed with the canvas for raster variants. Graphics remain outside the text references.

## 8. Folder structure and responsibilities

| Path | Responsibility |
|---|---|
| src/evaluation/fixtures/specifications.py | Fictional families, content, order, anchors and selected transforms |
| src/evaluation/fixtures/rendering.py | Source rendering, coordinate projection and private legacy Word conversion |
| src/evaluation/fixtures/legacy_word.py | Bounded CFBF and Word text validation |
| src/evaluation/fixtures/corpus.py | Draft references, typed inventory, safe publication and integrity checks |
| src/evaluation/fixtures/__init__.py | Small public Python API |
| scripts/generate_evaluation_fixtures.py | CLI argument handling and categorical output |
| tests/test_evaluation_fixtures.py | Golden, format, reproducibility, privacy and negative tests |
| reports/evaluation_fixtures/ | Git-ignored workspace root for generated corpora |

The corpus contains sources/, references/, negative/ and manifest.json. The inventory envelope embeds the approved v1 GroundTruthManifest. Fixture-specific fields live in the inventory envelope.

## 9. Source code and function-level interface

```python
from src.evaluation.fixtures import generate_corpus, verify_corpus

root = "reports/evaluation_fixtures/seed-2718"
inventory = generate_corpus(root, seed=2718)
coverage = inventory.coverage()
check = verify_corpus(root)
assert check.ok
```

generate_corpus returns FixtureInventory and accepts a fresh workspace evaluation directory or a fresh system-temporary child. verify_corpus returns FixtureCheck with categorical issues and safe canonical fixture IDs. The generator publishes a fixed versioned matrix, which keeps whole-corpus verification reproducible.

## 10. Algorithms and validation rules

Specifications explicitly select column-major order for column sections, sidebar before main content, row-major table cells and full-width heading or footer placement where authored. Repeated words in distinct positions remain distinct blocks. These conventions describe these fixtures and do not establish a universal layout order.

Raster coordinates use top-left pixels. Bounds come from font metrics and authored anchors, scaled to the rendered size, then rotated around the center of the expanded canvas. Each transformed box is the axis-aligned extent of its four projected corners. Image filters preserve geometry. PDF pages record 720 by 920 top-left points. PDF block boxes are omitted. Native and TXT fixtures omit size and frame.

Verification checks the version, identity, status, counts, required coverage, paths, digests, source structures and expected reference content. Schema failures and mismatch codes are distinct. Reads use canonical artifact paths and reject links and junctions. Hashes verify stored bytes against the inventory and authored specification. The manifest is unsigned.

The DOC reader caps file reads at 1 MiB plus a sentinel byte. It checks CFBF v3 headers, file alignment, sector sizes, FAT numbering and the directory graph. It walks FAT and MiniFAT chains with exact sector counts for streams, tracks sector ownership, and rejects out-of-range references, duplicates, cycles and truncated chains. Mosaic's 4,157-byte WordDocument stream uses a regular FAT chain. Nova's 3,645-byte stream uses MiniFAT within the root mini stream. Both select 1Table. The reader checks the actual FIB fields, chooses 0Table or 1Table from the FIB flags, and bounds the CLX text-piece pointer. The supported fixture profile uses one UTF-16 main-text piece. It checks meaningful FIB boundaries, supported story counts, directory ordering, the piece flags and final CR, and compares the full authored main story with original paragraph/table delimiters, tabs, spaces and Unicode preserved. Unsupported structures produce a categorical source_structure result.

## 11. Data representation and integrity

The corrected inventory uses generator version 2. The reference contract remains version 1. The inventory records fixture and family IDs, extension, category, language, layout, features, page count and convention, difficulty, exact transform values, seed, paths, digests, draft status and limitations. The nested GroundTruthManifest records schema version 1, separate reference identities and exact JSON byte digests. All references and manifests carry training_eligible=false.

| Source extension | Count | Source extension | Count |
|---|---:|---|---:|
| doc | 2 | pdf | 26 |
| docx | 2 | png | 14 |
| jpeg | 6 | rtf | 2 |
| jpg | 6 | txt | 3 |

| Layout | Count | Layout | Count |
|---|---:|---|---:|
| blank | 1 | plain-text | 2 |
| borderless-table | 4 | ruled-table | 4 |
| dense | 4 | schema-compatibility | 1 |
| graphics-only | 1 | sidebar | 4 |
| hybrid | 5 | single-column | 4 |
| lists | 4 | sparse | 4 |
| multi-page | 5 | three-column | 4 |
| native-document | 6 | two-column | 8 |

| Rendered condition | Count | Rendered condition | Count |
|---|---:|---|---:|
| blank | 1 | mixed | 1 |
| blur | 1 | noise | 1 |
| clean | 33 | reduced-contrast | 1 |
| clean-scan | 12 | rotate-180 | 1 |
| graphics-only | 1 | rotate-270 | 1 |
| grayscale | 1 | rotate-90 | 1 |
| hybrid | 1 | skew-negative | 1 |
| jpeg-compression | 1 | skew-positive | 1 |
| low-resolution | 1 | small-text | 1 |

| Authored family | Count | Authored family | Count |
|---|---:|---|---:|
| atlas | 4 | juniper | 4 |
| beacon | 4 | kelp | 4 |
| cobalt | 4 | linen | 5 |
| delta | 4 | mark | 1 |
| ember | 4 | mosaic | 3 |
| fjord | 4 | nova | 3 |
| grove | 4 | quiet | 1 |
| harbor | 5 | scripts | 1 |
| indigo | 4 | spaces | 2 |

## 12. Complete synthetic examples

Beacon uses a full-width title, left Skills section, right Experience section and right-aligned footer. Its authored block sequence is:

```text
Milo Beacon
Skills
Python
Data modeling
Experience
Beacon Studio
Built test dashboards
Fictional portfolio - 2025
```

The following is the complete generated reference for the blank PNG. The single-document manifest example uses the measured source and reference digests from that same corpus. The full inventory carries all 61 references and five separate negatives.

```json
{
  "evaluation_document_id": "ref-quiet-png",
  "source_id": "quiet-png",
  "source_sha256": "ad7096b7c769c52d915e866c5861aa5f10ef45fbddf28efa5bcd3f1aa0d8d315",
  "source_format": "png",
  "language": {
    "primary_tag": "en",
    "additional_tags": []
  },
  "annotation": {
    "status": "draft",
    "annotator_id": "synthetic-generator",
    "provenance": {
      "method": "synthetic_fixture",
      "reference_id": "quiet"
    },
    "annotated_at": null,
    "verifier_id": null,
    "verified_at": null
  },
  "created_at": "2026-01-01T00:00:00Z",
  "schema_version": "1",
  "pages": [
    {
      "page_number": 1,
      "reference_text": "",
      "width": 720.0,
      "height": 920.0,
      "coordinate_frame": "image_pixels_top_left",
      "intentionally_empty": true
    }
  ],
  "blocks": [],
  "training_eligible": false
}
```

```json
{
  "dataset_id": "synthetic-example-blank",
  "schema_version": "1",
  "created_at": "2026-01-01T00:00:00Z",
  "annotation_status_counts": {
    "draft": 1,
    "annotated": 0,
    "verified": 0
  },
  "integrity": {
    "algorithm": "sha256",
    "reference_digest_scope": "exact_json_bytes",
    "document_count": 1
  },
  "training_eligible": false,
  "documents": [
    {
      "evaluation_document_id": "ref-quiet-png",
      "source_id": "quiet-png",
      "source_sha256": "ad7096b7c769c52d915e866c5861aa5f10ef45fbddf28efa5bcd3f1aa0d8d315",
      "reference_sha256": "8e1f289c3396cc359aeaa0f7c11701bdf48c4d95a5b19e2ee45ec242164e2aaf",
      "annotation_status": "draft"
    }
  ]
}
```

## 13. Computational resources

Generation and integrity checking use local CPU and installed software. There is no inference, model loading, model download, GPU initialization or external API in the fixture path. Images start at 720 by 920 pixels. These fixtures reach a maximum rotated or skewed axis of 968 pixels. Sequential rendering bounds the working set. Local process-tree RSS is sampled every 20 ms, including observed converter children where available. Shared pages may be counted more than once, and short-lived peaks may escape sampling.

## 14. Optimization and implementation choices

The suite samples one controlled raster degradation per positioned family and keeps a clean PNG counterpart. It covers twelve illustrated conditions without a full Cartesian expansion. Text rendering caches at most 64 font instances. A direct PDF writer avoids random document metadata, DOCX ZIP entries use stable order and timestamps, and noise uses a seed-local random generator. Legacy Word uses a dedicated temporary LibreOffice profile and a conversion timeout.

## 15. Testing and validation

Golden assertions read the sources directly to check native tables and styles, PDF object layering, raster dimensions and ink placement, LF and CRLF bytes, exact Unicode forms, repeated headers and blank pages. The negative fixtures are truncated PDF, invalid PDF signature, PNG bytes under a JPEG extension, malformed JSON and an obscured raster. Tests also modify real generated corpora to exercise missing files, stale and recomputed hashes, duplicate IDs, invalid references, traversal and unexpected files. A generation failure and a directory junction test cover publication cleanup and filesystem isolation.

The corrective tests inspect regular FAT and MiniFAT fixtures, validate full DOC-to-DOCX text and heading/table structure, and reject malformed headers, directory nodes, FIBs, CLX pointers, stream lengths and allocation chains. The fabricated magic-and-marker example is rejected even after recomputing all its hashes. Shape tests render PDFs and inspect ellipse extents, corner pixels and gray fill in digital, scanned, PNG, rotated and blurred variants. The Linen grayscale control decodes as one-channel mode L, with 720 × 920 dimensions, original reference text, valid ink inside the reference boxes and matching hashes.

## 16. Errors, debugging and lifecycle

CLI status 0 means success, 1 means generation or integrity failure, and 2 means invalid arguments. Diagnostics identify failures by fixed categories and canonical synthetic IDs. If a renderer or validation step fails before publication, the private staging directory is cleaned up. A filesystem failure during publication can leave an incomplete destination without a manifest. Use a fresh destination for a retry. Existing destinations are rejected. Run the generator in a directory controlled by the caller. Path checks do not provide a security guarantee against concurrent changes by another filesystem writer.

The annotation lifecycle is draft, annotated, then verified. Generation always stops at draft with synthetic_fixture provenance. Automated validation leaves annotation and verification timestamps empty. Formal verification belongs to a later approved phase.

Legacy fixture conversion shares the low-level job ownership and removal helper with production. The Windows job is assigned before the suspended launcher resumes. A newly tested real descendant holding an owned staged file reproduced a sharing violation in fixture generation. Both converter and corpus staging use the same bounded retry for Windows errors 32 and 33, with seven attempts and 155 ms total backoff per owned directory. The primary conversion error or cancellation is preserved. Exhausted cleanup adds a diagnostic and the fixture command can report cleanup_failed alongside the original error. The publication path writes its valid manifest last. Interrupted staging does not publish a valid fixture manifest.

NEW-01 preserves the primary fixture generation category and reports fixed termination and directory-cleanup indicators independently. The original exception remains available to the in-process caller. The CLI publishes only the categorical error and approved Boolean diagnostics. RE-A02 and 3D-A03 cover bounded directory cleanup following process termination, and RE-A04 covers the process status observation race. NEW-04 adds the WinError 33 exhaustion and combined timeout/termination/cleanup controls.

## 17. Security and privacy controls

Corpus output stays in the ignored evaluation subtree or a temporary directory. Paths inside the portable manifest are canonical relative paths. The verifier rejects traversal, absolute paths and link or junction escapes. All authored contact details are fictional, with an example.invalid address and a reserved fictional telephone number. Dataset verification compares counts and metadata for real inputs without opening candidate or pilot files. Training eligibility is false throughout.

Every LibreOffice invocation uses an isolated temporary profile, headless mode, no startup logo and no recovery. The startup-wizard switch is accepted for compatibility by this version and has no security effect. The profile sets MacroSecurityLevel to 3, DisableMacrosExecution and DisableActiveContent to true, and Writer Link to 0 for Never. The installed registry and upstream definitions support these settings. Execution tests verify launch arguments, profile contents, separate profiles, normal conversion, timeouts, descendant termination and cleanup after failures. Sizes and timestamps matched for all 53 ordinary LibreOffice profile files before and after the three measured runs. Profile settings are defense in depth for fixed local synthetic inputs. They do not establish isolation equivalent to an OS sandbox.

## 18. Actual results and measurements

| Operation | Seed 2718 A | Seed 2718 B | Seed 2719 |
|---|---:|---:|---:|
| Generation time | 10.959 s | 11.062 s | 10.774 s |
| Generation peak RSS | 422.4 MiB | 427.7 MiB | 422.2 MiB |
| Generation LibreOffice launches | 2 | 2 | 2 |
| Verification time | 1.478 s | 1.387 s | 1.378 s |
| Verification peak RSS | 67.2 MiB | 68.2 MiB | 67.2 MiB |
| Verification LibreOffice launches | 0 | 0 | 0 |
| Corpus size | 1,810,189 bytes | 1,810,189 bytes | 1,809,957 bytes |

The historical audit recorded generation of 12.211–13.592 s at 426.9–431.8 MiB and verification of 1.499–1.677 s at 63.2–63.5 MiB. The corrected parser added 0.085 ms median for both legacy files compared with the prior marker checks, measured across 500 pairs per method. Generation and verification wall times were below the historical ranges in this run. Verification peak RSS was roughly 4–5 MiB above the historical audit. An isolated allocation trace peaked at 48.2 KiB of Python allocations for both parses. That trace does not attribute the process-level RSS difference. Verification uses zero LibreOffice launches. Generation uses two per corpus.

The three independent processes preserved 61 valid references, 18 authored families and five isolated negatives. Seed 2718 matched all 128 relative paths and bytes across both runs, including both DOC files. Seed 2719 changed only Grove's noisy JPEG, its linked reference digest and the manifest. Authored text, order and geometry were identical. Compared with the archived 1,820,152-byte seed 2718 corpus, four source files, their four reference files and the manifest changed. Each affected reference changed only its source digest. The corrected seed 2718 corpus is 1,810,189 bytes.

Corrected artifact SHA-256 values

```text
sources/delta-digital.pdf
  9d67ecfba8981748116af93e186a250237255bf9e314b5ce98f3b7cf2b4bcc8b
references/delta-digital.json
  7cdd5fd540c716a0b51e64b69a28179b97fd6d27941d3807fd84edf5fbf20576
sources/juniper-digital.pdf
  24762ac7405889420fcf5dc04128c395105194fb89f1e7ee32c8ceb03ee77eed
references/juniper-digital.json
  996fd1d9294d5d5474006ed19c2db14f9fe2e6fff8555ba95cb69c23cc0aec15
sources/linen-digital.pdf
  aef6b9abfa220d348bfdf07aebefe0b4f2922aa0709926aea12b68748848cf04
references/linen-digital.json
  48326a857bf72d764c0536a77b6516a5b266af391965a148a0fe853426486084
sources/linen-grayscale.jpeg
  faaff8aed372416d4ec98062dc420ea3072f2a0c1eca275485106411bd8e99f8
references/linen-grayscale.json
  d38587ba6af3d0fa3f325e8260d918f9c48bbda462e829f0b5243371e8c25850
manifest.json
  ed873de8a5a12bab3a87d1c199e057a5e53c2c3b588a16b79e2bd10273e68aee
```

| Finding | Severity | Reproduced behavior | Correction |
|---|---|---|---|
| F-3D52-01 | Low | A fabricated OLE-like file was accepted after rehashing. | Validate real FAT/MiniFAT, directory, Word FIB and text piece. The rehashed specimen returns source_structure. |
| F-3D52-02 | Low | Delta and Juniper PDFs showed a square. Their scans and PNGs showed a circle. | Share ellipse bounds and fill with the digital, scanned and raster renderers. Linen also had the same digital discrepancy. |
| F-3D52-03 | Low | Linen grayscale was encoded with three RGB channels. | Preserve mode L during JPEG encoding and verification. The actual suffix is .jpeg. |
| F-3D52-04 | Low | Headless and recovery flags were present, but the launched profile lacked hardened settings. | Install verified profile settings and verify private-profile conversion, timeout and cleanup. |


| Verification | Result |
|---|---|
| Focused fixture tests | 81 passed in 76.62s (0:01:16) |
| Full python -m pytest | 337 passed, 1 warning in 144.06s (0:02:24) |
| Full pytest.exe | 337 passed, 1 warning in 144.49s (0:02:24) |
| Bare pytest collection | 337 tests collected in 0.41s |
| pip check | No broken requirements found |

Both full commands preserved the 297-test audit baseline, with zero failures, skips or xfails. The existing Paddle ccache warning persisted. The malformed source, same-size raster replacement, invalid reference, swapped identity, bad transform/family data, missing or unexpected entries and unsupported versions produced categorical errors. Traversal and real Windows junction tests passed. Creating a native symlink on the audit machine required a Windows privilege unavailable to this process. The symlink detection branch was exercised through a test double. Existing destination and interruption checks behaved as expected.

The protected-file SHA-256 baseline matched all 166 out-of-scope paths. Dataset metadata sizes and UTC times matched 23 of 23 records. The original and organized corpora each counted 2,718 files excluding metadata. Extraction output was empty during that historical check. The later authorized Phase 3D.3 synthetic demonstration was verified intact for this correction. All six pinned OCR digests matched and the representative Git privacy checks passed. Verification never opened candidate or pilot contents.

### Final targeted corrective verification

The affected suites returned 340 passed, 1 warning in 205.14s (0:03:25). The sequential full commands returned 429 passed, 1 warning in 210.45s (0:03:30) and 429 passed, 1 warning in 198.66s (0:03:18). All 407 pre-correction IDs and all 387 historical IDs remain, and 22 cases were added. Both full suites had zero failures, skips, expected failures or unexpected passes. The existing Paddle ccache warning remains. Collection, pip check and git diff --check passed.

The first targeted smoke attempt failed in fixture staging when a real inherited staged-file handle delayed deletion. The helper was then applied to both wrappers and fixture staging. The targeted rerun and independent cleanup checks passed. Twenty independent invocations each re-exercised production early exit with inherited streams and a staged file, plus both KeyboardInterrupt and unexpected wait failure cases. They verified recorded process identities, source hashes, private profile removal, original exceptions and unrelated-process survival.

The existing ten-artifact synthetic demonstration was verified without modification. A fresh disposable CLI run verified all ten cases in 12.421 seconds. Both dataset inventories counted 2,718 files. All 23 historical metadata records and six pinned models matched. Candidate and pilot contents remained unopened.

Two independently generated seed-2718 corpora matched all 128 files byte for byte and by SHA-256 against each other and the archived corrected version-2 corpus. This includes the two genuine DOC files. Both matched 1,810,189 bytes, with 61 valid fixtures, 18 families and five isolated negatives. Seed 2719 changed only the expected Grove noise source, its linked reference and the manifest. Interrupted fixture-generation probes verified the absence of a valid published manifest. Generator v2, ground-truth schema v1 and authored reference content are preserved. The Phase 3D.3 production latency gate does not apply to fixture corpus generation.

The current complete module run passed 456 tests in 223.85 seconds. The standalone entry point passed 456 tests in 221.56 seconds. All 429 earlier test identities were retained. The initial module run overlapped a process-lifecycle check and failed due to batch admission contention. Both final runs used exclusive test intervals. Twenty independent runs also exercised real process-tree cancellation with two converter workers. The two current seed-2718 builds each matched all 128 archived files byte for byte. Seed 2719 changed exactly the manifest, grove-noise reference and grove-noise image. The genuine DOC structural probes passed against the archived synthetic fixtures.

## 19. Limitations and future improvements

The corpus covers representative hand-authored cases. Fifteen families contain ordinary fictional transcription text. The other three cover blank, graphics-only and Unicode serialization cases. Reading order choices can be ambiguous in substantially different layouts. Rendered PDF and native office formats may represent whitespace differently from TXT. The DOC reader accepts the flat CFBF v3 and single UTF-16 piece profile emitted by the supported converter. It checks complete authored main text and does not validate arbitrary historical DOC versions, full formatting, or every auxiliary Word structure. The round-trip uses the same LibreOffice toolchain, and independent Microsoft Word fidelity and cross-toolchain byte reproducibility remain unverified. Raster boxes describe font metrics and transforms, with limited variation from blur, compression and antialiasing. Exact bytes depend on the toolchain and installed fonts, and LibreOffice may add volatile metadata. Destructive samples are quarantined from transcription references. The compatibility TXT covers accented, combining and non-Latin characters. Multilingual rendering and OCR accuracy remain unverified.

## 20. Connection to later phases

Preserve this generated corpus as the immutable draft baseline. The owner-authorized Phase 3D.5.3 places reviewed artifacts in a separate workspace linked to the baseline's source identities and SHA-256 digests. English is the initial evaluation language. The language field and exact UTF-8 text are language-independent. Future evaluations can use suitable fonts, replaceable language models and configurable language or tokenization policies without changing the reference contract. Neither production accuracy nor physical 8 GB deployment is established here.

## 21. Reproduction commands

```powershell
.venv-inference/Scripts/python.exe -m scripts.generate_evaluation_fixtures generate --output-dir reports/evaluation_fixtures/audit --seed 2718
.venv-inference/Scripts/python.exe -m scripts.generate_evaluation_fixtures verify --output-dir reports/evaluation_fixtures/audit
.venv-inference/Scripts/python.exe -m pytest -q tests/test_evaluation_fixtures.py
.venv-inference/Scripts/python.exe -m pytest -q --tb=short
.venv-inference/Scripts/pytest.exe -q --tb=short
.venv-inference/Scripts/pytest.exe --collect-only -q
.venv-inference/Scripts/python.exe -m pip check
git diff --check
```

Choose a new destination for each generation. Run the two full suites sequentially. Keep generator version 1 corpora as audit evidence. The corrected verifier expects generator version 2, so regenerate a fresh corpus when using the corrected verifier.

## 22. Technical glossary

| Term | Meaning |
|---|---|
| Fixture family | Independently authored fictional content or layout |
| Physical page | A PDF page or a raster canvas |
| Logical page | One page of reference text when stable source pagination is unavailable |
| Hybrid PDF | A PDF page containing digital text and raster content |
| SHA-256 | Digest of exact file bytes, including whitespace in UTF-8 JSON |
| Draft | Synthetic reference generated from a specification and awaiting human review |

## 23. Interview questions and answers

**Where does expected text come from?** Explicit authored lines determine reference text and order. Integrity tests examine sources separately with golden assertions.

**Why is a transform recorded?** It makes the coverage condition reproducible and associates each image with its coordinate projection.

**How can two valid runs have different hashes?** A converter can emit different metadata. Each manifest binds its own source bytes, while reference content and intended structure can still match.

**What makes an empty page legitimate?** A blank or graphics-only specification explicitly records an intentionally empty transcription and contains no text blocks.

**What distinguishes a valid generator export from a file with the OLE magic bytes?** Its container allocations and directory form valid bounded chains, its selected table locates an actual text piece, and that piece decodes to the authored text in order.

## 24. Verified references

- Approved GroundTruth v1 schemas in src/evaluation/ground_truth/schemas.py.
- Existing Phase 3D.5.1 documentation and project phase index.
- Fixture authoring and rendering in src/evaluation/fixtures/.
- Golden checks in tests/test_evaluation_fixtures.py.
- Project document renderer in scripts/render_docs_docx.py.
- Local measurement and verification evidence in reports/verification/phase_3d5_2_*.

- [Microsoft CFBF header](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cfb/68530324-9d3d-4441-9ea9-66a2c8f79567) and [MiniFAT specification](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-cfb/c5d235f7-b73c-4ec5-bf8d-5c08306cd023).
- [Microsoft Word FIB](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/9aeaa2e7-4a45-468e-ab13-3f6193eb9394) and [CLX example](https://learn.microsoft.com/en-us/openspecs/office_file_formats/ms-doc/a30a9a42-cf78-4974-b99f-d559639ee383).
- [LibreOffice startup parameters](https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html) and [Writer link-update enumeration](https://docs.libreoffice.org/sw/html/linkenum_8hxx.html), and [LibreOffice security settings implementation](https://raw.githubusercontent.com/LibreOffice/core/master/unotools/source/config/securityoptions.cxx).

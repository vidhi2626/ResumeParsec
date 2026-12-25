# Phase 3C English OCR review
2026-12-25. Final corrective pass. Approval remains with the project owner. This review covers synthetic English documents only.
## 1. Purpose and scope
OCR turns image pixels into text. Detection finds text regions. Recognition reads each region. Ordering decides which line comes next. A recognizer can read every word correctly while putting a résumé in the wrong order.
## 2. Acceptance evidence
In the earlier corrective run, all 85 tests passed in 37.72 s. On the original ten images the mean character error rate fell from 26.64% to 1.91%. Exact fields rose from 25/30 to 28/30. The 8 GB deployment and full product latency remain unverified.
## 3. Implemented architecture
~~~mermaid
flowchart TD
    R[FileRouter] --> D[Digital extractors]
    R --> I[ImageExtractor]
    R --> P[PdfExtractor]
    P -->|digital lines| A[TextAssembler]
    P -->|scans or crops| O[OCRService]
    I --> O
    O --> A
    D --> C[CommonDocument]
    A --> C
~~~
## 4. File responsibilities
Under src/extraction, file_router.py selects by signature. pdf_extractor.py owns PDFium routing. ocr.py handles images and the inference worker. ocr_geometry.py evaluates turns and validates polygons. reading_order.py groups lines. src/schemas/document.py checks character offsets.
## 5. PDF trace
For a two-page file with a digital title and a scanned second page, PDFium extracts the title first. The second page renders at 144 DPI. Digital lines and OCR crop results on hybrid pages are collected in top-left PDF points and sorted together. The document assembler assigns offsets after sorting. Each block keeps its page index. Success in another crop cannot clear a suspect orientation.

# Local inference
## 6. Technology and licenses
PaddleOCR 3.8.0 uses PaddleX 3.8.0 and PaddlePaddle 3.0.0 CPU. The software and both official model cards separately specify Apache 2.0. The mobile detector locates regions. Only the English recognizer is configured. Unsupported language settings fail validation. Language detection is outside this phase.
## 7. Storage and integrity
On 2026-12-25 the detection and recognition bundles measured 4,923,617 and 7,993,991 bytes. Under models/pretrained/paddleocr each task directory contains a model folder with inference.json, inference.yml and inference.pdiparams. configs/ocr_models.json stores immutable sources and SHA256 values. All six matched again. No additional models were downloaded.
## 8. Lifecycle
~~~mermaid
sequenceDiagram
    Router->>Service: First nonblank raster
    Service->>Worker: Create executor and submit
    Worker->>Worker: Verify files and load models
    Worker-->>Service: Predictions
    Service->>Worker: Reuse on next request
    Service->>Worker: Drain on close
~~~
The executor is allocated on first prediction. A lock serializes creation, submission and shutdown. Repeated close is safe. Create a new service after closing. Keep a single service for a batch.
## 9. CPU path
Pillow normalizes colors and EXIF. NumPy supplies contiguous BGR pixels to Python bindings. Native Paddle kernels execute on CPU with oneDNN enabled. The OS schedules native threads. Four configured CPU threads differ from the single Python worker that owns the predictor. Earlier cross-thread predictor reuse failed even with serialized calls.
## 10. Configuration excerpt
Each configuration file resolves under the supplied root first. Only missing files fall back to the repository configs directory. Weights stay under the supplied root.
~~~yaml
ocr:
  language: en
  cpu_threads: 4
  pdf_dpi: 144
  low_confidence: 0.80
  orientation_threshold: 0.78
~~~

# Orientation and coordinates
## 11. Why sideways pages failed
The optical models run without a learned page classifier. At 90° the original OCR missed all three fields. At 270° it read the fields with high confidence but reversed line order. The detector polygons still indicated vertical text.
## 12. OCR workflow
~~~mermaid
flowchart TD
    A[Validate raster] --> B[Predict once]
    B --> C{Tall boxes or weak text?}
    C -->|No| E[Sort upright lines]
    C -->|Yes| D[Try plausible rotations]
    D -->|Accepted| E
    D -->|Unresolved| F[Flag suspect and keep evidence]
    F --> E
    E --> G[Map polygons to original frame]
~~~
## 13. Retry criteria
A majority of boxes taller than 1.6 times their width suggests a sideways page. Quality weights mean confidence at 85% and ASCII alphanumeric density at 15%. The density term saturates at 55%. Tall text tries 90° or 270° first depending on quality. Weak horizontal text tries 180°. The normal threshold is 0.78.
A retry must be horizontal, retain at least 60% of useful characters and meet the threshold. Horizontal retries must also gain 0.08. Empty predictions stay empty. Unresolved evidence sets low_confidence_orientation_suspect and leaves OCR required. Sparse symbols or confident nonsense can still mislead the heuristic.
## 14. Coordinate trace
Sort in the upright view. Undo the correction before inverse EXIF or PDF crop scaling. For a 200 by 100 image corrected 90° counterclockwise, (10, 20) maps to (180, 10). At 144 DPI, 10 pixels span approximately 5 PDF points.
## 15. Validation and provenance
Clamp overshoots of at most 0.01 in the checked coordinate system and warn. Reject nonfinite, collapsed, crossed or out-of-bounds quadrilaterals. Preserve score, model pair, polygon, box and method. TextAssembler inserts separators before assigning half-open offsets. CommonDocument verifies that every slice equals its block.

# Reading order and integration
## 16. Geometry algorithm
Within reading_order.py, lines sharing at least 45% of the shorter height form a row. The sorter sweeps horizontal intervals. A gap above 0.65 median line heights separates possible columns. Each needs at least two lines and a shared vertical span of one line height. The sorter can peel up to three leading singleton rows to uncover a gutter.
Read accepted columns left to right and each column top to bottom. A ruled grid with three long dark bands on both axes uses row order. The utility returns original objects. Sorting costs O(n log n) for n lines. Rule detection scans the pixels. Existing duplicate checks can cost O(n²).
## 17. Example and limits
For left A above B and right C above D, columns produce A B C D. A ruled table produces A C B D. Borderless tables and full-width footers can defeat this distinction. Grid detection preserves line boxes without inferring cells. Digital PDF sorting remains separate.
## 18. Implementation excerpts
From OCRService.predict and OCRService.read in src/extraction/ocr.py, respectively:
~~~python
if self._worker is None:
    self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
pending = self._worker.submit(self._predict, image)
~~~
~~~python
ordered = reading_order(lines, box=lambda line: rectangle(line[2]),
                        ruled=len(lines) >= 4 and ruled_grid(view))
~~~
## 19. Practical use
~~~python
from pathlib import Path
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService

with OCRService() as service:
    doc = FileRouter(service).extract(Path("synthetic.png"))
    if doc.ocr_required or doc.errors:
        print(doc.extraction_status, doc.ocr_required_pages)
~~~
Inspect page states before consuming text. A low-confidence warning is distinct from a confirmed recognition error.

# Corrective measurements
## 20. Accuracy and coverage
The same synthetic images were measured before and after changes. A visual review checked headings, column breaks, ruled rows and turns. A second six-line serif template passed at four angles. Two templates cannot establish performance on real résumés.
CER and WER divide edit distance by reference characters and whitespace tokens respectively. Both penalize ordering. Pair accuracy counts correctly sequenced matched line pairs after removing whitespace. Repeated lines match in occurrence order. Unmatched lines are excluded.
Clean and all three turned inputs reached 0.91% CER, 9.52% WER and 3/3 fields. At 0°, 90°, 180° and 270° the times were 367, 966, 705 and 772 ms. Only the three turned fixtures retried. Six-degree skew reached 1.82% CER, 14.29% WER and 3/3 in 459 ms. Noise reached 3.64%, 28.57% and 2/3 in 339 ms.
Two-column CER fell from 60.00% to 1.82%, three-column from 56.36% to 1.82% and sidebar from 59.09% to 0.91%. All matched pairs were in order. The ten original images averaged 15.71% WER and recovered 68/80 exact lines. Small and noisy text each lost one exact field.
## 21. Resource measurements
Windows, i7-13650HX, 23.73 GiB, CPU only. Initialization took 3.344 s. Cold single extraction took 4.047 s including 0.599 s prediction. Warm median and nearest-rank P95 over 20 runs were 0.368 and 0.378 s. Median was 0.363 s before correction.
Ten scans cold took 8.563 s including 4.739 s prediction. Warm sequential took 4.616 s versus 4.117 s before. Two callers took 4.123 s. Five digital and five scanned files took 2.021 s sequentially. Batches ran once. Peak sampled process-tree RSS was 1,083,383,808 bytes. Scratch peak was zero observed bytes. Sampling every 25 ms misses short peaks.
The 10 s target was met for this extraction run. Complete pipeline latency remains unknown. The earlier 15.62 s mixed-format result with four LibreOffice launches remains open.

# Verification and maintenance
## 22. Debugging and security
Missing local OCR artifact indicates a missing file. Invalid OCR checksum means the local bytes differ from the manifest. Check the configured root and the pinned revision before retrying. No automatic download occurs. A uniform raster yields blank. An unresolved orientation leaves the page flagged. A broken polygon produces a page error. Repeated text in separate regions is retained. Duplicate suppression requires normalized text agreement and intersecting boxes on the same page and in the same coordinate system. The overlap must cover at least half the smaller width and 70% of the smaller height. Normalization handles Unicode, case, whitespace and limited punctuation variants. Different words remain separate.
Limits are 15 MiB, 15 PDF pages, 16 million pixels per raster and 20,000 pixels per side. Host checks were disabled and no Python socket attempts were observed in restricted runs. Native traffic was not separately traced. Git checks found no tracked datasets or weights. Metadata sizes and timestamps matched across 23 files. No candidate files or pilot were processed.
## 23. Reproduction and glossary
Use Windows Python 3.11.9 in .venv-inference from the project root. The full suite needs LibreOffice. A ccache warning was nonfatal. Review both verification reports under reports/verification.
~~~powershell
python -m pytest -q --tb=short
python -m pip check
python -m scripts.benchmark_ocr
python -m scripts.benchmark_ocr --cold-ten
~~~
A gutter is blank space between columns. EXIF stores camera orientation. RSS measures resident process memory. P95 marks the sample’s 95th percentile. Confidence is the recognizer’s score.
## 24. Viva questions and references
Why keep polygons? Later layout analysis can reconsider line order without losing source positions. Why one worker? It maintains native predictor affinity. Why retain low-quality cases? They expose field loss hidden by averages. What remains? Independent review, deployment evidence and broader validation. Phase 3D has not started.
https://huggingface.co/PaddlePaddle/PP-OCRv5_mobile_det
https://huggingface.co/PaddlePaddle/en_PP-OCRv5_mobile_rec
https://pypi.org/project/paddleocr/3.8.0/
https://www.paddleocr.ai/main/en/quick_start.html

## 25. Mixed PDF closeout
The seven closeout failures covered two mixed reading orders, two shifted duplicates, two distinct overlapping lines and a blue circle recognized as text. The mixed sorter now processes both sources in the same PDF point frame. PDFium text is staged first to give matching digital text priority. Shifted duplicates are removed when their normalized text and geometry agree. Repeated skills, headers and footers survive when their positions differ.

A lone bullet or zero-like character in an embedded image is filtered only when the rendered crop has strong contrast, a dense near-square mark and a filled center. This avoids misreading the synthetic blue circle on the first pass or after rotation. The rule can still reject a deliberately solid isolated mark or miss other graphics. A crop with no accepted text can remain marked OCR required.

The page-order algorithm infers columns and ruled grids from spatial evidence. It can misinterpret irregular columns, spanning text, sidebars or borderless tables. Strongly overlapping repeated instances can be ambiguous, and text that differs after normalization is retained even when it may be a recognition error. Physical 8 GB deployment and full pipeline latency remain unverified. See the final verification report for the latest regression and CPU measurements.

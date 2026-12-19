# ResumeParsec — Dataset Preparation & Custom Model Training Plan

> **Status:** Planning & research complete. No datasets downloaded, no dependencies installed, and no models trained yet.

ResumeParsec requires a **custom fine-tuned `FacebookAI/xlm-roberta-base` model** trained on resume-specific data—not an off-the-shelf pretrained model. The initial dataset focuses on English resumes, while the schema, annotation guidelines, and training pipeline are designed to expand cleanly to future languages.

---

## 1. Publicly Available Resume Datasets Research

NER / entity-extraction datasets (span- or token-labeled) must be clearly distinguished from classification/raw-text datasets (category-labeled only; cannot train NER directly).

### A. Existing Local Archive (`ResumeParserNER.zip`)
Read-only metadata scan of `data/train.jsonl` and `data/dev.jsonl`:
- **Records:** `1,385` train + `245` dev = **1,630 resumes** (keys: `text`, `entities`).
- **Train label counts:** `SKILL` (38,876), `JOB_TITLE` (4,315), `COMPANY` (3,417), `INSTITUTION` (2,062), `DEGREE` (1,841), `NAME` (1,501).
- **Key findings:**
  - Severe class imbalance (**~26:1** `SKILL` vs. `NAME`).
  - Only 6 entity labels (missing `EMAIL`, `PHONE`, `LOCATION`, `DATE`, `CERTIFICATION`, `PROJECT_NAME`, `LANGUAGE`, `URL`, `SPECIALIZATION`, `ACADEMIC_SCORE`).
  - Generated largely via LLM-to-model distillation + user review.
- **Suitability:** Useful bootstrap source **only after** auditing PII authorization, label accuracy, duplicate/near-duplicate leakage between `train.jsonl` and `dev.jsonl`, and label compatibility.

### B. Public Resume NER / Entity Extraction Datasets

| Dataset & Source | Size | Languages | Format | Annotations / Labels | License / Restrictions | Quality & NER Suitability | Required Preprocessing |
|---|---|---|---|---|---|---|---|
| **Resume Entities for NER (DataTurks)**<br>[Kaggle](https://www.kaggle.com/datasets/dataturks/resume-entities-for-ner) / [GitHub](https://github.com/DataTurks-Engg/Entity-Recognition-In-Resumes-SpaCy) | ~220 resumes | English | JSONL | Char-offset spans: `Name`, `College Name`, `Degree`, `Graduation Year`, `Years of Experience`, `Skills`, `Company Name`, `Designation`, `Location`, etc. | Verify on host card before commercial use | **Direct NER**, small; known for occasional noisy/overlapping spans and inconsistent boundaries | Fix invalid/overlapping offsets, remap labels to canonical schema, deduplicate |
| **`yashpwr/resume-ner-training-data`**<br>[Hugging Face](https://huggingface.co/datasets/yashpwr/resume-ner-training-data) | ~22,855 examples | English | JSONL (BIO) | BIO tags: `PERSON`, `ORG`, `EMAIL`, `PHONE`, `LOCATION`, `EDUCATION`, `SKILLS`, `EXPERIENCE` | Verify license on HF dataset card | **Large direct NER**, coarser labels (`EDUCATION`/`EXPERIENCE` vs `DEGREE`/`INSTITUTION`/`JOB_TITLE`/`COMPANY`) | Detokenize carefully to reconstruct text + char offsets, audit noise/synthetic artifacts, map only compatible labels |
| **`Mehyaar/Annotated_NER_PDF_Resumes`**<br>[Hugging Face](https://huggingface.co/datasets/Mehyaar/Annotated_NER_PDF_Resumes) | 5,029 CVs | English (IT) | Raw PDFs + JSON | Manual annotations focused primarily on **IT skills** | Verify license on HF dataset card | **Partial NER** — strong for `SKILL` + realistic PDF/OCR extraction testing; **not** full schema | Run through ResumeParsec PDF extractor to match inference layout; use for `SKILL`-focused or weak pre-labeling |

### C. Raw / Classification Resume Datasets *(Not Directly Usable for NER)*

| Dataset & Source | Size | Languages | Format | Existing Labels | License | Suitability |
|---|---|---|---|---|---|---|
| **Resume Dataset (Snehaan Bhawal)**<br>[Kaggle](https://www.kaggle.com/datasets/snehaanbhawal/resume-dataset) | ~2,484 resumes | English | CSV + PDF | Job category only | **CC0: Public Domain** | **Classification only.** Ideal raw PDF pool for pre-labeling, human-verified gold test curation, and layout testing |
| **Updated Resume Dataset**<br>[Kaggle](https://www.kaggle.com/datasets/gauravduttakiit/resume-dataset) | ~962 rows (duplicates present) | English | CSV (raw text) | Job category only | Verify on Kaggle card | **Classification only.** Heavy duplicates; requires strict deduplication before any annotation |
| **`florex/resume_corpus`**<br>[Hugging Face](https://huggingface.co/datasets/florex/resume_corpus) | Multi-domain corpus | English | Text/Archive | Weak/category metadata | Verify on HF card | **Unlabeled raw pool** for weak supervision or future manual annotation |

> **Verification rule:** Verify exact license terms, provenance, and PII clearance on each dataset card before downloading or training.

---

## 2. Dataset Collection Strategy

Minimize manual annotation effort without sacrificing quality through a 4-tier progressive funnel:

1. **Tier 1 — Seed Gold Pool (Manual/Verified):**
   - Curate **150–250 diverse English resumes** (multi-column, single-column, scanned, entry-level, senior, IT and non-IT) from CC0 / legally cleared sources.
   - Annotate cleanly in **Label Studio** as the **frozen gold validation & test benchmark**.
2. **Tier 2 — Existing Annotated Reuse (Audited & Remapped):**
   - Audit and remap `ResumeParserNER.zip` (`1,630` records), DataTurks (~220), and compatible subsets of `yashpwr/resume-ner-training-data`.
   - Do **not** blindly mix incompatible coarse labels (`EDUCATION` ≠ `DEGREE`). Use strict label mapping or partial-label loss masking.
3. **Tier 3 — Silver Auto-Annotation + Human-in-the-Loop Correction:**
   - Pre-label raw cleared resumes with our v0 fine-tuned model + pretrained NER baselines + bootstrap format validators (`EMAIL`/`PHONE`/`URL` candidates).
   - Send **low-confidence / high-disagreement** samples (active learning) to Label Studio for rapid human review.
4. **Tier 4 — Controlled Synthetic Data (Gap-Filling Only):**
   - Generate diverse synthetic resumes covering rare entities (`CERTIFICATION`, `PROJECT_NAME`, `LANGUAGE`, `ACADEMIC_SCORE`), international names, multi-role companies, and OCR-like noise.
   - Cap synthetic share (e.g., ≤ 20–30% of `train`) and keep synthetic templates strictly out of `val`/`test`.

---

## 3. Reusable Dataset Preparation Architecture

```mermaid
flowchart LR
    A["Raw Sources\n(Public / Zip / Synthetic)"] --> B["File Validation\n(Magic bytes, PII check, license tag)"]
    B --> C["Text Extraction\n(ResumeParsec CDR Pipeline)"]
    C --> D["Dataset Inspection\n(Length, scripts, stats, missingness)"]
    D --> E["Deduplication\n(Exact hash + MinHash/fuzzy)"]
    E --> F["Preprocessing\n(Keep raw_text + offset map)"]
    F --> G["Annotation / Import\n(Label Studio / Remap / Silver)"]
    G --> H["Validation Gate\n(Offsets, overlaps, labels, leakage)"]
    H --> I["Resume-Level Split\n(70 / 15 / 15, template-grouped)"]
    I --> J["Tokenization & Alignment\n(XLM-R offsets + chunking)"]
    J --> K["BIO Conversion\n(B-/I-/O + -100 ignore mask)"]
    K --> L["Model-Ready HF Dataset\n(Parquet / Arrow + manifest)"]
```

Every stage is **language-agnostic** and reusable across future languages without rewriting the pipeline.

---

## 4. Annotation Strategy Summary

See [ANNOTATION_GUIDELINES.md](./ANNOTATION_GUIDELINES.md) for full rules, label definitions, and edge-case conventions.

- **Manual annotation (Label Studio):** Reserve for frozen gold test/val sets and active-learning corrections.
- **Pretrained NER / weak supervision:** Bootstrap candidate generation only — never shipped as production rules.
- **Human correction of silver labels:** Primary scaling mechanism for training volume vs. quality.
- **Synthetic generation:** Targeted rare-class balancing and layout diversity.

---

## 5. Dataset Formats (Language-Independent JSONL)

### A. Primary NER & Document Schema (`ner_records.jsonl`)
```json
{
  "doc_id": "res_000142",
  "language": "en",
  "raw_text": "Jane Doe\nSenior Engineer at Acme Corp\n2021 - Present\n...",
  "entities": [
    {"start": 0, "end": 8, "label": "PERSON_NAME", "text": "Jane Doe"},
    {"start": 9, "end": 24, "label": "JOB_TITLE", "text": "Senior Engineer"},
    {"start": 28, "end": 37, "label": "COMPANY", "text": "Acme Corp"}
  ],
  "metadata": {
    "source_format": "pdf_digital",
    "num_pages": 2,
    "layout_type": "two_column",
    "blocks": [
      {"block_id": "b1", "page": 1, "bbox": [36, 42, 220, 64], "char_start": 0, "char_end": 8}
    ]
  },
  "annotation": {
    "source": "human_corrected_silver",
    "annotator_id": "rev_01",
    "review_status": "verified",
    "guideline_version": "v1.0"
  },
  "provenance": {
    "dataset_source": "snehaan_bhawal_cc0",
    "license": "CC0-1.0",
    "template_group": "real_000142"
  }
}
```

### B. Separate Relationship / Record Annotation Schema (`relations.jsonl`)
```json
{
  "doc_id": "res_000142",
  "language": "en",
  "experience": [
    {
      "record_id": "exp_1",
      "company": {"start": 28, "end": 37, "text": "Acme Corp"},
      "job_title": {"start": 9, "end": 24, "text": "Senior Engineer"},
      "start_date": {"start": 38, "end": 42, "text": "2021"},
      "end_date": {"start": 45, "end": 52, "text": "Present"},
      "location": null,
      "description_span": {"start": 53, "end": 180}
    }
  ],
  "education": [],
  "projects": []
}
```

---

## 6. Dataset Quality Validation Checks

Automated validator (`scripts/validate_dataset.py`) run as a **hard gate** before splitting or training:

1. **Offset integrity:** `0 <= start < end <= len(raw_text)` and `raw_text[start:end] == entity.text`.
2. **Boundary sanity:** Flag leading/trailing whitespace, mid-word cuts, or stray punctuation.
3. **Label vocabulary:** Reject unknown or deprecated labels not listed in `configs/labels.yaml`.
4. **Overlap detection:** Flag/reject overlapping or duplicate spans on the same character range.
5. **Missing annotations:** Flag zero-entity documents or resumes missing obvious `PERSON_NAME`.
6. **Duplicate & near-duplicate detection:** Exact SHA-256 hash + MinHash/Jaccard similarity on normalized n-grams (e.g., threshold ≥ 0.85).
7. **Class imbalance report:** Entity frequency distribution and rare-label warnings (`< 50` instances in train).
8. **OCR error checks:** Abnormal non-printable/garbage character ratios and token fragmentation.
9. **Cross-split leakage check:** Zero shared `doc_id`, exact hash, near-duplicate cluster, or `template_group` across splits.
10. **Inter-annotator agreement (IAA):** Dual-annotate an overlap sample (~30 resumes) and compute entity-level F1 / Cohen's κ; spot-check silver samples prior to training.

---

## 7. Dataset Splitting Strategy

- **Ratio:** **70% train / 15% validation / 15% test**.
- **Resume-level split:** Split strictly by `doc_id` **before** chunking. No resume may span multiple splits.
- **Template & near-duplicate grouping:** Keep every duplicate cluster and synthetic template family in one `template_group` (synthetic templates strictly in `train`).
- **Stratification:** Balance by source/format (digital PDF, scanned/OCR, DOCX/TXT), layout (single vs multi-column), and rare entity presence.
- **Frozen gold test set:** The 15% test split must be **100% manually verified**, leakage-free, and never used for hyperparameter tuning, early stopping, or error-driven relabeling.

---

## 8. Model Training Pipeline (`FacebookAI/xlm-roberta-base`)

### Stack & Components
- `FacebookAI/xlm-roberta-base` via Hugging Face `transformers` (`AutoModelForTokenClassification`) + `datasets` + `PyTorch`.
- Fast tokenizer (`use_fast=True`) with `return_offsets_mapping=True`.

### Key Mechanics
- **Character-to-subword alignment:** Map token `(tok_start, tok_end)` offsets against entity spans. Assign `B-<LABEL>` to the first overlapping subword and `I-<LABEL>` (vs. `-100`, tested experimentally) to continuation subwords. Assign `-100` to special tokens (`<s>`, `</s>`, `<pad>`).
- **Long-document chunking:** Section-aware chunks (≤ 450 tokens) or sliding windows (`max_length=512`, `stride=128`, `return_overflowing_tokens=True`) preserving chunk-to-resume IDs for overlap merging.
- **Starting hyperparameter grid:** LR `2e-5`–`5e-5`, linear warmup `10%`, weight decay `0.01`, dropout `0.1`, epochs `5–10`, effective batch size `16–32` (gradient accumulation), `fp16`/`bf16` on GPU.
- **Early stopping & checkpointing:** Monitor **validation entity-level F1 (`seqeval`)** with `patience=2–3`; save best checkpoint + full metadata (config, dataset hash, seed, label map, metrics).
- **Class imbalance:** Benchmark standard CE vs. capped class weighting vs. rare-class oversampling/synthetic augmentation.

### Training Hardware Recommendation

| Option | Feasibility | Recommendation |
|---|---|---|
| Local full fine-tuning (8 GB RAM, CPU-only) | Not practical (6–10+ GB RAM for AdamW + activations; hours/epoch) | Do **not** train locally |
| Local LoRA / PEFT on CPU | Lower memory, still very slow on CPU | Smoke tests only |
| External GPU (Colab / Kaggle / Cloud T4 16 GB) | Fast (~10–30 min for 2k–5k resumes with `fp16`) | **Recommended for all real training & ablations**; deploy ONNX INT8 locally on CPU |

---

## 9. Model Evaluation & Comparison Matrix

All models are evaluated on the **same frozen, manually verified gold test set**:

| Model / Baseline | Purpose | Metrics |
|---|---|---|
| Simple extraction baseline | Non-ML floor | Field Exact/Normalized Match, F1 |
| Pretrained multilingual NER baseline | Zero-shot transfer baseline | Entity P/R/F1 on overlapping labels |
| Fine-tuned `xlm-roberta-base` (FP32 & ONNX INT8) | Primary custom model | Strict Entity P/R/F1 (`seqeval`), **per-entity F1**, macro F1, cold-start, latency, peak RSS RAM |
| Fine-tuned Multilingual MiniLM (`microsoft/Multilingual-MiniLM-L12-H384`) | Lightweight CPU alternative | Same metrics + speed/RAM delta vs XLM-R Base |

---

## 10. Proposed Deliverables

```text
ResumeParsec/
├── configs/
│   ├── labels.yaml                 # Canonical entity labels & mapping rules
│   ├── dataset_config.yaml         # Split ratios, dedup thresholds, chunk params
│   └── train_xlmr_base.yaml        # Hyperparameters, seeds, eval settings
├── data/
│   ├── raw/                        # Original licensed source files (gitignored)
│   ├── processed/                  # Extracted CDR + normalized JSONL
│   ├── annotations/                # Label Studio exports & verified gold sets
│   └── splits/                     # Frozen train/val/test JSONL + manifest.json
├── scripts/
│   ├── inspect_dataset.py          # Counts, lengths, scripts, label distribution
│   ├── extract_corpus.py           # Batch extraction using ResumeParsec extractors
│   ├── convert_annotations.py      # Label Studio / DataTurks / zip <-> canonical JSONL
│   ├── validate_dataset.py         # Offset, overlap, dup, imbalance, leakage checks
│   ├── split_dataset.py            # Resume- and template-grouped 70/15/15 splitter
│   └── convert_to_bio.py           # Tokenization, offset alignment, chunking -> HF Dataset
├── src/training/
│   ├── train_ner.py                # HF Trainer fine-tuning script (GPU-ready)
│   └── evaluate_ner.py             # seqeval entity metrics + error analysis
├── tests/
│   ├── test_dataset_validation.py
│   ├── test_dataset_split.py
│   └── test_bio_alignment.py
└── docs/
    ├── DATASET_CARD.md             # Sources, licenses, annotation stats, splits
    └── MODEL_CARD.md               # Architecture, training config, eval results, limits
```

---

## 11. Decisions Requiring Experimental Validation

1. **XLM-R Base vs. Multilingual MiniLM** (accuracy vs. CPU latency & peak RAM).
2. **Subword labeling scheme** (`I-LABEL` vs. `-100` on continuation subwords).
3. **Chunking strategy** (section-aware vs. sliding window `stride=128` vs `64`).
4. **Class imbalance handling** (standard CE vs. capped weights vs. oversampling/synthetic).
5. **INT8 dynamic quantization drop** (per-entity delta, especially rare labels & non-Latin scripts).
6. **Synthetic data ratio** (optimal cap before template overfitting).

---

## 12. Integration with ResumeParsec Architecture

- **Reuses Phase 3–4 extractors & CDR** directly (`extract_corpus.py` runs the exact same PyMuPDF / `python-docx` / PaddleOCR CPU (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`) / optional Tesseract pipeline used in production to prevent train–serve skew).
- **Feeds Phase 12 (ONNX Runtime)** directly (`AutoModelForTokenClassification` checkpoint + `labels.yaml` export to ONNX INT8 for lazy-loaded CPU inference in `src/nlp/`).
- **Preserves `raw_text` character offsets** end-to-end so predictions populate provenance fields (`page`, `char_start`, `char_end`) in SQLite and Excel.

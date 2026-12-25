# ResumeParsec — Phase-Wise Technical Documentation Index

This directory stores comprehensive, source-verified technical documentation for every completed phase and subphase of **ResumeParsec**. Markdown (`.md`) is the version-controlled primary source; companion `.docx` files are generated alongside each document using the existing `python-docx` package.

> **Project Targets (Engineering Targets, Not Achieved Claims):**
> Local offline deployment | 8 GB total system RAM | CPU-only inference | English-first, multilingual-ready | Original-language preservation | Up to **10 resumes per batch**, target complete processing within **10 seconds**.

## Documentation Status Matrix

| Phase | Name | Implementation Status | Documentation Status | Markdown | DOCX | Last Updated | Dependencies | Remaining Blockers |
|---|---|---|---|---|---|---|---|---|
| **1** | Project Planning & Environment Setup | Complete | Complete | [Technical_Documentation.md](Phase_01_Project_Setup/Technical_Documentation.md) | [Technical_Documentation.docx](Phase_01_Project_Setup/Technical_Documentation.docx) | 2026-12-22 | None | None |
| **2A** | Dataset Organization | Complete | Complete | [Phase_2A_Dataset_Organization.md](Phase_02_Dataset_Preparation/Phase_2A_Dataset_Organization.md) | [Phase_2A_Dataset_Organization.docx](Phase_02_Dataset_Preparation/Phase_2A_Dataset_Organization.docx) | 2026-12-22 | Phase 1 | Language labels preliminary; authorization pending |
| **2B** | Dataset Validation & Audit | Complete | Complete | [Phase_2B_Dataset_Validation.md](Phase_02_Dataset_Preparation/Phase_2B_Dataset_Validation.md) | [Phase_2B_Dataset_Validation.docx](Phase_02_Dataset_Preparation/Phase_2B_Dataset_Validation.docx) | 2026-12-22 | Phase 2A | Authorization `pending_verification`; content validation deferred to Phase 3 |
| **2C** | Pilot Dataset Selection | Complete | Complete | [Phase_2C_Pilot_Selection.md](Phase_02_Dataset_Preparation/Phase_2C_Pilot_Selection.md) | [Phase_2C_Pilot_Selection.docx](Phase_02_Dataset_Preparation/Phase_2C_Pilot_Selection.docx) | 2026-12-22 | Phase 2B | 50 pilot files remain `pending_authorization` |
| **3A** | Extraction Dependencies Setup | Complete | Complete | [Phase_3A_Dependencies.md](Phase_03_Text_Extraction/Phase_3A_Dependencies.md) | [Phase_3A_Dependencies.docx](Phase_03_Text_Extraction/Phase_3A_Dependencies.docx) | 2026-12-22 | Phase 1, 2C | OCR model weights not downloaded yet; LibreOffice not installed |
| **3B** | Digital Text Extraction | **Verified** (LibreOffice `26.8.4.1`) | Updated (v1.2) | [Phase_3B_Digital_Extraction.md](Phase_03_Text_Extraction/Phase_3B_Digital_Extraction.md) | [Phase_3B_Digital_Extraction.docx](Phase_03_Text_Extraction/Phase_3B_Digital_Extraction.docx) | 2026-12-23 | Phase 3A | None (batched LO perf optimization queued for 3D/10) |
| **3C** | English PaddleOCR | Final corrective verification passed | Measured | [Markdown](Phase_03_Text_Extraction/Phase_3C_PaddleOCR.md) | [DOCX](Phase_03_Text_Extraction/Phase_3C_PaddleOCR.docx) | 2026-12-25 | Phase 3B | Project-owner approval and deployment evidence |
| **3D.1** | Common Document Schema | Implemented | Verified | [Markdown](Phase_03_Unified_Extraction/Phase_3D_1_Common_Document_Schema.md) | [DOCX](Phase_03_Unified_Extraction/Phase_3D_1_Common_Document_Schema.docx) | 2026-12-25 | Phase 3C | Owner review before 3D.2 |
| **3D.2** | Persistent Extraction Storage | Corrective pass verified | Updated | [Markdown](Phase_03_Unified_Extraction/Phase_3D_2_Persistent_Extraction_Storage.md) | [DOCX](Phase_03_Unified_Extraction/Phase_3D_2_Persistent_Extraction_Storage.docx) | 2026-12-25 | Phase 3D.1 | Independent audit and project-owner review |
| **3E** | Extraction Benchmarking | Not Started | Pending Phase | — | — | — | Phase 3D | — |
| **4–13** | Preprocessing → Multilingual Expansion | Not Started | Pending Phase | — | — | — | Sequential | — |

## Permanent Documentation Policy
See workspace rule [documentation-policy.md](../../.agents/rules/documentation-policy.md). Future phase directories (`Phase_04_Preprocessing/` through `Phase_13_Multilingual_Support/`) are populated **only** when their corresponding phases are implemented.

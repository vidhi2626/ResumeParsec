# ResumeParsec — Annotation Guidelines (v1.0 Draft)

> **Purpose:** Language-independent canonical entity definitions and span annotation rules for Label Studio and automated dataset mapping.

---

## 1. Canonical BIO Entity Labels

All labels are **language-independent**. Extracted values must always remain in the **original language of the resume** (never translated).

| Label | Description | Examples (EN / FR) |
|---|---|---|
| `PERSON_NAME` | Candidate's full name (exclude titles like *Mr.*, *Dr.*, *CV*) | `Jane Doe` / `Marie Curie` |
| `EMAIL` | Candidate's email address (skip recruiter/reference emails) | `jane@example.com` |
| `PHONE` | Candidate's phone number including country code if attached | `+91 98765 43210` |
| `URL` | LinkedIn, GitHub, portfolio, or personal website URL | `github.com/janedoe` |
| `LOCATION` | City, state, country, or region | `Austin, TX, USA` / `Lyon, France` |
| `JOB_TITLE` | Role, position, or designation | `Senior Software Engineer` / `Ingénieur logiciel` |
| `COMPANY` | Employer, client, or organization name (in experience context) | `Acme Corporation` |
| `DATE` | Employment, education, certification, or project date/range endpoints | `Jan 2021`, `Present`, `2019` |
| `DEGREE` | Academic degree or qualification | `B.Tech`, `M.Sc.`, `MBA` |
| `SPECIALIZATION` | Major, branch, or field of study | `Computer Science`, `Mechanical Engineering` |
| `INSTITUTION` | University, college, school, or training institute | `Anna University` |
| `ACADEMIC_SCORE` | GPA, CGPA, percentage, or honors score | `8.9/10`, `3.8 GPA`, `82%` |
| `SKILL` | Technical or soft skill, tool, framework, or methodology | `Python`, `Kubernetes`, `Project Management` |
| `CERTIFICATION` | Named professional certificate or license | `AWS Certified Solutions Architect` |
| `PROJECT_NAME` | Title of a specific project | `ResumeParsec` |
| `LANGUAGE` | Spoken/written human language | `English`, `French`, `Gujarati` |

### Fields Excluded from BIO NER
Long multi-sentence prose fields are **not** tagged as BIO token sequences:
- `professional_summary`
- `work_description`
- `project_description`
- `achievements`

These are captured at the **block/section level** via Section Classification + Relationship Extraction (see `relations.jsonl` in [DATASET_AND_TRAINING_PLAN.md](./DATASET_AND_TRAINING_PLAN.md)).

---

## 2. Core Span Annotation Rules

1. **Exact minimal spans:** Do not include leading/trailing whitespace, bullet characters, or trailing commas/periods.
   - Good: `Python`
   - Bad: `• Python,`
2. **Repeated entities:** Annotate **every valid occurrence** consistently throughout the document (e.g., tag `Python` both in Skills and inside an Experience bullet).
3. **No overlapping / nested spans:** Standard BIO token classification allows at most one label per character.
   - Example: `"B.Tech in Computer Science"` → tag `"B.Tech"` as `DEGREE` and `"Computer Science"` as `SPECIALIZATION`. Do **not** wrap the full phrase in a second overlapping span.
4. **Disambiguate by context:**
   - `"Google"` in *"Software Engineer at Google"* → `COMPANY`
   - `"Google Cloud Platform"` in Skills → `SKILL`
   - `"Python"` in Languages (spoken) vs Skills (programming) → `SKILL` (programming)
5. **Missing information:** Leave unannotated. Never invent, infer, or fabricate missing entities.
6. **Original language & script:** Annotate verbatim source text without transliteration, translation, or spelling correction.
7. **OCR artifacts:** If an OCR word is slightly garbled but unmistakably represents an entity, annotate the exact span present in `raw_text` and flag the document as `ocr_noisy` in metadata if severe.
8. **Dates:** Prefer annotating individual start/end date expressions (e.g., `Jan 2021` and `Present`) rather than including the separator (`-`, `to`, `–`).

---

## 3. Review Status Values

- `unreviewed` — imported or auto-generated, not yet checked by a human.
- `silver_reviewed` — auto-generated and spot-checked/corrected by a human.
- `verified` — fully checked against these guidelines (required for all **test** set records).
- `rejected` — corrupt, duplicate, or unusable record (excluded from training and evaluation).

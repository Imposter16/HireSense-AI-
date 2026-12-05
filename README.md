# HireSense AI

Local-first, single-user AI resume screening for HR professionals.

HireSense AI reads a job description, extracts its requirements, screens
text-based PDF resumes, and ranks candidates using deterministic keyword
matching plus an LLM fit assessment. Jobs, candidates, scores, notes and stored
PDFs stay in a local SQLite workspace. Results can be exported as UTF-8 CSV.

> **HireSense is an HR screening assistant, not an autonomous hiring decision
> system.** Every shortlist, rejection and hold decision must be made by a
> person.

This project is a pre-release MVP. Read [Limitations](#limitations) before using
it with real candidate data.

## Demo and screenshots

A complete demo needs no real candidate data. Use the fictional job description
and three fictional resumes in [`samples/`](samples/README.md):

1. Create the sample Backend Engineer job.
2. Screen the three sample PDFs.
3. Review the ranking, compare two candidates and open a profile.
4. Export the current filtered list or the full job list.

Screenshots are **not committed yet**. The planned set and a safe capture
workflow are in [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md). Once captured, they
will live in `docs/screenshots/` and be embedded here:

| Screen | Planned file |
| --- | --- |
| Dashboard | `docs/screenshots/dashboard.png` |
| Candidate ranking | `docs/screenshots/ranking.png` |
| Candidate comparison | `docs/screenshots/comparison.png` |
| Candidate profile | `docs/screenshots/profile.png` |
| CSV export | `docs/screenshots/csv-export.png` |
| Privacy & data | `docs/screenshots/privacy.png` |

## Features

- **Job management:** create, view, edit, archive, restore and delete jobs;
  paste a description or upload a `.txt`; per-job resume counts.
- **Resume screening:** multi-PDF upload, per-file validation, live states,
  partial-batch failure isolation, progress and retry-failed-only.
- **Duplicate handling:** identical PDFs are skipped before the LLM; probable
  candidate duplicates from normalized email/phone are flagged for HR review.
- **Deterministic scoring:** whole-phrase keyword matching, an experience
  penalty and a stable final-score formula. The model never controls the final
  rank alone.
- **Candidate ranking:** search, review-status and score-range filters, sorting,
  manual review actions and comparison selection.
- **Candidate comparison:** two or three candidates from one job, side by side,
  using saved fields only.
- **Candidate profiles:** extracted details, evidence-backed professional
  employment history, experience uncertainty, matched/missing skills, score
  components, AI explanation, HR notes and a local PDF download.
- **CSV reporting:** export the full job list or the current filtered list as
  UTF-8 CSV.
- **Privacy controls:** explicit consent before any provider request, confirmed
  candidate/job/all-data deletion, and a Privacy & data screen.
- **BYOK:** every user supplies their own Groq API key; no maintainer key is
  included.
- **Offline test suite:** PDFs are generated and the provider is mocked.

## Architecture

```text
Streamlit pages (src/hiresense/ui/)
  dashboard | jobs | screening | candidates | privacy
                         |
                         v
Service layer (src/hiresense/services/)
  job_service        validation, archive/delete rules
  screening_workspace upload validation, duplicates, batch orchestration
  screening_service  JD extraction, resume analysis, result assembly
  ranking_service     ranking/profile reads, filters, review writes
  export_service      CSV generation
  score_service       deterministic keyword/final score
  pdf_service         text extraction and limits
  llm_service         provider interface, retries, usage counters
                         |
                         v
HireSenseStore (store.py) -> repositories.py -> SQLite
                            -> ResumeStorage  -> uploads/<sha256>.pdf
```

Design rules:

- UI files render only. Business rules and SQL live in services and
  repositories.
- The LLM sits behind `LLMProvider`, so another provider can be added without
  changing scoring, the CLI or the UI.
- SQLite access uses parameterized queries and short-lived connections.
- Stored PDFs are content-addressed and resolved only inside the configured
  data directory.
- Review status and notes are separate from AI scores; changing them never
  rewrites a screening result.

### Screening data flow

1. A job description becomes structured must-have/nice-to-have requirements and
   is saved locally.
2. Each PDF is validated locally (type, size, page limit, encryption, readable
   text). Identical PDFs already screened for the job are skipped.
3. After explicit consent, extracted resume text is sent to Groq. The PDF file
   itself is not uploaded.
4. The model returns candidate details, an experience estimate, an employment
   history with verbatim evidence and a 0-100 fit score.
5. Python computes the keyword score and final score. Entries whose evidence is
   not found verbatim in the resume are dropped.
6. The candidate, PDF metadata, score components and history are saved in
   SQLite.
7. Ranking, profiles, comparison and CSV export read only from SQLite.

### Score components

- **Keyword score:** deterministic whole-phrase matching of the job's
  must-have and nice-to-have skills against resume text.
- **LLM fit score:** a 0-100 assessment generated by Groq. It can be wrong,
  overconfident or influenced by resume wording.
- **Final score:** `0.7 × keyword + 0.3 × LLM`, multiplied by `0.85` when the
  experience estimate is below the job's minimum.
- **Experience estimate:** AI-extracted, labelled with uncertainty; never
  inferred from age or graduation year.

## Prerequisites

- **Python 3.13+**
- **[uv](https://docs.astral.sh/uv/)** for dependency and environment management
- **A Groq API key** (free tier available at
  <https://console.groq.com/keys>) for screening. Tests do not need a key.
- Internet access when screening resumes. Everything else works locally.
- Text-based PDFs. Scanned/image-only PDFs are not supported because HireSense
  does not perform OCR.

## Setup

Clone your fork (or the upstream repository) and enter the project folder:

```bash
git clone <repository-url>
cd Resume_parser
```

### Windows PowerShell

```powershell
Copy-Item .env.example .env
notepad .env                  # paste your own Groq key and save
uv sync
uv run hiresense --test-connection
uv run streamlit run app.py
```

Prefer a session-only key instead of `.env`:

```powershell
$env:GROQ_API_KEY = "your_own_groq_api_key"
uv sync
uv run streamlit run app.py
```

Optional custom data location:

```powershell
$env:HIRESENSE_DATA_DIR = "D:\hiresense-data"
```

If PowerShell blocks virtual-environment activation, do not activate it; the
`uv run ...` commands above work without activation. If `uv` is not installed,
follow the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

### macOS and Linux

```bash
cp .env.example .env
${EDITOR:-nano} .env          # paste your own Groq key and save
uv sync
uv run hiresense --test-connection
uv run streamlit run app.py
```

Or use a shell-local key:

```bash
export GROQ_API_KEY="your_own_groq_api_key"
uv sync
uv run streamlit run app.py
```

Optional custom data location:

```bash
export HIRESENSE_DATA_DIR="$HOME/.local/share/hiresense"
```

### Bring your own Groq key (BYOK)

This repository never contains a maintainer key. Provide your own key in one of
these ways, in priority order:

1. **Session-only field (UI):** the password-masked field on the Screening
   screen keeps the key in memory for the current session and never writes it
   to disk.
2. **`.env` file:** copy `.env.example` to `.env` and set
   `GROQ_API_KEY=...`. `.env` is gitignored.
3. **Environment variable:** `GROQ_API_KEY` in your shell or service manager.
4. **Streamlit secrets:** `GROQ_API_KEY` in
   `.streamlit/secrets.toml`, which is gitignored.

Keys are read lazily, only when a provider client is built. They are never
printed, logged, written to SQLite or included in CSV files. Revoke a key you
believe has leaked in the Groq console.

### Run command

```bash
uv run streamlit run app.py
```

Open the local URL printed in the terminal (usually
<http://localhost:8501>). The workspace starts with guided empty states if the
database is empty.

Command-line screening still works:

```bash
# Put PDFs in resumes/ and a description in jd.txt, then:
uv run hiresense

# Test the key/model without screening:
uv run hiresense --test-connection

# Automation only: skip the confirmation prompt
uv run hiresense --yes
```

The CLI asks you to type `yes` before resume text is sent to Groq. It prints
names, scores and explanations, but not email addresses or phone numbers.

## HR workflow

1. **Create a job.** Add a title, description, must-have and nice-to-have
   skills, optional location/type and minimum experience.
2. **Screen resumes.** Choose the job, drop in text-based PDFs, inspect file
   names, sizes and validation states, read the provider disclosure, tick
   consent and confirm.
3. **Watch the batch.** Files move through Queued, Processing, Completed,
   Failed and Duplicate states. One failure does not stop the rest. Retry sends
   only failed resumes.
4. **Rank candidates.** Search, filter by status or score range, sort, and
   shortlist, reject, hold or mark for review. These actions never change AI
   scores.
5. **Compare two or three candidates.** The comparison shows saved experience,
   skills, score components and review status. It is not a recommendation.
6. **Open a profile.** Check extracted details, evidence-backed employment
   history, experience uncertainty, matched/missing skills, score components
   and the AI explanation. Add notes or change the manual status.
7. **Export a CSV.** Choose the current filtered list or the full job list.
8. **Clean up.** Delete individual candidates/jobs or clear all local data from
   Privacy & data when the hiring process is over.

HireSense never rejects a candidate automatically.

## CSV export

On the Candidate Ranking screen, choose:

- **Current filtered list** — respects the active search, status and score
  filters.
- **Full job list** — every saved candidate result for the selected job.

The scope and row count are shown above the download button. If the chosen
scope is empty, an explanatory message appears instead of a download.

The file is generated locally with Python's `csv` module and encoded as UTF-8
without a BOM. Columns:

`candidate_name`, `email`, `phone`, `experience_years`, `keyword_score`,
`llm_score`, `final_score`, `matched_skills`, `missing_skills`,
`review_status`, `explanation`.

Commas, double quotes and newlines inside fields are quoted correctly. Resume
text, stored file paths, HR notes, API keys and duplicate internals are **not**
exported. CSV exports contain candidate personal data; handle and delete them
appropriately. Excel/XLSX and spreadsheet styling are deliberately unsupported.

## Configuration

All settings are optional except `GROQ_API_KEY`.

| Variable | Default | Purpose |
| --- | --- | --- |
| `GROQ_API_KEY` | — (required for screening) | Your own Groq API key |
| `GROQ_MODEL` | `openai/gpt-oss-120b` | Model used for extraction and scoring |
| `HIRESENSE_DATA_DIR` | `<repo>/data` | SQLite database and stored PDFs |
| `HIRESENSE_MAX_BATCH_SIZE` | `25` | Maximum resumes per batch |
| `HIRESENSE_MAX_PDF_BYTES` | `10485760` (10 MB) | Per-file PDF size limit |
| `HIRESENSE_MAX_PDF_PAGES` | `10` | Per-file page limit |
| `HIRESENSE_MAX_RESUME_CHARS` | `12000` | Resume text sent per request |
| `HIRESENSE_REQUEST_DELAY_SECONDS` | `1.0` | Delay between resumes |
| `HIRESENSE_MAX_RETRIES` | `3` | Retries for transient failures |
| `HIRESENSE_BACKOFF_BASE_SECONDS` | `1.0` | First backoff step |
| `HIRESENSE_BACKOFF_MAX_SECONDS` | `20.0` | Backoff cap |
| `HIRESENSE_RETRY_AFTER_MAX_SECONDS` | `60.0` | Cap on provider `Retry-After` |
| `HIRESENSE_REQUEST_TIMEOUT_SECONDS` | `60.0` | Per-request timeout |

Requests are made one at a time. App-side delays and batch limits do **not**
increase your Groq quota.

## Rate limits and troubleshooting

Groq's limits depend on your account, model and plan. Check the current docs:

- Rate limits: <https://console.groq.com/docs/rate-limits>
- Models: <https://console.groq.com/docs/models>
- Structured outputs: <https://console.groq.com/docs/structured-outputs>

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| `No Groq API key was found` | No key in session, `.env`, environment or secrets | Add your own key; never commit it |
| `Groq rejected your API key` (401/403) | Revoked, deleted or truncated key | Copy a fresh key from the Groq console |
| Rate limit or quota reached (429) | Provider quota for your account/model | Wait, then retry only failed resumes; check current limits |
| Timeout or connection error | Network, VPN, firewall or provider latency | Check connectivity, then retry failed resumes |
| Temporary 5xx from Groq | Provider-side problem | Retry in a moment; already-screened resumes are not resent |
| `model ... is not available` | Model removed or not enabled for your account | Set `GROQ_MODEL` to a model you can access |
| `did not match the expected format` | Malformed structured output | Retry once, or switch to a model with structured-output support |
| PDF fails with “no readable text” | Scanned/image-only PDF | Export a text-based PDF; HireSense does not use OCR |
| Encrypted or corrupt PDF | Password-protected or invalid file | Re-export the PDF without a password |
| Batch limit message | More files than `HIRESENSE_MAX_BATCH_SIZE` | Split the batch or raise the limit if quota allows |
| Workspace cannot open | Data folder not writable | Check `HIRESENSE_DATA_DIR` permissions or choose another folder |
| `streamlit` not found | Environment not activated | Use `uv run streamlit run app.py` |
| PowerShell blocks activation | Execution policy | Keep using `uv run ...` without activating the venv |
| Excel shows odd characters in CSV | Excel's default encoding | Import as UTF-8; Excel-specific formats are out of scope |

Failed PDFs are not retryable in the UI because retrying the same unreadable
file cannot succeed. Provider failures are retryable, for example after fixing
a key.

## Data storage, deletion and privacy

Everything is stored under one local directory, `HIRESENSE_DATA_DIR`
(default `data/`, gitignored):

```text
data/
    hiresense.db          SQLite database (schema version 3)
    uploads/<sha256>.pdf  Content-addressed PDF blobs
```

- PDFs are named by their SHA-256 hash. Identical bytes are stored once.
- Stored paths are relative and resolved only inside the data directory;
  traversal attempts are rejected. PDFs are never served from a public/static
  folder. The only way to open one is the explicit profile download.
- Original filenames are reduced to a safe basename before storage.
- `.gitignore` excludes `.env`, `.streamlit/secrets.toml`, `data/`, `uploads/`,
  `resumes/`, `reports/`, `exports/`, `jd.txt`, `*.csv`, `*.pdf`, `*.db` and
  `*.log`. `.env.example` remains tracked; `samples/resumes/*.pdf` is the only
  PDF exception.

Persisted tables:

| Table | Contents |
| --- | --- |
| `jobs` | Title, description, requirements, minimum experience, location/type, archive state |
| `candidates` | Name, normalized email/phone, review status, HR notes |
| `resume_files` | Original filename, safe relative path, SHA-256, size, page count |
| `screening_results` | Score components, matched skills, AI explanation, employment history and extraction marker |
| `duplicate_decisions` | HR decisions to link or ignore a duplicate pair |

### What leaves this machine

- **Only after confirmation**, extracted resume text is sent to Groq for
  analysis. The PDF itself is not uploaded.
- Groq's retention and privacy terms apply to the text they receive. Only
  upload resumes you are permitted to process.
- HireSense sends no analytics or telemetry anywhere else.
- API keys stay in memory, `.env`, the environment or Streamlit secrets. They
  are not logged, stored in SQLite or exported.
- Error messages contain file names and provider status, never full resume
  contents or keys.

### Deletion

Every deletion requires explicit confirmation:

- **Candidate profile → Delete candidate:** removes the candidate, screenings
  and any PDF blob no longer referenced by another candidate.
- **Job record → Delete:** removes the job and its screening results; candidate
  records and PDFs are kept.
- **Privacy & data → Delete all local data:** removes all candidates, jobs,
  results, notes and stored PDFs.

The store API exposes the same operations with `confirm=True`. Exported CSVs and
copies of resumes kept elsewhere are not deleted by the app. Delete them
yourself when the process is over, and use synthetic resumes for demos and
issues.

## Responsible AI

HireSense deliberately limits what it scores:

- It does **not** score religion, caste, race, ethnicity, gender, disability,
  age, marital status, political views, nationality or other protected or
  sensitive attributes.
- Contact details are stored for HR records only and are never a fit signal.
- Experience is not inferred from age or graduation year.
- Only professional employment is stored as employment history. Internships,
  academic projects and education are excluded.
- Missing skills mean “the skill text was not found in the resume”, not that the
  candidate lacks the skill.
- Uncertainty is visible: the experience estimate carries a confidence label
  and explanation, and scores are always shown as separate components.
- Human review and manual status control are always available.

Prompt guardrails reduce risk but cannot prove that a language model ignored
every sensitive attribute internally. Keyword matching can miss synonyms, and
LLM judgments can be biased or incorrect. Review the evidence yourself.

## Limitations

- Only text-based PDFs are supported. Scanned/image-only PDFs are skipped.
- Keyword matching is whole-phrase and case-insensitive. Aliases such as
  `React.js` vs `React` are not normalized.
- `fit_score` is trusted from the model within the prompt's 0-100 instruction;
  protected-attribute exclusion is prompt-enforced, not independently audited.
- The experience estimate and employment history are AI-extracted. Only
  employment history with a verbatim resume quote is stored.
- Review status and notes are stored per candidate, not per job. A candidate
  screened against several jobs shares one status.
- Employment history is captured only for screenings saved with schema version
  3 or later. Older results show “not captured” and can be re-screened.
- Scores are not recalculated when a job's skills change. Missing skills are
  derived from the stored matches against the job's current must-have list.
- Comparison supports two or three candidates from one job only.
- CSV is the only report format. There is no Excel/XLSX export or styling.
- Inline PDF preview depends on Streamlit's optional `streamlit[pdf]`
  component. Download works without it.
- The job description uploader accepts `.txt` only.
- The SQLite store is designed for a single local user, not concurrent teams.

## Roadmap

1. Keyword alias normalization.
2. Sample synthetic resume walkthrough and automated screenshot generation.
3. Per-job review statuses instead of one global status per candidate.
4. Configurable CSV column selection.
5. Optional screenshot/GIF demo in the README.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

Quick checklist:

- Use synthetic data only; never commit resumes, `.env`, databases, uploads or
  reports.
- Keep UI thin and business logic in `src/hiresense/services/`.
- Preserve the consent gate, deletion confirmations and manual review controls.
- Run `uv run pytest` before opening a pull request.
- Follow [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md) for any UI captures.

## License

MIT License. See [LICENSE](LICENSE).

Copyright (c) 2026 Imposter16.

## Project layout

```text
app.py                     Streamlit entry point
src/hiresense/
    config.py              settings, paths, BYOK key resolution, data dir
    errors.py              friendly domain errors
    cli.py                 command-line screening
    db.py                  SQLite connections and schema migrations
    repositories.py        parameterized queries
    store.py               local store facade and confirmed deletions
    normalization.py       email/phone normalization
    schemas/               Pydantic models
    services/              scoring, LLM, PDF, jobs, ranking, export, storage
    ui/                    dashboard, screening, candidates, jobs, privacy
tests/                     offline tests with synthetic PDFs and mocked LLM
samples/                   fictional job description and resumes
docs/SCREENSHOTS.md        safe screenshot and demo checklist
```

## Tests

```bash
uv run pytest
```

The suite never calls Groq and never needs an API key. Provider responses and
errors are mocked, including HTTP 429 rate limits, timeouts, 5xx errors, an
invalid key and malformed structured output. Privacy tests cover filename
sanitization, contact-detail independence from scores, `.gitignore` coverage and
confirmed deletion through the UI.

# Contributing to HireSense AI

Thanks for helping improve HireSense. This project is an HR screening
assistant, so privacy and responsible use matter as much as code quality.

## Ground rules

- Be respectful and constructive.
- **Never submit real resumes, candidate details, API keys, `.env` files,
  databases, uploads or exported reports** in issues, pull requests, tests or
  screenshots. Use `samples/` or create new synthetic data.
- Do not weaken privacy, consent or deletion behaviour to make a test pass.
- Discuss large changes in an issue first so we can agree on scope.

## Development setup

Requirements: Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/<your-fork>/Resume_parser.git
cd Resume_parser
uv sync
uv run streamlit run app.py
```

You do **not** need a Groq API key to run the test suite. For manual screening,
copy `.env.example` to `.env` and add your own key, or use the session-only key
field on the Screening screen. `.env` is gitignored.

## Tests

```bash
uv run pytest
```

The suite is offline: PDFs are generated locally and the Groq provider is
mocked. Add tests for new behaviour, including failure paths. Do not skip,
delete or loosen tests just to make a change pass.

Useful focused runs:

```bash
uv run pytest tests/test_llm_service.py -q
uv run pytest tests/test_app_smoke.py -q
uv run pytest tests/test_privacy.py -q
```

## Project conventions

- Keep Streamlit pages thin. Business rules, SQL and provider calls belong in
  `src/hiresense/services/` or the repositories.
- Use Pydantic models for structured data and parameterized SQL only.
- Keep the LLM behind `LLMProvider`; do not import Groq SDK types into the UI.
- Never log, print or export resume text, contact details, API keys or secrets.
- Uploaded PDFs must stay inside `HIRESENSE_DATA_DIR`; stored filenames are
  content hashes.
- CSV is the only report format. Excel/XLSX and spreadsheet styling are out of
  scope.
- Preserve the consent gate before any provider request and the manual review
  status controls.
- When changing scoring, document the effect on the formula, score components
  and README.

## Pull requests

1. Fork the repository and create a focused branch.
2. Make the change with tests and documentation.
3. Run `uv run pytest` and report the result in the PR.
4. Explain any privacy, security or scoring implications.
5. Confirm the PR does not contain secrets, real candidate data or generated
   reports.

Small, reviewable PRs are much easier to merge than broad rewrites.

## Commit messages

Use a short imperative subject, for example:

```
Add confirmed job deletion to the job detail screen
```

Add a body when the reason is not obvious. Do not include secrets or personal
data in commit messages.

## Reporting bugs

Include:

- the command or screen,
- the Python and Streamlit versions,
- the error message **with any keys, names, emails and phone numbers removed**,
- a synthetic reproduction if possible.

For a security issue, do not post API keys or candidate data publicly. Revoke a
leaked Groq key immediately in the Groq console, then use a private GitHub
security advisory if the repository has one enabled.

## Screenshots and demos

Follow [docs/SCREENSHOTS.md](docs/SCREENSHOTS.md). Use the fictional data in
`samples/` only. Never capture a real workspace, `.env`, browser profile or
local file path.

## License

HireSense AI is released under the MIT License. See [LICENSE](LICENSE).
By contributing, you agree that your contribution may be distributed under
the same license. Do not copy third-party code with an incompatible license
into the project.

# Screenshot and demo checklist

No screenshots are committed yet. Use this checklist before the first public
release or a README refresh.

## Safety first

- [ ] Use only the fictional data in `samples/` (or new synthetic data).
- [ ] No real names, email addresses, phone numbers, employers or resume text.
- [ ] No API keys, `.env`, Streamlit secrets or browser password manager.
- [ ] No local filesystem paths, usernames, hostnames or taskbar icons.
- [ ] No real database, exports or uploads visible.
- [ ] Crop browser chrome unless it adds context; close unrelated tabs.

## Capture settings

- Desktop: 1440 × 900, light theme, browser zoom 100%.
- Mobile: 390 × 844, light theme, browser zoom 100%.
- Format: PNG, compressed, no transparency needed.
- Save under `docs/screenshots/` using the filenames below.
- Add meaningful alt text in the README when the images are added.

## Required screenshots

| Filename | Screen | What to show |
| --- | --- | --- |
| `dashboard.png` | Dashboard | Seeded workspace with metrics and recent activity |
| `jobs.png` | Job Management | One active job with requirements |
| `screening-review.png` | Screening | Selected files, validation states and consent disclosure (no key visible) |
| `ranking.png` | Candidate Ranking | At least three fictional candidates, scores and filters |
| `comparison.png` | Candidate comparison | Two or three candidates side by side |
| `profile.png` | Candidate Profile | Score components, evidence-backed history and review controls |
| `csv-export.png` | Candidate Ranking | Export scope and Download CSV button |
| `privacy.png` | Privacy & data | Data location, responsible-use summary and deletion controls |
| `mobile-ranking.png` | Candidate Ranking (mobile) | Responsive table or current mobile layout |

## Demo script

1. Start the app and create a job using `samples/job_description.txt`.
2. Set must-have skills to Java, SQL, REST APIs, Git and nice-to-have skills to
   Docker, AWS, PostgreSQL; minimum experience 2 years.
3. Screen the three PDFs in `samples/resumes/`.
4. Capture the screening review and summary screens.
5. Open Candidate Ranking and capture the table and filters.
6. Select two candidates for comparison and capture the comparison.
7. Open a profile and capture the evidence, scores and review controls.
8. Capture the CSV export scope panel. Do not download or show a real file.
9. Open Privacy & data and capture the data-handling section.
10. Repeat the ranking capture at mobile width.

## Before publishing

- [ ] Images are in `docs/screenshots/` and referenced by the README.
- [ ] Alt text describes the screen rather than repeating the caption.
- [ ] No screenshot exposes a real person or a secret.
- [ ] The demo data still loads with the current app version.
- [ ] README screenshot table matches the committed filenames.

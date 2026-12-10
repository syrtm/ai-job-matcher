# AI Job Matcher

![AI Job Matcher overview](docs/overview.png)

A personal job-search data pipeline: it collects job postings from several sources, filters and scores them against a structured CV dataset, and generates tailored CVs and cover letters with an LLM. A verification layer stops the model from inventing experience.

I built it for my own job search as a new graduate. Over five weeks it processed **17,500+ postings** and tracked **280+ applications**. It runs every weekday morning on a scheduler.

> The code was written with AI coding tools (Claude Code). The problem definition, data model, business rules and verification logic are mine, and every rule in the code comes from a real failure I saw in the output.

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        A1[ATS APIs<br/>Greenhouse · Lever · Ashby<br/>Workable · SmartRecruiters · Recruitee]
        A2[Email job alerts<br/>IMAP]
        A3[Graduate-program sites<br/>Techcareer · Youthall · Coderspace]
        A4[Manual / browser finds<br/>main.py ingest]
    end

    subgraph Ingest["Ingest & filter (src/daily.py)"]
        B1[Normalize to Posting]
        B2[Deduplicate<br/>seen_jobs.json]
        B3[Rule filters<br/>experience years · visa · remote scope<br/>repost detection · closed postings]
        B4[Relevance scoring<br/>top N → candidates.json]
    end

    subgraph Generate["Generate & verify"]
        C1[(cv_ground_truth.json<br/>facts + ownership levels)]
        C2[LLM tailoring<br/>Claude API · structured output]
        C3{Verification<br/>ownership · numbers · undeclared skills}
        C4[ATS keyword score<br/>tailored vs. base CV]
        C5[PDF render<br/>HTML → headless Chrome]
    end

    subgraph Track
        D1[(basvurular.csv<br/>application tracker)]
        D2[Flask dashboard<br/>today · funnel · follow-ups]
    end

    A1 & A2 & A3 & A4 --> B1 --> B2 --> B3 --> B4
    B4 --> C2
    C1 --> C2 --> C3
    C3 -- fails --> C2
    C3 -- passes --> C4 --> C5 --> D1 --> D2
```

## Design decisions

**1. A ground-truth layer instead of trusting the prompt.**
Every CV fact lives in `cv_ground_truth.json` with an *ownership level*: `dogrudan` (I did it), `ortak` (team effort), `destek` (I supported), `gozlem` (I observed). `src/ownership.py` maps each generated bullet back to its closest source bullet and rejects verbs the source doesn't support. A "supported" item can't become "led", and a team item must keep "co-" or "with a team". If a bullet fails, no PDF is produced.

**2. Numbers must exist in the source.**
`src/tailor.py` extracts every number from the generated text, normalizes Turkish and English formats (`17.000` ≈ `17,000`, `1,5` ≈ `1.5`), and fails the CV if any number isn't in the ground truth. Skills I listed as "not yet proven" (`beyan_cv_disi`) are blocked everywhere.

**3. ATS score is transparent, not a black box.**
Score = Σ weight(matched keywords) / Σ weight(all keywords) × 100. Keyword weights come from where they appear in the posting (requirements = 3, responsibilities = 2, nice-to-have = 1). Missing keywords stay in the list, so the score stays honest. It's for comparing two CVs for the same posting, not a universal grade.

**4. Rules come from observed failures.**
Filters are dated and explained in code comments. For example: titles using decorative Unicode slipped past the title filter, so text is NFKC-normalized. A "Jr. Product Analyst" posting asking for 3 years was being dropped, so explicit Junior titles get a stretch band of up to 3 years. Reposted listings looked new, so they are detected through monotonic posting IDs.

**5. Visa and remote classification.**
Postings outside Türkiye are labelled `sponsor` / `conditional` / `blocked` / `unknown` with regex rules over the description. Remote postings are scoped (`worldwide`, `EMEA`, `US-only`…). Only reachable postings move on.

## Stack

Python 3.11 · Anthropic API (structured output via Pydantic models) · Flask · vanilla JS · headless Chrome for PDF · Windows Task Scheduler for the daily run. No database: JSON and CSV files, kept on purpose so they are easy to inspect and edit in Excel.

## Repository layout

| Path | What it does |
|---|---|
| `main.py` | CLI: `daily`, `tailor`, `letter`, `render-cv`, `verify-cv`, `track`, `ingest`, `ats-add`, `email-alerts` |
| `src/daily.py` | Orchestrates sources, filters, dedup and ranking |
| `src/ats_scan.py` | Public ATS job-board APIs |
| `src/email_alerts.py` | Reads job-alert emails over IMAP (read-only) |
| `src/sources.py`, `src/programs_scan.py` | Other boards and graduate programs |
| `src/linkedin_scan.py` | `Posting` model, visa/remote classifiers, repost detection (network access removed, see below) |
| `src/evaluator.py`, `src/models.py` | LLM calls with typed outputs |
| `src/ownership.py`, `src/tailor.py` | Verification and ATS scoring |
| `src/render_cv.py`, `src/letter.py` | HTML/PDF rendering for CVs and cover letters |
| `src/tracker.py` | Application tracker and follow-up logic |
| `app.py`, `web/index.html` | Local dashboard (only accepts localhost / Tailscale addresses) |
| `warehouse/` | DuckDB + dbt analytics layer on the pipeline's outputs: 9 models, 18 tests, findings in [`warehouse/README.md`](warehouse/README.md) |

## Run it

```bash
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Linux/macOS: .venv/bin/pip
cp .env.example .env                                    # ANTHROPIC_API_KEY, optional Gmail app password
cp data/cv_ground_truth.example.json data/cv_ground_truth.json
cp data/profile.example.json data/profile.json
python main.py render-cv            # → outputs/cv/<name>_CV.pdf from the example candidate
python main.py daily                # scan sources → outputs/daily/<date>/candidates.json
python app.py                       # dashboard at http://127.0.0.1:8765
```

PDF rendering needs Google Chrome (`CHROME_BIN` to override the path). `data/`, `outputs/` and `jobs/` are git-ignored: personal data never enters the repo.

## What is not in this public version

- **LinkedIn scraping.** My personal setup read LinkedIn's guest job endpoints. Automated access breaks LinkedIn's Terms of Service, so this version has no network access there: `search()` returns nothing. The classification logic is still included.
- **My data.** CV, applications, generated documents and salary settings are excluded. The example candidate is fictional.

Code comments are in Turkish, because the tool was built for the Turkish job market first.

# Job-Search Data Warehouse (DuckDB + dbt)

An analytics layer on top of the job-search pipeline in this repo. It turns application records, daily scan logs and ATS scores into tested, documented models that answer one question: **which channels, listings and CV gaps actually drive responses?**

## Architecture

```
local files (csv/json) ──load_raw.py──► raw.*  ──dbt──► staging.* (views) ──dbt──► marts.* (tables)
                           extract + load            rename, type, dedupe          business questions
```

| Layer | Rule |
|---|---|
| `raw` | Loaded as-is, every column text. No business logic. |
| `staging` (`stg_*`) | One source table → one model. Rename, cast types, derive flags, deduplicate. No joins. |
| `marts` (`fct_*`, `mart_*`) | Joins and metrics. One mart answers one business question. |

**9 models · 18 data tests · 1 seed** (`dbt build` → 28/28 passing)

## Models

| Model | What it does |
|---|---|
| `stg_applications` | Types dates and scores, maps free-text sources to channels (`source_channel`) and markets to 4 groups (`market_group`), derives applied / viewed / positive / rejected flags. |
| `stg_candidates` | Extracts applicant counts from text ("Over 200 applicants" → 200) and keeps the first sighting of each listing with `qualify row_number() over (partition by job_url order by scan_date) = 1`. |
| `stg_ats_scores` | One ATS score per CV (latest wins), with `uplift = score − base_score`. |
| `stg_daily_scans`, `stg_eliminations` | Daily scan stats and elimination reasons. |
| `fct_applications` | One row per application: application + ATS score + listing data via **left joins** (inner joins would silently drop applications without listing records). Guarded by a `unique` test against join fan-out. |
| `mart_channel_funnel` | Applications, views, positive responses and rejections by channel × market. |
| `mart_missing_keywords` | Unnests each CV's missing-keyword list and normalizes spelling variants with the `keyword_synonyms` seed ("a/b tests", "a/b testing" → "a/b test"). |
| `mart_scan_health` | Pivots elimination reasons into columns and flags days where the first scan pass skipped or timed out searches. |

## Power BI dashboard

The marts are exported with `export_marts.py` and modeled in Power BI Desktop: channel funnel, closure rate by listing age (DAX measures with `CALCULATE` / `DIVIDE` and a calculated age-bucket column), top-10 missing skills (Top N filter) and daily scan health.

![Skill gaps and scan health (excerpt)](powerbi/dashboard.jpg)

*Excerpt; KPI and channel views are kept private.*

The `.pbix` file contains company names and is not committed.

## What it changed

- **Listing age:** older listings were far more likely to close before I could apply than listings in their first few days, so the scanner now prioritizes the first 3 days.
- **Skill gaps:** after normalizing synonyms with the seed, A/B testing turned out to be the most frequent missing skill (ahead of Power BI), which led to adding event tracking and a pricing A/B test to another project.
- **Metric caveat:** `had_gaps` measures the first scan pass only; recovery runs that fill those gaps are not logged here, so the flag is not the same as lost coverage.

## Run it

Raw inputs are the main app's local files (`data/basvurular.csv`, `data/seen_jobs.json`, `outputs/daily/*/candidates.json`, `outputs/cv/*.score.json`). They contain personal data and are not in the repo; run the app with your own data first.

```powershell
python -m venv .venv-dbt
.venv-dbt\Scripts\pip install dbt-duckdb
.venv-dbt\Scripts\python warehouse\load_raw.py
cd warehouse
..\.venv-dbt\Scripts\dbt build --profiles-dir .
..\.venv-dbt\Scripts\dbt docs generate --profiles-dir .
..\.venv-dbt\Scripts\dbt docs serve --profiles-dir .
```

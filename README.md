# Budapest District Speed-Limit Monitor

This project monitors official Budapest district websites for news about speed-limit changes and related traffic-calming policies, then writes newly matched links to a local Excel workbook.

## What it does

- Crawls the 23 district municipality domains listed in `config/district-sources.json`
- Discovers likely news sections and district-operated news portals from each homepage
- Prefilters articles with Hungarian traffic and speed-limit keywords
- Uses the OpenAI Responses API for relevance review when `OPENAI_API_KEY` is available
- Deduplicates articles across runs
- Regenerates `C:\00PROJECTS\AI_AGENTS\BUDAPEST_SPEED.xlsx` with all stored results in the `links` worksheet

## Requirements

- Python 3.14 at `C:\Users\mesterha\AppData\Local\Programs\Python\Python314\python.exe`
- Scrapy installed in that Python 3.14 environment
- Windows PowerShell 5.1+ for the convenience wrapper
- Network access to the target websites
- Optional but recommended: `OPENAI_API_KEY` environment variable for model review

## Files

- `scripts/Run-BudapestSpeedMonitor.ps1`: PowerShell wrapper that launches Python 3.14
- `scripts/run_budapest_speed_monitor.py`: Python entrypoint for a monitoring run
- `src/budapest_speed_monitor.py`: crawler, filtering, state, and workbook generation logic
- `config/monitor.settings.json`: schedule and runtime configuration
- `config/district-sources.json`: official district source registry
- `data/state.json`: created on first successful run, stores seen URLs and rows
- `tests/test_monitor.py`: lightweight local test suite

## Run manually

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Run-BudapestSpeedMonitor.ps1
```

Or run Python directly:

```powershell
& 'C:\Users\mesterha\AppData\Local\Programs\Python\Python314\python.exe' .\scripts\run_budapest_speed_monitor.py
```

Historical backfill for the last 365 days:

```powershell
& 'C:\Users\mesterha\AppData\Local\Programs\Python\Python314\python.exe' .\scripts\run_budapest_speed_monitor.py --mode backfill
```

## Environment variables

```powershell
$env:OPENAI_API_KEY = "sk-..."
```

Without `OPENAI_API_KEY`, the script still stores keyword matches, but `model_decision` is set to `keyword_only`.

Default weekly runs use `lookback_days_recent`. One-time history collection uses `lookback_days_backfill`.

The crawler now uses Scrapy for source discovery and article fetching.

## Source registry shape

Each source can define:

- `official_url`: canonical homepage or main official site
- `seed_urls`: curated news/article listing pages to crawl first
- `extra_urls`: additional district-operated or related news sources

The Scrapy crawler now follows internal links under the configured source hosts, so matches can be found on deeper subpages even when the article title itself is not strongly keyworded.

## Run tests

```powershell
& 'C:\Users\mesterha\AppData\Local\Programs\Python\Python314\python.exe' -m unittest discover -s .\tests -p "test_*.py"
```

## Output columns

- `run_date`
- `district`
- `source_site`
- `article_title`
- `article_url`
- `published_date`
- `matched_terms`
- `model_decision`
- `reason`

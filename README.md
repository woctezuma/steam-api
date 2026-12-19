# Steam API

[![Build status](https://github.com/woctezuma/steam-api/actions/workflows/python-package.yml/badge.svg?branch=master)](https://github.com/woctezuma/steam-api/actions/workflows/python-package.yml)
[![Code coverage](https://codecov.io/gh/woctezuma/steam-api/branch/master/graph/badge.svg)](https://codecov.io/gh/woctezuma/steam-api)

This repository contains Python tools to download, aggregate, and analyze data from the Steam store and SteamSpy. Python 3.11 or newer is required.

## Installation

Install the runtime tools and visualization dependencies from a checkout:

```bash
python -m pip install --upgrade pip==26.3.1
python -m pip install --requirement requirements.txt
```

For downloading and aggregation without the visualization stack, install only the core project:

```bash
python -m pip install . --constraint constraints.txt
```

For development, install the runtime, visualization, and pinned development tools:

```bash
python -m pip install --requirement requirements-dev.txt
```

`constraints.txt` locks direct and transitive dependency versions. `pyproject.toml` defines core, `viz`, and `dev` extras, so the core test suite can run without NumPy, Matplotlib, SciPy, scikit-learn, or UMAP.

## Workflow

Run the commands from a checkout, or use the installed console scripts from any directory with explicit paths.

### 1. Download the Steam catalog

```bash
steam-catalog --data-dir data
```

The catalog is cached as `data/YYYYMMDD_steam_catalog.json`, using a UTC date. Existing valid caches are reused; empty or malformed caches are rejected.

### 2. Download app details

```bash
steam-spy --data-dir data --limit 100
steam-spy --data-dir data --app-id 620
steam-spy --data-dir data --app-id 620 --overwrite
```

App details are stored in `data/appdetails/appID_APPID.json`. Successful and definitively rejected appIDs are recorded in `data/successful_appIDs.txt` and `data/faulty_appIDs.txt`.

The default CLI filter selects probable games whose appIDs end in `0`. Use `--include-all-app-ids` to disable that heuristic or `--use-steamspy-catalog` to use SteamSpy's default first catalog page instead. Use `--try-again-faulty` to retry IDs in the faulty log.

Requests have a 30-second timeout and at most five attempts by default; both are configurable with `--timeout` and `--max-attempts`. Network errors, invalid JSON, HTTP 429, and 5xx responses use bounded exponential backoff. Other 4xx responses are not retried. The client also limits itself to 200 requests per 250-second window.

Transport and HTTP failures produce a nonzero exit status and are **not** added to either seen log, so a later run can retry them. Definitively rejected app responses are added to the faulty log. `--overwrite` consistently downloads and replaces cached details instead of reading the cache.

### 3. Aggregate app details

```bash
steam-aggregate --data-dir data
```

This reads cached app details and atomically writes:

- `data/steamspy.json`
- `data/categories.json`
- `data/genres.json`

Records are validated before aggregation. Missing caches and malformed records are reported by appID and skipped without aborting the remaining work. Valid partial output is written, and the command exits nonzero if any record failed.

### 4. Aggregate English game descriptions

```bash
steam-descriptions --data-dir data --output aggregate.json
```

Description aggregation is incremental: appIDs already present in the output are not processed again. Missing or empty text fields are reported and skipped. Genres and categories default to empty lists when absent. Output is written atomically as UTF-8 JSON.

### 5. Plot store attributes, categories, and genres

```bash
steam-analyze --data-dir data --output-dir plots
```

The analysis command writes PNG files to the explicit output directory. Category and genre filenames include their kind and numeric ID, so identical descriptions cannot overwrite one another.

Release dates support common English formats, month-only dates, and the Russian month forms present in the source data. Blank and unparsed dates are counted and reported as warnings. Structurally invalid records produce a nonzero exit status. The partial current month is removed using an injectable UTC clock.

Numeric confidence intervals use Student's t interval with sample standard deviation. Groups with fewer than two values have undefined bounds rather than misleading zero-width intervals. Proportions use Wilson score intervals.

### 6. Build a category and genre embedding

```bash
steam-tag-map --data-dir data --output-dir plots --method t-SNE
steam-tag-map --data-dir data --output-dir plots --method UMAP
```

The output is `tag_map.png` in the selected directory. Both methods use a fixed random seed. Tag-matrix rows are keyed by kind and numeric ID, not description; duplicate descriptions remain independent. Constant and unused rows are removed because correlation distance is undefined for them. Invalid method names, constant inputs, and undersized inputs produce clear errors.

## Data

The checked-in `data/steamspy.json`, `data/categories.json`, and `data/genres.json` files are an aggregated snapshot. A larger snapshot is also available in the [steam-api-data repository](https://github.com/woctezuma/steam-api-data).

Use a separate working `--data-dir` when downloading or aggregating data if you do not want to replace the checked-in snapshot. Generated app details, daily catalogs, logs, plots, embeddings, and description aggregates are ignored by git.

## Development

Run the complete verification suite:

```bash
pytest
flake8 . --count --statistics
black --check .
mypy
```

Run tests with coverage:

```bash
pytest \
  --cov=aggregate_game_text_descriptions \
  --cov=aggregate_steam_spy \
  --cov=analyze_steam_database \
  --cov=build_tag_map \
  --cov=steam_catalog_utils \
  --cov=steam_client \
  --cov=steam_spy \
  --cov-report=term-missing
```

Coverage must remain at or above 80%. Tests use temporary directories and mocked HTTP, sleep, and clocks. Core tests are separated from visualization tests, and the default suite does not require the checked-in full-data snapshot.

## Module overview

- `steam_client.py`: HTTP, retries, rate limiting, validation, caches, and atomic JSON I/O.
- `steam_catalog_utils.py`: Steam catalog commands and compatibility helpers.
- `steam_spy.py`: app selection, scraping configuration, results, and CLI.
- `aggregate_steam_spy.py`: validated app-detail aggregation.
- `aggregate_game_text_descriptions.py`: incremental English description aggregation.
- `analyze_steam_database.py`: calendars, statistics, and time-series plots.
- `build_tag_map.py`: tag matrices and deterministic t-SNE/UMAP embeddings.

The original `python module_name.py` script entry points remain available alongside the installed console scripts.

## Results

Example outputs are available in the project wiki:

- [Store attributes](https://github.com/woctezuma/steam-api/wiki/Store-attributes)
- [Store attributes with confidence intervals](https://github.com/woctezuma/steam-api/wiki/Store-attributes-with-interval)
- [Categories](https://github.com/woctezuma/steam-api/wiki/Categories)
- [Categories with confidence intervals](https://github.com/woctezuma/steam-api/wiki/Categories-with-interval)

## Addendum

If you like these stats, check out the [humble-monthly repository](https://github.com/woctezuma/humble-monthly), which focuses on Humble Monthly bundles.

## License

[MIT](LICENSE)

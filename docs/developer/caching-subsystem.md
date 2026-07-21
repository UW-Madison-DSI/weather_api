# Caching subsystem

The cache is the reason this service exists — it turns slow, chunked reads of a
remote archive into fast local queries. This page explains the cache's states,
the two storage tiers, how requests interact with it, and how to operate it.

## What "cached" means

A `(variable, hour)` pair is **cached** when it has a row (really, a set of
128×128 tiles) in `conus_raster_catalog`. The underlying GeoTIFF always also
lives in the private S3 bucket. A request is served synchronously (`200`) only if
**every** requested `(variable, hour)` is cached; otherwise it goes async
(`202`) and the missing hours are fetched first.

`get_missing_timestamps(var, timestamps)` is the predicate the whole system pivots
on — it returns which requested hours are absent for a variable.

## Two storage tiers: in-DB (hot) vs out-DB (cold)

Every catalog row is one of:

| Tier | `storage_type` | Where the pixels are | Read speed | Set by |
|---|---|---|---|---|
| **in-DB** (hot) | `in_db` | copied into PostGIS | fast | recent data (within retention) |
| **out-DB** (cold) | `out_db` | in the S3 GeoTIFF; PostGIS holds a `/vsis3/` pointer | slower (network) | older data (default) |

The mechanism is the `raster2pgsql -R` flag: **present ⇒ out-DB reference**,
**absent ⇒ in-DB pixels** (`postgis/interface.py::_raster2pgsql_command`).

**What decides the tier:** `_should_store_indb(timestamp, retention_months)` —
`True` if `retention_months > 0` **and** the timestamp is within
`retention_months × 30` days of now; otherwise `False` (out-DB). So with
`INDB_RETENTION_MONTHS=0` (the code default when unset) **everything is out-DB**.
`example.env` ships `INDB_RETENTION_MONTHS=1`, giving a one-month hot window.

Verified: caching `TMP` for `2025-07-01` (well over a month before "now") landed
it as `out_db`, 135 tiles — exactly as the retention rule predicts.

> **Why two tiers?** Performance vs. DB size. Out-DB keeps PostGIS small (just
> pointers) but every read fetches pixels from S3 over the network; in-DB copies
> hot/recent pixels into Postgres for fast reads. The *why* of the specific
> 1-month default is **not documented** — treat it as a tunable, not a law
> ([`../HANDOFF.md`](../HANDOFF.md#3-design-decisions--rationale-found-vs-not-found)).

### Rollover (aging hot → cold)

`PostGISRasterInterface.rollover_to_outdb(retention_months)` finds `in_db` rows
older than the window and re-registers them as `out_db` references (the GeoTIFF is
already in S3). It runs:
- **daily**, from the app lifespan loop (only if `INDB_RETENTION_MONTHS > 0`);
- and as part of `run_maintenance(retention_months)`.

There is **no reverse** (out-DB → in-DB) automatic path; re-caching or `restore`
would re-decide the tier by age.

## How data enters the cache

Three producers, all funnelling through the same
`upload_missing_data_to_s3_and_db` pipeline (fetch from HRRRZarr → GeoTIFF → S3 →
`register_raster`):

1. **On-demand (async jobs).** A cache-miss request creates a `BatchJob`; the
   background task fetches the missing hours, then serves/stores the result. See
   [`architecture-overview.md`](architecture-overview.md#request-lifecycle).
2. **Hourly refresh.** The lifespan loop wakes `HRRR_FETCH_DELAY_MINUTES` past
   each hour and caches the last `HRRR_LOOKBACK_HOURS` hours for **all**
   variables, keeping the recent window warm.
3. **`cache_cli` (bulk pre-population).** For back-filling arbitrary ranges.

### `cache_cli`

```bash
# inside the API container (fire-and-forget)
docker exec -d weather_api_interface \
  pixi run python -m weather_api.cache_cli --start 2025-07-01T00 --end 2025-08-01T00

# on the host via pixi (blocks, prints report)
pixi run cache -- --start 2025-07-01T00 --end 2025-07-31T23
```

| Flag | Default | Meaning |
|---|---|---|
| `--start YYYY-MM-DDTHH` | (required) | inclusive start (UTC) |
| `--end YYYY-MM-DDTHH` | (required) | inclusive end (UTC); must be after start |
| `--retention-months N` | `INDB_RETENTION_MONTHS` (else 0) | hours within N months of now → in-DB |
| `--max-retries N` | 3 | download+register attempts per variable before marking `not_in_archive` |
| `--postgres-host {postgis,localhost}` | `postgis` | DB host (use `localhost` when running on the host against `docker-compose-db-only.yml`) |

> **There is no `--in-db` flag** (an older README claimed one). Use
> `--retention-months`. Verified: `--in-db` → `error: unrecognized arguments`.

It caches **all 10 variables** for every hour in the range (processing variables
**sequentially** on purpose — see below), prints a per-variable report, and exits
non-zero if any hour was `not_in_archive`:

```
── Cache Report ──────────────────────────────────────
Var           ok    not_in_archive    total
──────────────────────────────────────────────
DPT            2                 0        2
...
TOTAL         20                 0       20
```

(Verified: caching 10 vars × 2 hours → 20/20 ok. A harmless
`Error in sys.excepthook:` line may print at shutdown — Dask/atexit noise; the
exit code and report are still valid.)

### Reliability machinery (`_cache_single_var`)

Per variable, per attempt (up to `--max-retries`, exponential backoff):
1. Run the download→S3→PostGIS pipeline for hours still missing.
2. **Repair pass** — for hours still absent from PostGIS, check whether the
   GeoTIFF already made it to S3; if so, re-register from S3 without
   re-downloading (covers "S3 upload succeeded but PostGIS registration failed").
3. Anything still missing after all retries is reported `not_in_archive` (either
   the hour truly isn't in HRRRZarr, or every attempt failed).

**Concurrency note (important, and deliberate):** within one variable, up to 10
hours download concurrently (`asyncio.Semaphore(10)`); variables are processed
**one at a time**. The docstring explains why: this bounds concurrent HRRRZarr
connections at ~10 and avoids connection-pool exhaustion that otherwise causes
*silent* download failures. Do not "optimize" this into full parallelism.

## Calculated variables in the cache

`WSPD`/`WDIR` are cached like any other variable (as float32 GeoTIFFs). When
caching or serving them, if `UGRD` and `VGRD` are already cached the derived value
is computed from the cached S3 GeoTIFFs (`async_calculate_from_cached_deps`);
otherwise the components are fetched from HRRRZarr first. The cached-dependency
path is wrapped in a broad `try/except` that falls back to HRRRZarr on any error
— a defensive fix, and a sign that path had edge cases (see HANDOFF).

## Monitoring the cache

- **Admin UI → Raster Catalog** — total tiles, oldest/newest, per-variable ×
  storage-type counts, and a coverage report (contiguous segments; gaps > 1 h 30 m
  break a segment). Backed by `/admin/catalog-stats` and `/admin/catalog-coverage`.
- **SQL** (see [`database-schema.md`](database-schema.md#inspecting-the-databases)).
- **Logs** — `cache_range` logs a running `N/total ok, M not in archive` summary;
  `docker logs -f weather_api_interface` to watch a running fetch/cache.
- **Perf log** — `logs/perf_log.jsonl` records per-request step timings
  (`hrrrzarr_download`, `s3_upload`, `register_raster`, `postgis_fetch`, …);
  visualize with `perf/plot.py`.

## Disaster recovery

If PostGIS is lost but the S3 bucket survives, rebuild the catalog by scanning
S3 and re-registering everything:

```bash
docker exec weather_api_interface pixi run python -m weather_api.restore_cli --dry-run
docker exec weather_api_interface pixi run python -m weather_api.restore_cli        # or: --force, --workers N
```

`restore` parses each key (`YYYY/MM/DD/HH/VAR_YYYYMMDDHH.tif`), re-decides the tier
by age, and registers concurrently. See
[`../operations/runbook.md`](../operations/runbook.md#restoring-the-catalog-from-s3).

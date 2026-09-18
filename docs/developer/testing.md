# Testing

An honest map of what the test suite covers. The suite has two layers: an **offline
layer** that runs anywhere with no services, and a **Docker-gated integration layer**
that exercises real PostGIS and S3. Pure logic, the auth/HTTP-admin paths, and the
job/cache/restore logic are well covered; a few I/O-orchestration paths remain
unguarded (see "Remaining gaps").

## Running the tests

From `weather_api/`:

```bash
pixi run -e test pytest                 # offline suite (default; excludes integration)
pixi run -e test test-integration       # Docker suite: real PostGIS + MinIO
pixi run -e test pytest tests/unit/hrrr # a subdir
pixi run ok-to-push                     # ruff format + ruff check + offline pytest (pre-PR gate)
```

Config (`pyproject.toml`): `testpaths = ["tests/integration", "tests/integration_db",
"tests/unit"]`, with `addopts = -m "not integration"` so the default run stays
offline. Test deps: `pytest`, `pytest-mock`, `tenacity`, `moto`, `testcontainers`,
`minio`.

**Markers / plugins.** One registered marker, `integration` (requires Docker); select
it with `pixi run -e test test-integration` (or `pytest -m integration`). There is no
`pytest-cov` (coverage is not measured or gated in CI) and no `pytest-asyncio` (async
functions are driven with `asyncio.run(...)`).

## The two layers

**Offline layer** (`tests/unit/` and `tests/integration/`) — no network, no Docker.
Externals are mocked, in-memory SQLite stands in for the auth DB, and `moto` provides
an in-process S3. `tests/integration/conftest.py` builds the FastAPI app with PostGIS,
S3 and Dask replaced by `MagicMock`, `init_auth_db`/`record_usage` stubbed, and
`count_missing_for_request` forced to `(False, 0)` (the synchronous 200 path); the
`jobs.py` 202 lifecycle is instead driven directly in `tests/unit/test_jobs.py`
against SQLite.

> Side effect to know about: the perf middleware in `main.py` is **not** mocked, so
> the offline endpoint tests really do append to `logs/perf_log.jsonl`.

**Integration layer** (`tests/integration_db/`, marked `integration`) — needs a
running Docker daemon. `testcontainers` spins up an ephemeral PostGIS (provisioned
with SRID 990099 + `conus_raster_catalog` + a fake state polygon) and a MinIO on a
shared network, and the tests drive a real `PostGISRasterInterface`/`S3Interface`.
The `postgis/postgis` image is amd64-only, so it runs under emulation on Apple
Silicon and natively on CI; MinIO is multi-arch.

## Coverage matrix

| Area | Status | What's verified |
|---|---|---|
| `api/schema.py` | ✅ good | datetime parsing/defaulting/swap, archive+range limits, CONUS-bounds validators, `EPSGBounds`, all 48 states, `shape()` builders, and the `_parse_flexible_datetime` tz matrix. |
| `api/engine.py` | ✅ good | `download_filename` (all formats), `format_result_da` (JSON/NetCDF; GeoTIFF via real rioxarray serialization; empty 204 on None; headers), `get_data` single + `ALL`. |
| `hrrr/calculated.py` | ✅ good | `wind_speed`/`wind_direction` (scalar/numpy/xarray, quadrants, calm→NaN), `calculate()` + attrs, non-calculated→`ValueError`. |
| `hrrr/schema.py` | ✅ good | `HRRRVar` properties, str-enum construction, `CONUSState` (48; excludes AK/HI). |
| `hrrr/data.py` | ✅ good (mocked I/O) | missing-set logic, sorting, partial-failure exclusion, cached-deps gating & fallback, zarr-vs-cached branch. |
| `jobs.py` | ✅ good (SQLite) | `build_job_response`, `count_missing_for_request`, `format_result_to_bytes`, `estimate_job_seconds`, `create/get/update`, and `run_batch_job` (success / no-data→error / cancelled-while-pending). The semaphore is nulled in tests and the `/jobs/{id}` HTTP endpoints aren't driven. |
| `auth/*` | ✅ good (SQLite) | bcrypt hash/verify, `generate_api_key`, session token, `admin_only`, `get_current_user` expiry, `APIKey.prefix`; admin routes via `TestClient(key_admin_app)` — login/dashboard/users/keys/usage-summary/`batch-jobs/active`+cancel/403. Untested: `/batch-jobs/stats` & `/history`, `catalog-stats`/`coverage`, register/reset/`usage/search`/`email`. |
| `s3.py` | ✅ good (moto) | `S3Interface` upload/download/list/buckets round-trips, plus the pure key/URL helpers. The GDAL `/vsis3` out-DB read is covered in the integration layer. |
| `postgis/interface.py` | ✅ good (integration) | real `register_raster` (in-DB & out-DB), `get_missing_timestamps`, `single_raster_data_exists`, `get_registered_pairs`, `fetch` point/bbox/state, `rollover_to_outdb`, `run_maintenance`; plus the pure `ConnectionString`/`_raster2pgsql_command`/`floats_to_da`. |
| `postgis/queries.py` | ✅ good (integration) | point/bbox/state SQL executed against real PostGIS (in-DB and out-DB `/vsis3`). |
| `cache.py` | 🟡 partial | `_cache_single_var` retry/repair/backoff and `cache_range` aggregation with the fetch pipeline mocked — no HRRRZarr contact, and the per-var download semaphore isn't exercised. |
| `restore.py` | 🟡 partial | `parse_s3_key` and `restore_from_s3` (dry-run + live, mocked PostGIS/S3). |
| `cache_cli.py` / `restore_cli.py` | 🟡 partial | `parse_timestamp`/`print_report` only; the `main()` entrypoints (argparse, exit codes) aren't driven. |
| `dask.py` | 🟡 partial | `shutdown_dask_client`; cluster creation isn't driven. |
| `lifespan.py` | 🟡 partial | `compute_refresh_window` only; the async refresh/rollover loops aren't driven. |
| `perf/*` | ⚪ incidental | no assertions; runs live in the offline middleware. |
| `dependencies/logging/config/main` | ⚪ glue | imported transitively; no dedicated tests. |

## Remaining gaps (be aware)

1. **The `lifespan` async loops** (`hourly_cache_refresh`, `daily_rollover`) aren't
   driven — only the pure `compute_refresh_window` helper is tested.
2. **`cache_range` never contacts HRRRZarr** (real or faked); only its mocked
   retry/repair/aggregation logic runs, and the per-variable download semaphore isn't
   exercised.
3. **The CLI `main()` entrypoints** (`cache_cli`, `restore_cli`) — argument wiring and
   exit codes — aren't driven.
4. **Some admin routes** are untested: `/batch-jobs/stats` (Postgres-only SQL) &
   `/history`, the raw-psycopg `catalog-stats`/`catalog-coverage`, and the
   registration/confirm/reset and `usage/search` flows (plus the `usage`/`email` helpers).
5. **The `/jobs/{id}` and `/jobs/{id}/result` HTTP endpoints** — jobs are covered at
   the function level, not through the router.

## Known test caveats

- `test_calculate_unimplemented_calculated_var_raises` is effectively a **no-op** — it
  re-runs WSPD/WDIR rather than an unimplemented calculated var, so the
  `NotImplementedError` branch isn't truly covered.
- The `integration` suite requires Docker; on Apple Silicon the PostGIS image runs
  under emulation (slower, but green).

## Suggested testing priorities (for the next maintainer)

In rough order of value (see [`../HANDOFF.md`](../HANDOFF.md#5-suggested-next-steps-concrete-roughly-ordered)):
1. Drive the `lifespan` loops and `cache_range` against a faked HRRRZarr.
2. Cover the `cache_cli`/`restore_cli` `main()` entrypoints (argparse + exit codes).
3. Add the missing admin routes (`/batch-jobs/stats` & `/history`, `catalog-*`,
   registration/reset).

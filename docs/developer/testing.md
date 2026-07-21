# Testing

An honest map of what the test suite does and — importantly — does not cover. The
short version: **pure logic is well tested; everything with real I/O or state is
not.** Treat changes to the untested areas as unguarded and test them manually.

## Running the tests

From `weather_api/`:

```bash
pixi run -e test pytest                    # whole suite
pixi run -e test pytest tests/unit/hrrr    # a subdir
pixi run -e test pytest tests/unit/hrrr/test_calculated.py::test_wind_speed   # one test
pixi run ok-to-push                        # ruff format + ruff check + pytest (pre-PR gate)
```

Config (`pyproject.toml`): `testpaths = ["tests/integration", "tests/unit"]`.
Test deps: `pytest`, `pytest-mock`, `tenacity`.

**No coverage tooling, no markers, no async plugin.** There is no `pytest-cov`
(coverage is not measured or gated in CI), no registered markers (the
`integration` vs `unit` split is by directory only — you can't `-m` select), and
no `pytest-asyncio` (async functions are tested by calling `asyncio.run(...)`
manually).

## Do the tests need live services? No.

**Everything external is mocked.** The suite runs fully offline — no real PostGIS,
no real S3/boto3, no `moto`, no live HRRRZarr network access, no Dask cluster, no
test database. Specifically, `tests/integration/conftest.py` patches at import
time:

- `dependencies.get_new_or_existing_dask_client`, `PostGISRasterInterface`,
  `S3Interface` → `MagicMock`
- `lifespan.init_auth_db` → no-op (startup doesn't touch the auth DB)
- `api.routes.count_missing_for_request` → `(False, 0)` — **forces the
  synchronous 200 path**, so the 202/job path is never exercised
- `api.routes.record_usage` → no-op
- auth bypassed via `app.dependency_overrides[verify_api_key]` accepting the
  literal key `"password"`

Individual tests patch `api.engine.fetch_data` to return synthetic xarray
`DataArray`s. The client is a Starlette `TestClient`.

> Side effect to know about: the perf middleware in `main.py` is **not** mocked,
> so integration tests really do append to `logs/perf_log.jsonl`.

## Coverage matrix

| Area | Status | What's actually verified |
|---|---|---|
| `api/schema.py` | ✅ good | datetime parsing/defaulting/swap, archive+range limits, CONUS-bounds validators, `EPSGBounds`, all 48 states, `shape()` builders. |
| `api/engine.py` | ✅ good | `download_filename` (all formats), `format_result_da` (json/netcdf/geotiff via mocked `.rio`, 204 on None, headers), `get_data` single + `ALL`. |
| `hrrr/calculated.py` | ✅ good | `wind_speed`/`wind_direction` (scalar/numpy/xarray, quadrants, calm→NaN), `calculate()` + attrs, non-calculated→`ValueError`. |
| `hrrr/schema.py` | ✅ good | `HRRRVar` properties, str-enum construction, `CONUSState` (48; excludes AK/HI). |
| `hrrr/data.py` | ✅ good (mocked I/O) | missing-set logic, sorting, partial-failure exclusion, cached-deps gating & fallback, zarr-vs-cached branch. |
| `api/routes.py` | 🟡 partial | **200 path only** — routing, 403 auth, 422 validation, format negotiation, `ALL` fan-out, 204. |
| `postgis/interface.py` | 🟡 partial | **pure functions only** — `ConnectionString`, `_raster2pgsql_command` construction, `postgis_output_data_filter`, `floats_to_da`. |
| `s3.py` | 🟡 partial | pure helpers only — `s3_object_name` (explicit-timestamp path), `full_s3_url`, `sanitize_data_for_serialization`. |
| `jobs.py` | ❌ none | the entire async batch-job system. |
| `postgis/queries.py` | ❌ none | SQL never executed/asserted. |
| `cache.py` / `cache_cli.py` | ❌ none | retry/repair/backoff, CLI. |
| `restore.py` / `restore_cli.py` | ❌ none | incl. the pure, easily-testable `parse_s3_key`. |
| `auth/*` (all) | ❌ none* | key hashing/verify, sessions, admin CRUD, usage, email, bcrypt, DB init/seed. (*only the `verify_api_key` *contract* is stubbed in integration.) |
| `lifespan.py` | ❌ none | refresh/rollover loops never run (patched out). |
| `perf/*` | ⚪ incidental | no assertions; runs live in the integration middleware. |
| `dependencies/dask/logging/config/main` | ⚪ glue | imported transitively; no dedicated tests. |

## The biggest gaps (be aware)

1. **The async 202 / batch-job flow is completely untested.** `jobs.py`, the
   `/jobs/{id}` and `/jobs/{id}/result` endpoints, job status transitions, the
   semaphore, ETA estimation, and cancellation have zero automated coverage.
   (I verified this path *manually* — see the runbook/handoff — but nothing
   guards it against regressions.)
2. **No test touches a real database or S3.** All PostGIS queries
   (`get_missing_timestamps`, `register_raster`, `fetch`, `rollover_to_outdb`)
   and all `S3Interface` methods are mocked. `queries.py` SQL is never executed.
3. **The entire auth subsystem is untested** — security-relevant and worth
   prioritizing.
4. **Caching, restore, retention/rollover, and the lifespan loops are untested.**

## Known test caveats (documented in the tests themselves)

- `tests/unit/test_s3.py` only exercises `s3_object_name_from_filename` with an
  **explicit** timestamp, because the filename-inference branch has a string/int
  formatting bug (`{:02d}` on string fields). That branch is untested and known
  broken.
- `test_calculate_unimplemented_calculated_var_raises` is effectively a **no-op**
  — it re-runs WSPD/WDIR rather than constructing an unimplemented calculated var,
  so the `NotImplementedError` branch isn't truly covered.
- No `skip`/`xfail`/flaky tests; nothing hits the network.

## Suggested testing priorities (for the next maintainer)

In rough order of value (see [`../HANDOFF.md`](../HANDOFF.md#5-suggested-next-steps-concrete-roughly-ordered)):
1. A regression test for **each output format on each endpoint** — output
   serialization (JSON/NetCDF/GeoTIFF) is currently untested.
2. An **integration test against a throwaway PostGIS** (+ MinIO or a faked S3) to
   cover the 202 path, `jobs.py`, and the real SQL.
3. **Auth tests** — key hashing/verification, session expiry, admin
   authorization.
4. A unit test for `restore.parse_s3_key` (pure, trivial to test).

# HANDOFF — read this first

You are (probably) the data scientist inheriting `weather_api` from its original
author. This document is written specifically for you: it captures the tacit
knowledge that is *not* obvious from the code, so you don't spend weeks
reverse-engineering it. It is opinionated and honest about what is solid and
what is fragile.

If you read nothing else, read §1 (state), §4 (known issues), and §6 (open
questions).

---

## 1. Plain-language project state

`weather_api` is a **working, single-author research-infrastructure service**
built at the UW-Madison Data Science Institute. It lets a user pull HRRR weather
data (temperature, wind, humidity, soil, pressure) for a **point, bounding box,
state, or time range** over the contiguous US with one authenticated HTTP call,
in JSON / NetCDF / GeoTIFF, reprojected to the caller's coordinate system.

**What works (verified against a running stack on 2026-07-21):**
- The three data endpoints (`/point`, `/boundingbox`, `/state`) for **JSON**
  (point) and **GeoTIFF** (bbox/state) output.
- The **synchronous 200 path** (data already cached) and the **asynchronous 202
  path** (data fetched on demand): job created → background fetch from the public
  HRRRZarr archive → GeoTIFF uploaded to a private S3 bucket → registered in
  PostGIS → downloadable result. I ran a job end-to-end; it completed in ~14 s
  for one variable/one hour.
- **Caching** via `cache_cli` (pre-populate a date range) and the hourly
  background refresh. I cached 10 variables × 2 hours: 20/20 succeeded, including
  the derived WSPD/WDIR.
- **API-key auth** (`X-API-Key`), and the **Streamlit admin UI**
  (`key_manager_ui`) for managing users, keys, usage, the raster catalog, and
  batch jobs. The admin UI → admin API calls are confirmed in the runtime logs.
- **In-DB vs out-DB storage** with daily rollover, and **restore-from-S3**
  (`restore_cli`) to rebuild the catalog if the DB is lost.

**What is broken or half-built:**
- **NetCDF output is broken.** Every NetCDF request (point/bbox/state) returns
  HTTP 500 in the current code (root cause in §4.1). This is notable because the
  API's own description text calls NetCDF the "recommended" format.
- **The test suite is thin and mock-heavy.** `jobs.py`, the entire `auth/`
  package, `cache*`, `restore*`, `lifespan`, and all real database/S3 behavior
  have **no automated tests** (see `developer/testing.md`). The code *works* when
  run, but very little is *guarded* against regressions.
- **A few small latent bugs** in rarely-hit code paths (§4).

**Why it's on hold (as far as the record shows):** development was a solo effort
that ran in bursts from **2025-06-11 to 2026-04-03**, then stopped abruptly after
a cluster of merge PRs on 2026-04-03. There is no "we're pausing because X"
commit. The shape of the history (one author, self-merged PRs, a clean final
push) is consistent with the author wrapping up and setting it down, not an
abandonment mid-crisis. `[UNVERIFIED — the actual reason for the pause is not in
the code or git history; confirm with the original author or DSI.]`

**Author / provenance:** one contributor throughout — Iain McConnell
(`iain.mcconnell@gmail.com` in git; `iain.mcconnell@wisc.edu` is the UW address).
Deployed to a UW-Madison DSI host (`services.dsi.wisc.edu`) behind Traefik.

---

## 2. The mental model you need

Two ideas explain most of the codebase:

1. **The API is a caching proxy in front of a public archive.** It never serves
   HRRR data straight from the source. Instead: is this (variable, hour) already
   in our PostGIS catalog? If yes → serve it (HTTP 200). If no → create a job,
   fetch it from the public HRRRZarr S3 archive, store a GeoTIFF in *our* private
   S3, register it in PostGIS, then serve it (HTTP 202 → poll → download). Cost
   and latency live entirely in that cache-miss path.

2. **There are two PostGIS databases in one container, and two storage tiers.**
   - Database `POSTGRES_DB` (default `postgres`) holds the **raster catalog**
     (`conus_raster_catalog`) and the **US-states geometry** table.
   - Database `AUTHDB_NAME` (default `auth_db`) holds **users, API keys,
     sessions, tokens, usage records, and batch jobs**.
   - Within the raster catalog, recent data is stored **in-DB** (raster pixels
     copied into PostGIS, fast) and older data is rolled over to **out-DB** (a
     PostGIS row that just points at the S3 GeoTIFF via GDAL `/vsis3/`, cheap on
     DB storage, slower to read). The cutoff is `INDB_RETENTION_MONTHS`.

Everything else — Dask, the async pipeline, the semaphores, the calculated
variables — is machinery in service of those two ideas. See
`developer/architecture-overview.md` for diagrams.

---

## 3. Design decisions — rationale found vs. not found

> **Important meta-fact:** git commit *messages* are terse one-liners with almost
> no body text. The real "why" lives in **code docstrings and inline comments**,
> not in history. When you need rationale, read the docstring first
> (`cache.py`, `jobs.py`, `postgis/interface.py` are the richest).

**Rationale that IS recoverable:**

- **Why in-DB vs out-DB exists:** performance. Out-DB rasters are S3-pointer rows
  read over the network via GDAL `/vsis3/`; in-DB rasters are pixels in Postgres.
  A commit re-enabled `ANALYZE` "to improve postgis read performance," implying
  out-DB reads are the slow path and hot/recent data is copied in for speed. The
  mechanism is the `raster2pgsql -R` flag (present = out-DB reference, absent =
  in-DB pixels), documented in `postgis/interface.py::_raster2pgsql_command`.
- **Why variables are cached one at a time in `cache_range`:** the docstring says
  it explicitly — processing vars sequentially "keeps concurrent HRRRZarr
  connections bounded at ~10, avoiding connection pool exhaustion that causes
  silent download failures." Do not naively parallelize this.
- **Why WSPD/WDIR are derived:** the HRRR archive ships wind as U/V components
  (`UGRD`, `VGRD`); speed = `(u²+v²)^0.5`, direction via `arctan2`. Both-zero wind
  → `NaN` direction ("no wind direction if both components are zero"). The
  original derivation is preserved in `notebooks/wind.ipynb`.
- **Why GeoTIFFs are LZW + `predictor=3`, tiled 128×128:** comments in `s3.py` —
  LZW is "standard, lossless, and fast," `predictor=3` "optimizes compression for
  float32," and the 128 tile size is chosen to "match PostGIS raster2pgsql tile
  size."
- **Why the batch semaphore and the estimation heuristic exist:** `jobs.py`
  docstrings — the semaphore bounds "threads, DB connections, memory" when jobs
  queue; the ETA is derived from the average rate of the last 20 completed jobs of
  the same type, falling back to ~3 s per missing hour.
- **Why the custom SRID 990099 exists:** HRRR uses a Lambert Conformal Conic
  projection on a spherical earth that is not a standard EPSG code, so it is
  registered by hand in `postgis_db/.../01-provisioning.sql`.

**Rationale that is NOT in the code or history (do not invent it):**

- **Why `INDB_RETENTION_MONTHS` defaults to 1 month** (in `example.env`; the code
  default when unset is `0` = everything out-DB). No stated reason.
- **Why the daily rollover cadence** (every 24 h) and the **hourly refresh
  window** (`HRRR_LOOKBACK_HOURS=3`, `HRRR_FETCH_DELAY_MINUTES=10`) were chosen.
- **Why `MAX_CONCURRENT_BATCH_JOBS` defaults to exactly 2.**
- **Why the 7-day `MAX_TIME_RANGE_DAYS` limit** (and why `main.py`'s description
  text hard-codes 31 while the validator hard-codes 7 — see §4.4).
- **Why three separate compose files** exist (their purpose is clear from
  contents; the decision to split them is not explained anywhere).

---

## 4. Known issues, tech debt, and fragile spots

### 4.1 NetCDF output returns HTTP 500 (highest impact)
Verified on all three endpoints. `format_result_da` (`api/engine.py:126`) calls
`result_da.to_netcdf()` **with no path**, which makes xarray use the in-memory
**scipy/netCDF3** backend. netCDF3 cannot encode the `datetime64[ns]` time
coordinate (int64), so it raises:
`ValueError: could not safely cast array from int64 to int32`.
The async job path (`jobs.py::format_result_to_bytes`) has the same call and the
same latent failure. **Likely fix:** pass `engine="h5netcdf"` or `netcdf4` (both
are in the dependency set and support int64), or set an explicit `encoding` on the
`time` coord. Do not treat this as a config problem — it is a code bug. Add a
regression test when you fix it.

### 4.2 The test suite does not protect the risky code
See `developer/testing.md` for the full matrix. Summary: unit tests cover pure
functions (schema validation, wind math, filename building, `EPSGBounds`) and the
**200 path only** (the integration tests force the cache-hit branch and mock
PostGIS, S3, Dask, and HRRRZarr). **Zero** coverage of: the 202/job lifecycle,
`jobs.py`, real PostGIS queries, real S3, `cache*`, `restore*`, rollover, the
hourly refresh, and the **entire auth subsystem** (API-key hashing, sessions,
admin CRUD). Treat any change in those areas as unguarded.

### 4.3 Small latent bugs (documented, not fixed)
- **`s3_object_name_from_filename` filename-inference branch** applies integer
  formatting (`{:02d}`) to string fields — it would crash. The unit test avoids
  it by always passing an explicit timestamp; a comment in the test admits the
  branch is buggy.
- **`upload_geotiff_path_to_s3` (`s3.py`) is dead and broken** — it calls
  `s3_object_name()` with keyword arguments that function doesn't accept. Nothing
  calls it. Safe to delete, but confirm first.
- **`fetch_data` default `export_epsg=4236`** is a typo for `4326` (WGS84). Never
  triggered from the API (routes always pass the real EPSG), so latent only.
- **`file_from_s3` / `upload_geotiff_path_to_s3` read `S3_BUCKET_NAME`** as an
  env fallback, but everything else uses `MYS3_BUCKET_NAME`. Only reachable if a
  caller passes `bucket_name=None`, which the normal path never does.
- **`HRRRVar` level type mismatch** — the `HRRRLevel` `Literal` lists
  `"0_04-0_04m_below_surface"` but the actual value used for `TSOIL`/`SOILW` is
  `"0.04_0.04m_below_ground"`. Cosmetic (the `Literal` is not enforced at
  runtime) but confusing.
- **`APIKey.prefix` column defaults to `"sk_"`**, but generated keys start with
  **`wx_`** (`generate_api_key`). The stored prefix does not match the real key
  prefix.
- **204 with a body** — `format_result_da` raises `HTTPException(status_code=204,
  detail=...)` when there is no data; HTTP 204 responses are not supposed to carry
  a body.

### 4.4 Config foot-guns
- **`MAX_TIME_RANGE_DAYS` has two different hard-coded defaults** (31 in
  `main.py`'s doc text, 7 in the enforcing validator). They agree only because
  `example.env` sets 7. If someone runs without that env var, the docs will claim
  31 days while requests over 7 days are rejected.
- **Three env vars are read by code but absent from `example.env`:**
  `POSTGRES_HOST`, `POSTGRES_PORT`, `CATALOG_QUERY_TIMEOUT_MS`. They have
  in-code defaults, so it works, but they are undocumented. (Full table in
  `developer/deployment-guide.md`.)
- **Doc drift** in the old README/`CLAUDE.md` (env var names, the `--in-db` flag,
  S3 layout, compression) — see `DOCUMENTATION_PLAN.md` §3c. Corrected in the new
  docs; listed here so you know the *old* docs lied.
- **CI `format-check` is currently red.** `ruff format --check` wants to reformat
  `cache_cli.py:45` (an implicit two-string concatenation it would join into one
  line). It's a one-line cosmetic fix (`pixi run format`), left untouched here to
  keep this audit surgical — but it means a fresh CI run on `main` fails the Lint
  workflow until someone runs the formatter.

### 4.5 Operational fragility
- **`key_manager_ui` depends entirely on the API being up.** Every page's first
  action is an HTTP call; a transient backend blip silently logs an admin out.
- **`key_manager_ui` uses `altair`/`numpy` as *undeclared* (transitive)
  dependencies.** They resolve today via streamlit/pandas, but a future version
  bump could break the charts. Declare them explicitly.
- **`cache_cli` prints a harmless `Error in sys.excepthook:` line at shutdown**
  (Dask/atexit noise). The exit code is still 0 and the cache report is complete.
- **Timezone handling was historically error-prone** (a commit specifically
  reworked `FlexibleDatetime` tz handling). All timestamps are UTC; be careful if
  you touch datetime parsing.

---

## 5. Suggested next steps (concrete, roughly ordered)

1. **Fix NetCDF output** (§4.1) and add a regression test that requests each
   format from each endpoint against a tiny cached fixture.
2. **Stand up an integration test against a real (throwaway) PostGIS + a mocked
   or MinIO S3** so the 202 path, `jobs.py`, and the DB queries are exercised.
   Right now the highest-value code is the least tested.
3. **Add auth tests** — key hashing/verification, session expiry, admin
   authorization. This is security-relevant and completely untested.
4. **Reconcile config defaults and docs** — pick one `MAX_TIME_RANGE_DAYS`
   default, add the three missing vars to `example.env`, and delete the
   dead/broken S3 helpers.
5. **Declare `altair`/`numpy`** in `key_manager_ui/pyproject.toml`.
6. **Decide the retention policy on purpose** — `INDB_RETENTION_MONTHS`, rollover
   cadence, and the hourly-refresh window are currently unexplained defaults;
   size them against real disk/latency numbers from `catalog-stats`.
7. **Lint the UI and DB code too** — CI only lints `weather_api/src`;
   `key_manager_ui` and `postgis_db` are unchecked.

---

## 6. Open questions for the original author / DSI

These cannot be answered from the code — don't guess:

- Why was the project paused, and is it expected to resume? Is it in production
  use right now (are there live API-key holders)?
- What is the intended NetCDF behavior — was it ever working, and against which
  client? (The consumption examples in the API description imply it was used.)
- Is the private S3 bucket (`MYS3_*`) the system of record? What is its lifecycle
  / cost / retention policy? Is there a backup of it?
- Are there real users/keys in the production `auth_db` that must be preserved?
- What drove the specific values of `INDB_RETENTION_MONTHS`, `MAX_TIME_RANGE_DAYS`
  (7 vs 31), `MAX_CONCURRENT_BATCH_JOBS=2`, and the refresh window?
- Is there monitoring/alerting on the DSI deployment, and where do its logs and
  the Traefik config live? (Traefik is `external` in the prod compose file — it's
  managed outside this repo.)
- Was a docs site (Sphinx?) ever intended? `.gitignore` still ignores
  `docs/_build/`.

---

## 7. Where to look next

- New to the system? → `getting-started/quickstart.md`
- Consuming the API? → `end-user/api-reference.md`,
  `end-user/capabilities-and-limits.md`
- Changing the code? → `developer/architecture-overview.md`,
  `developer/codebase-map.md`
- Running it in prod? → `developer/deployment-guide.md`,
  `operations/runbook.md`
- The richest tacit knowledge in the repo itself: the docstrings in `cache.py`,
  `jobs.py`, `postgis/interface.py`, and `notebooks/wind.ipynb`.

# HANDOFF — read this first

You are (probably) the data scientist inheriting `weather_api` from its original
author. This document is written specifically for you: it captures the tacit
knowledge that is *not* obvious from the code, so you don't spend weeks
reverse-engineering it. It is opinionated and honest about what is solid and
what is fragile.

If you read nothing else, read §1 (state), §4 (known issues), and §5 (suggested
next steps).

---

## 1. Plain-language project state

`weather_api` is a **working, single-author research-infrastructure service**
built at the UW-Madison Data Science Institute. It lets a user pull HRRR weather
data (temperature, wind, humidity, soil, pressure) for a **point, bounding box,
state, or time range** over the contiguous US with one authenticated HTTP call,
in JSON / NetCDF / GeoTIFF, reprojected to the caller's coordinate system.

**What works (verified against a running stack on 2026-07-21):**
- The three data endpoints (`/point`, `/boundingbox`, `/state`) for **JSON**
  (point), **NetCDF**, and **GeoTIFF** (bbox/state) output.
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

**What is less battle-tested:**
- **A few paths remain unguarded by tests** — the `lifespan` refresh/rollover
  loops, `cache_range` against the live HRRRZarr archive, the `cache_cli`/
  `restore_cli` entrypoints, and some admin routes (`/batch-jobs/stats` & history,
  `catalog-*`, registration/reset). The rest of the risky code — the 202/job
  lifecycle, PostGIS queries, S3, caching/restore logic, rollover, admin CRUD — is
  covered by the offline suite plus a Docker `integration` suite (real PostGIS +
  MinIO). See `developer/testing.md`.

**Why it's on hold (as far as the record shows):** Funding is currently paused on this work.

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

**Rationale:**

- **Why in-DB vs out-DB exists:** performance. Out-DB rasters are S3-pointer rows
  read over the network via GDAL `/vsis3/`; in-DB rasters are pixels in Postgres.
  The mechanism is the `raster2pgsql -R` flag (present = out-DB reference, absent =
  in-DB pixels), documented in `postgis/interface.py::_raster2pgsql_command`.
- **Why variables are cached one at a time in `cache_range`:** processing vars      sequentially "keeps concurrent HRRRZarr connections bounded at ~10, avoiding connection pool exhaustion that causes silent download failures." Do not naively parallelize this.
- **Why WSPD/WDIR are derived:** the HRRR archive ships wind as U/V components
  (`UGRD`, `VGRD`); speed = `(u²+v²)^0.5`, direction via `arctan2`. Both-zero wind
  → `NaN` direction ("no wind direction if both components are zero"). The
  original derivation is preserved in `notebooks/wind.ipynb`.
- **Why GeoTIFFs are LZW + `predictor=3`, tiled 128×128:**
  LZW is "standard, lossless, and fast," `predictor=3` "optimizes compression for
  float32," and the 128 tile size is chosen to "match PostGIS raster2pgsql tile
  size."
- **Why the batch semaphore and the estimation heuristic exist:** 
  the semaphore bounds threads, DB connections, and memory when jobs
  queue; the ETA is derived from the average rate of the last 20 completed jobs of
  the same type, falling back to ~3 s per missing hour.
- **Why the custom SRID 990099 exists:** HRRR uses a Lambert Conformal Conic
  projection on a spherical earth that is not a standard EPSG code, so it is
  registered by hand in `postgis_db/.../01-provisioning.sql`. 990099 is arbitrary but not used by another other projection.
- **AWS data fetch timing params:** (`HRRR_LOOKBACK_HOURS=3`, `HRRR_FETCH_DELAY_MINUTES=10`) were chosen to make sure data isn't missed when downloading new HRRR data on a rolling basis from AWS

**The following values were set arbitrarily for demonstration purposes:**

- **`INDB_RETENTION_MONTHS` defaults to 1 month** (in `example.env`; the code
  default when unset is `0` = everything out-DB).
- **24 h daily rollover cadence** could go more often if you wanted. The hourly refresh window matches when new HRRR data will arrive on AWS.
- **Why `MAX_CONCURRENT_BATCH_JOBS` defaults to exactly 2.** This is just down to system capacity. Increase this number if your server has the I/O juice.
- **Why the 7-day `MAX_TIME_RANGE_DAYS` limit** This is arbitrary and again down to what your server can handle, mainly in terms of I/O. Longer is better for end users.

---

## 4. Known issues, tech debt, and fragile spots

### 4.1 Test coverage and its remaining gaps
See `developer/testing.md` for the full matrix. The suite has two layers: an
**offline layer** (mocks / in-memory SQLite / `moto`) covering the pure functions,
the auth key/session logic and admin CRUD routes, output serialization, the
synchronous 200 path, and the `jobs.py` 202 lifecycle at the function level; and a
Docker-gated **`integration` layer** (testcontainers PostGIS + MinIO) that runs the
real point/bbox/state SQL, `register_raster`, `fetch`, and the in-DB→out-DB
rollover over `/vsis3`.

Still **unguarded** — treat changes here as risky: the `lifespan` refresh/rollover
loops (only the `compute_refresh_window` helper is tested), `cache_range` against
the live HRRRZarr archive (only its mocked retry/repair/aggregation logic), the
`cache_cli`/`restore_cli` `main()` entrypoints, the batch-job concurrency
semaphore, the `/jobs/{id}` and `/jobs/{id}/result` HTTP endpoints, and the
`/batch-jobs/stats` & `/history`, `catalog-stats`/`catalog-coverage`, and
registration/reset/email admin routes.

### 4.2 Operational fragility
- **Datetime parsing has a UTC asymmetry.** All timestamps are UTC.
  `FlexibleDatetime` (`api/schema.py`) coerces naive strings to UTC but leaves an
  explicit-offset string's offset intact and a `datetime` input untouched; the
  behavior is pinned by `tests/unit/api/test_flexible_datetime.py`, so tread
  carefully if you change datetime parsing.

---

## 5. Suggested next steps (concrete, roughly ordered)

1. **Close the remaining test gaps** — drive the `lifespan` refresh/rollover loops,
   exercise `cache_range` against a faked HRRRZarr, cover the `cache_cli`/
   `restore_cli` entrypoints, and add the untested admin routes (`/batch-jobs/stats`
   & `/history`, `catalog-stats`/`catalog-coverage`, registration/reset/email).
2. **Decide the retention policy on purpose** — `INDB_RETENTION_MONTHS`, rollover
   cadence, and the hourly-refresh window are unexplained defaults; size them
   against real disk/latency numbers from the `/catalog-stats` endpoint.


---

## 6. Where to look next

- New to the system? → `getting-started/quickstart.md`
- Consuming the API? → `end-user/api-reference.md`,
  `end-user/capabilities-and-limits.md`
- Changing the code? → `developer/architecture-overview.md`,
  `developer/codebase-map.md`
- Running it in prod? → `developer/deployment-guide.md`,
  `operations/runbook.md`
- The richest tacit knowledge in the repo itself: the docstrings in `cache.py`,
  `jobs.py`, `postgis/interface.py`, and `notebooks/wind.ipynb`.

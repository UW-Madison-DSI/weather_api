# Capabilities & limits

What the service can and cannot do, and how it actually behaves at the edges.
Everything marked "verified" was observed against a running instance on
2026-07-21. Read this before pointing anything at production.

---

## Coverage

| Dimension | Coverage |
|---|---|
| **Geographic** | Contiguous US (**CONUS**) only. 48 states (no Alaska, Hawaii, or territories). |
| **Variables** | 10: `TMP`, `DPT`, `RH`, `PRES`, `UGRD`, `VGRD`, `WSPD`, `WDIR`, `TSOIL`, `SOILW` — plus `ALL`. |
| **Vertical levels** | Fixed per variable (2 m air, 10 m wind, surface pressure, shallow soil). Not selectable. |
| **Temporal** | 2016-08-23 13:00 UTC → roughly the previous whole hour. |
| **Time resolution** | Hourly (HRRR analysis hours). |
| **Spatial resolution** | HRRR native grid (~3 km), reprojected to your requested CRS at query time. |
| **Output formats** | JSON (point only), GeoTIFF (bbox/state). **NetCDF is currently broken.** |
| **Projections (`epsg`)** | ~2,065 whitelisted EPSG codes (`data/conus_epsg_bounds_list.csv`); default 4326. |

## Hard request limits (verified)

| Limit | Value | Enforced where | On violation |
|---|---|---|---|
| Max time range per request | **7 days** (`MAX_TIME_RANGE_DAYS`) | `api/schema.py` validator | `422` |
| Earliest timestamp | 2016-08-23 T13:00 UTC | field validator | `422` |
| Latest timestamp | previous whole hour (`now − 1h`) | field validator | `422` |
| Point/bbox coords | within CONUS bounds for the given projection | model validator | `422` |
| Supported projection | must be in the EPSG whitelist | model validator | `422` |
| Concurrent batch jobs | **2** (`MAX_CONCURRENT_BATCH_JOBS`) | semaphore in `jobs.py` | extra jobs wait `pending` |

> Note on the 7-day limit: the enforcing validator defaults to **7** days, but the
> text in the `/docs` description is generated from a *different* default (**31**)
> in `main.py`. They agree only because `example.env` sets the variable to 7. If
> you deploy without `MAX_TIME_RANGE_DAYS` set, the docs will say 31 while
> requests over 7 days are rejected. Treat the validator (7) as truth.

## Data latency / freshness

- The maximum accepted timestamp is `now − 1h`; the code assumes data from ~2 h
  ago is reliably present in the public HRRRZarr archive.
- A background task refreshes the cache **every hour**, `HRRR_FETCH_DELAY_MINUTES`
  (default 10) minutes past the top of the hour, fetching the last
  `HRRR_LOOKBACK_HOURS` (default 3) hours for all variables. So recent hours tend
  to already be cached; older/arbitrary hours are fetched on demand.
- `[UNVERIFIED — the true end-to-end lag of the public HRRRZarr archive was not
  measured here; it depends on NOAA/Utah publish timing.]`

## Rate limits, quotas, SLAs — **none**

- There is **no rate limiting and no request quota** in the code. Usage is
  *recorded* per key (for the admin dashboards) but never *capped*. Do not
  assume a limit exists.
- The only concurrency control is `MAX_CONCURRENT_BATCH_JOBS` (default 2), which
  bounds simultaneous *fetch* jobs, not client request rate.
- There is **no uptime/latency SLA** and **no documented data-retention
  guarantee**. Cached data persists as long as it stays in PostGIS and the S3
  bucket; nothing purges it, but nothing promises to keep it either.

---

## Behavior at the edges (verified)

### Cache hit → 200, inline
When every requested (variable, hour) is already in PostGIS, the data is returned
immediately in the response body. Verified: `TMP` at (43.07, −89.4),
2025-07-01T00 → `298.37 K`.

### Cache miss → 202, async job
When anything is missing, you get a `202` with a `job_id`. A background job
fetches the missing hours from HRRRZarr, stores GeoTIFFs in S3, registers them in
PostGIS, then produces the formatted result for download. Verified end-to-end
(~14 s processing for one variable/one hour). Poll `status_url`, download from
`download_url`. See [`api-reference.md`](api-reference.md#202-accepted--a-fetch-was-needed).

### Out-of-bounds coordinates → 422
A point/box outside the CONUS bounds for the chosen projection is rejected before
any data work. Verified: `lat=80` → `422 ... 80.0 is outside EPSG 4326 bounds
24.4, 49.4`.

### Invalid variable / state / format / projection → 422
All rejected at validation with a descriptive message (verified examples in the
API reference). Invalid `state` (e.g. `AK`) is not in the CONUS enum → `422`.

### Missing timestep (hour not in the archive) → silent partial data
This is subtle and important. When you request a range, the service fetches each
hour independently. If a particular hour is **not available** in HRRRZarr (a gap,
or a not-yet-published hour), that hour is marked `not_in_archive` and **silently
dropped** — the response contains only the hours that *were* available. If
**none** are available, the request resolves to **HTTP 204** ("no data found").
There is no error or warning field telling you which hours were skipped; compare
the returned `time` coordinate against what you asked for.

### NetCDF output is broken
Every `netcdf` request (point, bbox, and state) returns **HTTP 500**. Verified on
all three endpoints. Root cause: the code serializes to an in-memory NetCDF3
(scipy) buffer, which cannot encode the nanosecond `datetime64` time coordinate
(`ValueError: could not safely cast array from int64 to int32`). This affects both
the synchronous path and async job results. **Workaround for users:** request
`json` (point) or `geotiff` (bbox/state). Fix tracked in
[`../HANDOFF.md`](../HANDOFF.md#41-netcdf-output-returns-http-500-highest-impact).

### The `ALL` variable
`var=ALL` returns all ten variables stacked on a `HRRRVar` dimension. It is the
most expensive request (10× the fetch/serialize work) and, on a cold cache, will
queue the largest jobs. Fetch time is dominated by the slowest single variable
because variables are fetched concurrently.

---

## Data-quality filtering (verified from code)

Returned values are passed through a physical-plausibility filter
(`postgis_output_data_filter`) that replaces implausible/fill values with `NaN`:

| Variable(s) | Rule (values outside → `NaN`) |
|---|---|
| `TMP`, `PRES`, `DPT`, `TSOIL`, `SOILW` | must be `≥ 0` |
| `RH` | `0–100` |
| `WDIR` | `0–360` |
| `UGRD`, `VGRD`, `WSPD` | `−300..300` and `≠ 0` (filters fill values; note this means a genuine 0 m/s component is also dropped) |

Units are as listed in the [variables table](api-reference.md#hrrr-variables)
(temperatures in **Kelvin**, pressure in **Pascals**, wind in **m/s**, direction
in **degrees the wind blows *from***).

---

## Capacity notes (uncertain — measure before trusting)

- One variable/hour fetch+cache takes ~10–15 s in the observed environment; this
  scales with range length and (for `ALL`) variable count, bounded by the
  10-wide download semaphore and the 2-wide job semaphore.
- GeoTIFF sizes: a single-state single-hour GeoTIFF was ~114 KB (WI, `TMP`).
  Larger states / boxes / longer ranges scale up roughly linearly with
  area × timesteps.
- `[UNVERIFIED — sustained throughput, memory ceilings under concurrent ALL
  requests, and S3/PostGIS storage growth were not load-tested. The Dask workers
  are configured at 2 GB each; heavy concurrent ALL requests are the most likely
  memory pressure point.]`

# API reference

Narrative reference for the HRRR Data API. It **supplements** the machine-readable
schema — it does not replace it:

- **Interactive docs (authoritative):** `GET /docs` (Swagger UI)
- **Raw schema (authoritative):** `GET /openapi.json`

Treat `/openapi.json` as the source of truth for exact parameter names, types,
and enums. This page adds worked examples, exact error bodies, behavioral notes,
units, and CRS handling that the schema can't express. All examples below were
run against a live instance.

> The admin API (mounted at `/admin`, used by the Key Manager UI) is **not** in
> `/openapi.json` (it's created with `docs_url=None`). It's documented in
> [`web-ui-guide.md`](web-ui-guide.md).

---

## Base URL & versioning

All data endpoints are under:

```
/api/v1/hrrr
```

Local dev base: `http://localhost`. Production:
`https://weatherapi.services.dsi.wisc.edu` (behind Traefik).

## Authentication

Every `/api/v1/hrrr/*` route requires the header:

```
X-API-Key: <your key>
```

- Missing/invalid key → **403** `{"detail":"Unauthorized: Invalid API Key"}`
  (verified). See [`../getting-started/obtaining-api-keys.md`](../getting-started/obtaining-api-keys.md).
- There is **no rate limit** in the code (usage is recorded, not capped).

## Public (unauthenticated) endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | Welcome message |
| GET | `/health` | `{"status":"healthy"}` |
| GET | `/docs` | Swagger UI |
| GET | `/openapi.json` | OpenAPI schema |

---

## Data endpoints

There are three data endpoints. Each takes the desired **output format** as a
path segment and the query parameters as a query string.

| Endpoint | Path | Allowed formats |
|---|---|---|
| Point | `GET /api/v1/hrrr/point/{format}/` | `json`, `netcdf` |
| Bounding box | `GET /api/v1/hrrr/boundingbox/{format}/` | `netcdf`, `geotiff` |
| State | `GET /api/v1/hrrr/state/{format}/` | `netcdf`, `geotiff` |

> Format availability differs by endpoint. Requesting a format not allowed for an
> endpoint (e.g. `point/geotiff/`) returns **422**
> (`Input should be 'json' or 'netcdf'`). **`json` is point-only** (it returns a
> single value per timestamp); bbox/state return gridded rasters.
>
> ⚠️ **NetCDF is currently broken** — every `netcdf` request returns **500**. Use
> `json` (point) or `geotiff` (bbox/state) until it's fixed. See
> [`capabilities-and-limits.md`](capabilities-and-limits.md#netcdf-output-is-broken).

### Common query parameters (all endpoints)

| Param | Type | Required | Default | Notes |
|---|---|---|---|---|
| `var` | enum | yes | — | HRRR variable (see table below), or `ALL` |
| `timestamp` | datetime | yes | — | Start time, **UTC**. Flexible ISO-8601. |
| `timestamp_end` | datetime | no | = `timestamp` | End of range (inclusive). |
| `epsg` | int | no | `4326` | EPSG code of your input coords **and** the output CRS. |

**Datetime formats accepted** (all interpreted as UTC): standard ISO-8601
(`2025-07-01T00:00:00`, `2025-07-01T00:00:00Z`) and compact
(`20250701T00`, `20250701T0000`), with or without minutes/seconds/`Z`.

**Time bounds:** `timestamp` must be **after 2016-08-23T13:00Z** (start of the
HRRRZarr archive) and **before the previous whole hour** (`now − 1h`). Out-of-range
values are rejected with `422`. If `timestamp > timestamp_end` the two are
silently swapped. The span may not exceed **`MAX_TIME_RANGE_DAYS` (default 7)**
days; exceeding it → `422` (`Time range of N days exceeds the maximum of 7 days`).

**Timestep granularity:** hourly. The service enumerates every whole hour in
`[timestamp, timestamp_end]`.

### Point-specific parameters

| Param | Type | Notes |
|---|---|---|
| `lat` | float | Latitude in your `epsg`. Must fall within CONUS bounds for that projection. |
| `lon` | float | Longitude in your `epsg`. |

For EPSG:4326 the CONUS bounds are roughly `lat ∈ (24.4, 49.4)`,
`lon ∈ (−124.8, −66.9)`. Out-of-bounds → `422`
(`80.0 is outside EPSG 4326 bounds 24.4, 49.4`).

### Bounding-box-specific parameters

| Param | Type | Notes |
|---|---|---|
| `ll_lon`, `ll_lat` | float | Lower-left corner, in your `epsg`. |
| `ur_lon`, `ur_lat` | float | Upper-right corner, in your `epsg`. |

All four corners are validated against CONUS bounds for the given projection.

### State-specific parameters

| Param | Type | Notes |
|---|---|---|
| `state` | enum | Two-letter USPS code (e.g. `WI`). **48 CONUS states only** — Alaska, Hawaii, and territories are not valid. |

---

## HRRR variables

| `var` | Meaning | Units | Level | Derived? |
|---|---|---|---|---|
| `TMP` | Temperature | K | 2 m above ground | |
| `DPT` | Dew point | K | 2 m above ground | |
| `RH` | Relative humidity | % | 2 m above ground | |
| `PRES` | Pressure | Pa | surface | |
| `UGRD` | U (eastward) wind component | m/s | 10 m above ground | |
| `VGRD` | V (northward) wind component | m/s | 10 m above ground | |
| `WSPD` | Wind speed | m/s | 10 m above ground | ✔ from `UGRD`,`VGRD` |
| `WDIR` | Wind direction (**from**) | degrees (0–360) | 10 m above ground | ✔ from `UGRD`,`VGRD` |
| `TSOIL` | Soil temperature | K | 0–0.04 m below ground | |
| `SOILW` | Soil moisture | fraction | 0–0.04 m below ground | |
| `ALL` | All ten variables at once | — | — | — |

Notes:
- `WSPD`/`WDIR` are computed on the fly from the `UGRD`/`VGRD` components; a
  request for them transparently fetches those components first. Calm wind
  (both components 0) yields `WDIR = NaN`.
- `ALL` fetches every variable concurrently and returns them stacked along a
  `HRRRVar` dimension. It is the heaviest request type.
- `TSOIL`/`SOILW` come from the HRRR *pressure* archive tree; the rest from the
  *surface* tree (an internal detail, but it means soil vars can have different
  availability).

---

## Responses

### 200 OK — data was cached

Returned when **every** requested (variable, hour) is already in PostGIS. The
body is the data itself, formatted per the requested output format.

**JSON (point only)** — an `xarray.DataArray.to_dict()` structure:

```json
{
  "dims": ["time"],
  "attrs": {"hrrr_var":"TMP","hrrr_level":"2m_above_ground",
            "long_name":"Temperature","units":"K","crs":"epsg:4326",
            "download_timestamp_utc":"2026-07-21T19:50:30Z"},
  "data": [298.3736267089844],
  "coords": {"lat":{"data":43.07},"lon":{"data":-89.4},
             "time":{"dims":["time"],"data":["2025-07-01T00:00:00Z"]}},
  "name": "TMP"
}
```

**GeoTIFF (bbox / state)** — raw bytes, `Content-Type: application/octet-stream`,
`Content-Disposition: attachment; filename="TMP_WI_20250701T0000-20250701T0000.tif"`.
Float32, LZW-compressed, reprojected to your `epsg`. **Time is encoded as raster
bands** — band `1` is the first timestamp, band `2` the next, etc. (the band
value is an incrementing integer, *not* the timestamp).

### 202 Accepted — a fetch was needed

Returned when one or more requested hours are missing from the cache. A
background job is queued. Body (`JobResponse`):

```json
{
  "job_id": "03fea60e-362b-43b9-ba71-7bff89f54b4b",
  "status": "pending",
  "created_at": "2026-07-21T19:28:56Z",
  "estimated_seconds": 30,
  "estimated_ready_at": "2026-07-21T19:29:26Z",
  "status_url":  "http://localhost/api/v1/hrrr/jobs/03fea60e-...",
  "download_url":"http://localhost/api/v1/hrrr/jobs/03fea60e-.../result"
}
```

Job status progresses `pending → processing → complete`, or ends in `error` or
`cancelled` (an admin can cancel). Poll `status_url`, then GET `download_url`.

### Job endpoints

| Method | Path | Returns |
|---|---|---|
| GET | `/api/v1/hrrr/jobs/{job_id}` | Current `JobResponse` (poll this). |
| GET | `/api/v1/hrrr/jobs/{job_id}/result` | The result bytes, once `status=complete`. |

- A job is visible only to the **key that created it** — otherwise `404`.
- `/result` before completion → `404` (`Job not ready (status: processing)`).
- The result file name / content-type mirror the requested format (verified:
  `Content-Disposition: attachment; filename="TMP_43.07_-89.4_20250701T0000-20250701T0000.json"`,
  `Content-Type: application/json` for a point/JSON job).

**Consuming a downloaded result** (from the API's own description text):

```python
import httpx, xarray as xr
from io import BytesIO
r = httpx.get(download_url, headers={"X-API-Key": "wx_..."}); r.raise_for_status()

# JSON (point):
da = xr.DataArray.from_dict(r.json())

# NetCDF (once fixed): xr.open_dataset(BytesIO(r.content), engine="scipy")
# GeoTIFF: write to a temp .tif then rioxarray.open_rasterio(path)  # bands = timesteps
```

---

## Error responses

| Status | When | Body / notes |
|---|---|---|
| **403** | Missing or invalid API key | `{"detail":"Unauthorized: Invalid API Key"}` |
| **422** | Validation failure | Pydantic error list — see examples below |
| **404** | Job not found, not yours, or not ready | `{"detail":"Job not found"}` / `Job not ready (status: ...)` |
| **204** | Request valid but no data found | ⚠️ raised as an `HTTPException` *with* a detail body, which is non-standard for 204 |
| **500** | **NetCDF output** (current bug), or unexpected server error | `Internal Server Error` |

**Verified 422 examples:**

```jsonc
// invalid variable
{"detail":[{"type":"enum","loc":["query","var"],
  "msg":"Input should be 'TMP', 'PRES', 'DPT', 'RH', 'UGRD', 'VGRD', 'TSOIL', 'SOILW', 'WSPD', 'WDIR' or 'ALL'","input":"FOO"}]}

// point outside CONUS
{"detail":[{"type":"value_error","loc":["query"],
  "msg":"Value error, 80.0 is outside EPSG 4326 bounds 24.4, 49.4"}]}

// time range too long
{"detail":[{"type":"value_error","loc":["query"],
  "msg":"Value error, Time range of 14.0 days exceeds the maximum of 7 days. "}]}

// wrong format for endpoint
{"detail":[{"type":"literal_error","loc":["path","output_format"],
  "msg":"Input should be 'json' or 'netcdf'","input":"geotiff"}]}

// unsupported projection
{"detail":[{"type":"value_error","loc":["query"],
  "msg":"Value error, 9999 is an unsupported projection"}]}
```

---

## Coordinate reference systems (EPSG)

- `epsg` sets the CRS of **both** your input coordinates and the returned data.
- Supported codes are whitelisted in a bundled table
  (`data/conus_epsg_bounds_list.csv`, ~2,065 projections) that also stores each
  projection's CONUS-intersection bounding box, used for the out-of-bounds
  validation. A code not in that table → `422 ... is an unsupported projection`.
- Internally all rasters are stored in a custom HRRR projection (SRID `990099`,
  Lambert Conformal Conic on a sphere) and reprojected to your `epsg` at query
  time via PostGIS `ST_Transform`.
- Default is `4326` (WGS84 lat/lon).

---

## Worked examples

```bash
# Point, JSON, single hour (200 if cached, else 202)
curl -H "X-API-Key: $KEY" \
  "http://localhost/api/v1/hrrr/point/json/?var=TMP&timestamp=2025-07-01T00:00:00&lat=43.07&lon=-89.4&epsg=4326"

# Point, JSON, 24-hour time series
curl -H "X-API-Key: $KEY" \
  "http://localhost/api/v1/hrrr/point/json/?var=WSPD&timestamp=2025-07-01T00&timestamp_end=2025-07-02T00&lat=43.07&lon=-89.4"

# Bounding box, GeoTIFF (a small box around Madison, WI)
curl -H "X-API-Key: $KEY" -o out.tif \
  "http://localhost/api/v1/hrrr/boundingbox/geotiff/?var=TMP&timestamp=2025-07-01T00&ll_lon=-90&ll_lat=42.5&ur_lon=-89&ur_lat=43.5&epsg=4326"

# State, GeoTIFF (all of Wisconsin)
curl -H "X-API-Key: $KEY" -o wi.tif \
  "http://localhost/api/v1/hrrr/state/geotiff/?var=TMP&timestamp=2025-07-01T00&state=WI&epsg=4326"
```

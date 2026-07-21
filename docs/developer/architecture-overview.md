# Architecture overview

How the pieces fit together, and how a request flows through them. For the
line-by-line module tour see [`codebase-map.md`](codebase-map.md).

## The one-paragraph version

`weather_api` is a **caching proxy** in front of the public HRRRZarr weather
archive. Three containers cooperate: a **FastAPI** app (the public API), a
**PostGIS** database (a catalog of weather rasters + user/key/job records), and a
**Streamlit** admin UI. The API never serves HRRR data straight from source — it
serves data it has already fetched, converted to GeoTIFF, stored in a **private
S3 bucket**, and indexed in PostGIS. A request for cached data returns `200`
inline; a request that needs new data returns `202` and runs a background fetch
job.

## Deployment topology

```mermaid
flowchart TB
    client["API client<br/>(X-API-Key)"]
    admin["Admin<br/>(browser)"]

    subgraph host["Docker host"]
        traefik["Traefik<br/>(prod only, external)"]
        api["weatherapi<br/>FastAPI · :80<br/>(container: weather_api_interface)"]
        ui["key-manager-ui<br/>Streamlit · :8080"]
        db[("postgis<br/>PostgreSQL 17 + PostGIS<br/>:5432")]
    end

    hrrrzarr[("public HRRRZarr<br/>s3://hrrrzarr (anon)")]
    s3[("private S3 bucket<br/>MYS3_* GeoTIFF cache")]

    client -->|HTTPS| traefik
    admin -->|HTTPS| traefik
    traefik --> api
    traefik --> ui
    ui -->|/admin over HTTP| api
    api -->|SQL| db
    api -->|read chunks| hrrrzarr
    api -->|read/write GeoTIFFs| s3
    db -.->|out-DB rasters via /vsis3/| s3

    classDef ext fill:#eee,stroke:#888;
    class hrrrzarr,s3,traefik ext;
```

- In **local** dev (`docker-compose-local.yml`) there is no Traefik; ports 80 and
  8080 are published directly and clients hit `http://localhost` / `:8080`.
- In **production** (`docker-compose.yml`) Traefik terminates TLS and routes
  `weatherapi.services.dsi.wisc.edu` → API and
  `manage-weatherapi.services.dsi.wisc.edu` → UI. Traefik lives on an `external`
  network managed outside this repo.
- The PostGIS container runs **two logical databases**: the raster catalog DB
  (`POSTGRES_DB`) and the auth DB (`AUTHDB_NAME`). See
  [`database-schema.md`](database-schema.md).

## Request lifecycle

```mermaid
flowchart TD
    A["GET /api/v1/hrrr/{shape}/{format}/"] --> B{"verify X-API-Key"}
    B -->|invalid| B403["403 Unauthorized"]
    B -->|valid| C{"validate params<br/>(var, time, coords, epsg)"}
    C -->|bad| C422["422 Validation error"]
    C -->|ok| D{"all (var, hour)<br/>already in PostGIS?"}

    D -->|yes: cache hit| E["get_data():<br/>query PostGIS → format"]
    E --> E200["200 OK + inline data<br/>(record usage)"]

    D -->|no: cache miss| F["create BatchJob (pending)<br/>+ schedule background task"]
    F --> F202["202 Accepted + job_id"]

    F202 -.->|client polls| G["GET /jobs/{job_id}"]
    F -.->|background| H["run_batch_job:<br/>fetch → S3 → PostGIS → format → S3 result"]
    H --> I["status: complete"]
    G --> J["GET /jobs/{job_id}/result → bytes"]
```

Key facts:
- `count_missing_for_request` decides 200 vs 202. If even one requested hour is
  uncached, the whole request goes async.
- The background job is a FastAPI `BackgroundTask`; it acquires a global
  semaphore (`MAX_CONCURRENT_BATCH_JOBS`, default 2) before doing work.
- `/point/` supports `json`/`netcdf`; `/boundingbox/` and `/state/` support
  `netcdf`/`geotiff`. (NetCDF is currently broken — see
  [`../end-user/capabilities-and-limits.md`](../end-user/capabilities-and-limits.md#netcdf-output-is-broken).)

## Data fetch & cache pipeline

This is what runs on a cache miss (both in the async job and in `cache_cli`):

```mermaid
flowchart LR
    subgraph fetch["for each missing (var, hour)"]
        Z["read from HRRRZarr<br/>(anon s3fs + xarray + Dask)"] --> C{"calculated var?<br/>(WSPD/WDIR)"}
        C -->|yes| K["compute from UGRD/VGRD<br/>(cached deps or fresh)"]
        C -->|no| N["use raw field"]
        K --> T["write float32 GeoTIFF<br/>(LZW, predictor=3, 128² tiles)"]
        N --> T
        T --> U["upload to private S3<br/>YYYY/MM/DD/HH/VAR_YYYYMMDDHH.tif"]
        U --> R["register in PostGIS<br/>(raster2pgsql; in-DB if recent, else out-DB)"]
    end
    R --> Q["query PostGIS<br/>(point=ST_Value · bbox/state=ST_AsGDALRaster)"]
    Q --> F["format: JSON / GeoTIFF / (NetCDF)"]
```

Notes:
- **Concurrency:** within a fetch, up to 10 (var, hour) downloads run
  concurrently (an `asyncio.Semaphore(10)`). In `cache_cli`, variables are
  processed **sequentially** so total concurrent HRRRZarr connections stay ~10 —
  this is deliberate (avoids connection-pool exhaustion; see the `cache.py`
  docstring).
- **Calculated variables:** `WSPD`/`WDIR` are derived from `UGRD`/`VGRD`. If those
  components are already cached, they're read from S3 and combined; otherwise
  they're fetched from HRRRZarr first.
- **Storage tier:** `_should_store_indb` decides in-DB vs out-DB based on age vs
  `INDB_RETENTION_MONTHS`. See [`caching-subsystem.md`](caching-subsystem.md).
- **Query shape:** point queries return floats (`ST_Value`); bbox/state queries
  return GeoTIFF bytes (`ST_AsGDALRaster`) built from the clipped, unioned,
  reprojected raster.

## Background tasks (app lifespan)

On startup (`lifespan.py`) the API launches two long-running loops and seeds the
auth DB:
- **Hourly cache refresh** — wakes `HRRR_FETCH_DELAY_MINUTES` past each hour and
  caches the last `HRRR_LOOKBACK_HOURS` hours of all variables.
- **Daily rollover** — every 24 h, moves in-DB rasters older than
  `INDB_RETENTION_MONTHS` to out-DB (only if retention > 0).

## Cross-cutting concerns

- **Auth:** an `X-API-Key` header, SHA-256-hashed and looked up in the auth DB
  (`api_keys`). The admin UI uses session-cookie auth against the `/admin`
  sub-app. See [`codebase-map.md`](codebase-map.md#the-auth-package).
- **Logging:** a queue-based logger writes to `logs/weatherapi.log` (rotating).
- **Performance tracing:** an HTTP middleware times each request's internal steps
  and appends a record to `logs/perf_log.jsonl`; `perf/plot.py` visualizes it.
- **Config:** most settings come from environment variables (see
  [`deployment-guide.md`](deployment-guide.md)); a small `api_config.json` holds
  file paths/URLs for the HRRR projection params, state shapefile, and EPSG CSV.

## Technology choices at a glance

| Concern | Choice |
|---|---|
| Web framework | FastAPI (Python 3.13) |
| Env / deps | Pixi (conda-forge) |
| Array/data | xarray, rioxarray, Zarr, NetCDF, Dask |
| Object store client | `s3fs` (anon read of HRRRZarr), `boto3` (private bucket) |
| Spatial store | PostGIS 17 + `postgis_raster`, `raster2pgsql`, `psycopg` v3 |
| ORM (auth/jobs) | SQLAlchemy 2 |
| Admin UI | Streamlit |
| Lint/format | ruff (+ pre-commit) |
| Reverse proxy (prod) | Traefik |

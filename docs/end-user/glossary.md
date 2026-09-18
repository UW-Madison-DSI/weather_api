# Glossary

Terms you'll meet in this codebase and its docs. Written for someone new to
weather data and geospatial storage.

### HRRR (High-Resolution Rapid Refresh)
A NOAA numerical weather-prediction model covering the contiguous US at ~3 km
resolution, updated hourly. This service serves HRRR **analysis** fields (the
model's best estimate of conditions at each past hour), not forecasts.

### HRRRZarr
A public, cloud-optimized copy of the HRRR archive stored as
[Zarr](https://zarr.dev/) on Amazon S3 (`s3://hrrrzarr`), maintained by the
University of Utah. This service reads from it **anonymously** (no credentials)
as its upstream data source. Archive starts 2016-08-23.

### Zarr
A storage format for chunked, compressed N-dimensional arrays, designed for
cloud/object storage — you can read one chunk without downloading the whole
array. HRRRZarr uses it; this service reads Zarr via `s3fs` + `xarray`.

### CONUS
**Con**tiguous **U**nited **S**tates — the lower 48 (excludes Alaska, Hawaii, and
territories). The service's entire coverage area.

### Variable (HRRR variable / `HRRRVar`)
A physical field: `TMP` (temperature), `DPT` (dew point), `RH` (relative
humidity), `PRES` (pressure), `UGRD`/`VGRD` (wind components), `WSPD`/`WDIR`
(wind speed/direction, derived), `TSOIL`/`SOILW` (soil temperature/moisture),
and `ALL` (all of them).

### UGRD / VGRD
The **U** (eastward) and **V** (northward) components of the wind vector, in m/s.
The raw form in which HRRR ships wind.

### WSPD / WDIR (derived variables)
**W**ind **SP**ee**D** = `sqrt(UGRD² + VGRD²)`; **W**ind **DIR**ection = the
compass direction the wind blows *from*, in degrees (0–360), via `arctan2`. Both
are computed by this service from `UGRD`/`VGRD`; when both components are 0,
`WDIR` is `NaN`.

### CRS / EPSG code
A **C**oordinate **R**eference **S**ystem defines how coordinates map to
locations on Earth. An **EPSG code** is a numeric ID for a specific CRS — e.g.
`4326` is WGS84 lat/lon (GPS coordinates). You pass an `epsg` to say what CRS
your input coordinates use and what CRS you want results in.

### SRID
**S**patial **R**eference **ID** — PostGIS's term for an EPSG-like code stored in
its `spatial_ref_sys` table. This project registers a **custom SRID `990099`**
for the HRRR grid (see below).

### SRID 990099 (the HRRR projection)
HRRR data lives on a Lambert Conformal Conic projection on a *spherical* earth
(radius 6,371,229 m, standard parallels 38.5°, central meridian 262.5°). This is
not a standard EPSG code, so the project registers it by hand as SRID `990099`
(`auth_name = 'NOAA'`) in the database. All rasters are stored in this SRID and
reprojected to the caller's `epsg` at query time.

### LCC (Lambert Conformal Conic)
The map projection HRRR uses — good for mid-latitude regions spanning more
east-west than north-south, like CONUS.

### PostGIS
A spatial extension to PostgreSQL. This project uses its **raster** support
(`postgis_raster`) to store and spatially query gridded weather data — clip to a
bounding box or state, sample a point, reproject — all in SQL.

### raster2pgsql
A PostGIS command-line tool that loads a raster (GeoTIFF) into a PostGIS table.
With `-R` it registers an **out-DB** reference (the pixels stay in the file, e.g.
on S3); without `-R` it copies the pixels **in-DB**. This service shells out to it
for every raster it registers.

### In-DB vs out-DB rasters
Two storage tiers for the same catalog:
- **In-DB** — raster pixels copied into PostGIS. Fast to query, uses DB storage.
  Used for recent data (within `INDB_RETENTION_MONTHS`).
- **Out-DB** — PostGIS stores only a pointer to the GeoTIFF on S3 (read via GDAL
  `/vsis3/`). Cheap on DB storage, slower to read. Used for older data.
A daily "rollover" task moves aged in-DB rasters to out-DB.

### `/vsis3/`
A GDAL "virtual file system" prefix that lets GDAL/PostGIS read a file directly
from S3 as if it were local (`/vsis3/<bucket>/<key>`). It's how out-DB rasters
point at S3.

### GeoTIFF
A TIFF image with embedded geospatial metadata (CRS, extent). This service stores
each (variable, hour) as a float32, LZW-compressed, 128×128-tiled GeoTIFF, and
can return bounding-box/state results as GeoTIFFs. **Time is encoded as bands**:
band 1 = first timestamp, band 2 = second, etc.

### NetCDF
A common scientific array file format (used heavily in climate/weather),
supported as an output format on all endpoints. Its `time` coordinate is returned
tz-naive UTC (xarray/NetCDF can't serialize tz-aware datetimes) — see
[datetimes and output formats](capabilities-and-limits.md#datetimes-and-output-formats).

### xarray / DataArray / Dataset
The Python library this service uses to represent labeled N-dimensional arrays.
A `DataArray` is one variable with named dimensions/coordinates (e.g. `time`,
`lat`, `lon`); a `Dataset` is a collection of them. JSON responses are a
`DataArray` serialized with `.to_dict()`.

### Dask
A parallel-computing library. Here a local Dask cluster parallelizes the
downloading of HRRRZarr chunks during a fetch.

### s3fs / boto3
`s3fs` is a filesystem-style interface to S3 (used for anonymous reads of the
public HRRRZarr archive). `boto3` is the AWS SDK (used for authenticated
read/write to the *private* bucket where this service caches GeoTIFFs).

### Batch job (202 flow)
When requested data isn't cached, the API returns HTTP **202** with a `job_id`
instead of data. A background job fetches/caches the data, then the result is
downloadable. See [`api-reference.md`](api-reference.md#202-accepted--a-fetch-was-needed).

### Auth DB vs raster DB
Two PostgreSQL databases in the one PostGIS container: the **raster DB**
(`POSTGRES_DB`) holds weather rasters + state geometries; the **auth DB**
(`AUTHDB_NAME`, default `auth_db`) holds users, API keys, sessions, usage, and
batch-job records.

### Pixi
The environment/dependency manager this project uses (conda-forge based),
replacing pip/conda/poetry. Commands run as `pixi run <task>`.

### Traefik
A reverse proxy / load balancer. In production it terminates TLS and routes the
public hostnames to the API and admin UI containers. It is managed **outside**
this repo (the prod compose file joins an `external` Traefik network).

# Quickstart — local instance + first API call

Goal: from a fresh clone to a successful API call in under an hour. This is the
**local development** path (no Traefik, ports published directly). For production
deployment see [`../developer/deployment-guide.md`](../developer/deployment-guide.md).

## Prerequisites

- **Docker** (with `docker compose`). This is the only hard requirement — the
  three services and their heavy geospatial dependencies all run in containers.
- **git**.
- **Credentials you must supply** (there is no way around these):
  - A **PostgreSQL password** (you choose it).
  - **Admin bootstrap values**: an admin email, an admin UI password, and an
    admin API key (you choose these — they seed the first admin user + key).
  - **S3 credentials** for a private bucket (`MYS3_*`). The service *stores*
    fetched GeoTIFFs here and reads them back. Without a reachable bucket, data
    caching will fail (validation and the job-queue mechanics still work, but no
    data will be served). If you don't have a bucket yet, see the note at the end.
  - **SMTP settings** are only needed if you want self-service registration /
    password-reset emails to actually send. You can leave placeholders for a
    pure API test.

## 1. Clone and configure

```bash
git clone git@github.com:UW-Madison-DSI/weather_api.git
cd weather_api
cp example.env .env
```

Edit `.env`. The variables that matter most for a first run:

```ini
POSTGRES_USER=postgres
POSTGRES_PASSWORD=<choose-one>
POSTGRES_DB=postgres
AUTHDB_NAME=auth_db

# Admin bootstrap — these seed the first admin user and its API key on startup.
API_ADMIN_USER_EMAIL=admin@example.com
API_ADMIN_UI_PASSWORD=<choose-one>
API_ADMIN_KEY=<choose-a-long-random-string>   # ← this is your first API key

# Private S3 bucket where fetched GeoTIFFs are stored/read.
MYS3_ACCESS_KEY_ID=<key>
MYS3_SECRET_ACCESS_KEY=<secret>
MYS3_S3_ENDPOINT=my.s3.endpoint.tld    # host only, no https://
MYS3_DEFAULT_REGION=<region>
MYS3_VIRTUAL_HOSTING=FALSE             # FALSE → path-style addressing (non-AWS S3)
MYS3_BUCKET_NAME=weatherapi
```

A full annotated table of **every** environment variable is in
[`../developer/deployment-guide.md`](../developer/deployment-guide.md).

> The app **fails fast on startup** if `API_ADMIN_USER_EMAIL`,
> `API_ADMIN_UI_PASSWORD`, or `API_ADMIN_KEY` are unset — this is intentional, so
> you always have a way in.

## 2. Start the stack

```bash
docker compose -f docker-compose-local.yml up
```

This starts three containers:

| Container | Service | Port |
|---|---|---|
| `weather_api_postgis_db` | PostGIS 17 + raster | 5432 (internal) |
| `weather_api_interface` | FastAPI app | <http://localhost:80> |
| `weather_api_key_manager_ui` | Streamlit admin UI | <http://localhost:8080> |

The API waits for the database to report healthy before starting. First-time
startup also provisions the database (PostGIS extensions, the custom HRRR
projection, the raster catalog table, and the downloaded US-states shapefile).

**Confirm it's up:**

```bash
curl http://localhost/health          # {"status":"healthy"}
open http://localhost/docs            # Swagger UI (interactive API docs)
```

## 3. Get an API key

The simplest key is the **admin key you set as `API_ADMIN_KEY`** — it's seeded
into the auth database on startup and works immediately. Use that for your first
call.

For issuing keys to normal users, see
[`obtaining-api-keys.md`](obtaining-api-keys.md) and the admin UI at
<http://localhost:8080>.

## 4. Make your first call

Requests go to `/api/v1/hrrr/{shape}/{format}/` with the API key in the
`X-API-Key` header. Try a **point** request (JSON output):

```bash
curl -s -H "X-API-Key: $API_ADMIN_KEY" \
  "http://localhost/api/v1/hrrr/point/json/?var=TMP&timestamp=2025-07-01T00:00:00&lat=43.07&lon=-89.4&epsg=4326"
```

**Two possible outcomes** (both are success):

- **HTTP 200** — the data was already cached. You get the values inline:
  ```json
  {"dims":["time"],
   "attrs":{"hrrr_var":"TMP","units":"K","crs":"epsg:4326", ...},
   "data":[298.37],
   "coords":{"lat":{"data":43.07},"lon":{"data":-89.4},
             "time":{"data":["2025-07-01T00:00:00"]}},
   "name":"TMP"}
  ```
  (`298.37 K` ≈ 25 °C — a plausible July morning in Madison, WI.)

- **HTTP 202** — the data wasn't cached yet, so a background job was created:
  ```json
  {"job_id":"...","status":"pending","estimated_seconds":30,
   "status_url":"http://localhost/api/v1/hrrr/jobs/...",
   "download_url":"http://localhost/api/v1/hrrr/jobs/.../result"}
  ```
  Poll `status_url` until `status` is `complete`, then GET `download_url`:
  ```bash
  curl -H "X-API-Key: $API_ADMIN_KEY" http://localhost/api/v1/hrrr/jobs/<job_id>
  curl -H "X-API-Key: $API_ADMIN_KEY" http://localhost/api/v1/hrrr/jobs/<job_id>/result -o out.json
  ```

The 202 path requires a reachable `MYS3_*` bucket and outbound network access to
the public HRRRZarr archive. A single variable/hour takes ~15 s.

Full endpoint reference, all parameters, output formats, and error codes:
[`../end-user/api-reference.md`](../end-user/api-reference.md).

## 5. (Optional) Pre-populate the cache

So that later requests return `200` immediately, cache a date range up front:

```bash
docker exec -d weather_api_interface \
  pixi run python -m weather_api.cache_cli --start 2025-07-01T00 --end 2025-07-02T00
docker logs -f weather_api_interface        # watch progress
```

This fetches **all 10 variables** for every hour in the range. Details and
options in [`../developer/caching-subsystem.md`](../developer/caching-subsystem.md).

## Known gotchas for a first run

- **Datetimes come back tz-naive UTC** (e.g. `2025-07-01T00:00:00`, no offset) so
  JSON and NetCDF stay consistent — see
  [`../end-user/capabilities-and-limits.md`](../end-user/capabilities-and-limits.md#datetimes-and-output-formats).
- **A fresh install has an empty cache**, so your first request for any given
  (variable, hour) will be a `202`. This is expected.
- **CONUS only** — latitude/longitude outside the contiguous US, and the states
  Alaska/Hawaii, are rejected with `422`.

## No S3 bucket yet?

You can still explore auth, validation, `/docs`, and the admin UI without a
working bucket — those don't touch S3. Only the actual *data* path (caching and
serving GeoTIFFs) needs it. Any S3-compatible store works (AWS S3, MinIO,
Ceph/RadosGW, UW's on-prem S3); set `MYS3_VIRTUAL_HOSTING=FALSE` for path-style
(non-AWS) endpoints.

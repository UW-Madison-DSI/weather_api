# Deployment guide

How to configure and deploy the stack, with a **complete** environment-variable
reference (the old README's table was incomplete and partly wrong).

---

## Images & build

CI (`.github/workflows/build.yml`) builds and pushes two images to GHCR on every
push to `main` (the UI image only when `key_manager_ui/**` changes):

- `ghcr.io/uw-madison-dsi/weatherapi`
- `ghcr.io/uw-madison-dsi/key-manager-ui`

The API image is a **multi-stage Pixi build** (`weather_api/Dockerfile`): stage 1
installs the locked environment (`pixi install --frozen`); stage 2 copies the
env + `api_config.json` + `data/` + `src/` + `favicon.ico`. Its default `CMD` is
`pixi run fastapi run src/weather_api/main.py --port 80`, but the compose files
override the command to run uvicorn with `--reload`.

The PostGIS image (`postgis_db/Dockerfile`) extends `postgis/postgis:17-3.5` and
adds `curl`/`unzip` for the first-boot state-shapefile download.

## Production deployment (DSI server, behind Traefik)

`docker-compose.yml` is the production topology. It assumes:

- A **Traefik** reverse proxy already running on the host, attached to an
  **external** Docker network named `traefik_network`. This repo does **not**
  manage Traefik — it only attaches to it and sets routing labels.
- TLS via a Traefik cert resolver named `myresolver` (defined in the external
  Traefik config, not here).
- Public hostnames:
  - API → `weatherapi.services.dsi.wisc.edu`
  - Admin UI → `manage-weatherapi.services.dsi.wisc.edu`

Deploy:

```bash
git clone git@github.com:UW-Madison-DSI/weather_api.git && cd weather_api
cp example.env .env         # fill in real values (see the table below)
docker compose up -d        # uses docker-compose.yml
```

> `[UNVERIFIED — the exact production host, its Traefik config, its
> secrets/backup story, and any orchestration around it are outside this repo.
> Confirm with DSI. Git history shows deploys to a "services.dsi" host but no
> deploy procedure.]`

For local/dev deployment use `docker-compose-local.yml` instead (ports 80/8080,
no Traefik) — see [`local-dev-setup.md`](local-dev-setup.md).

---

## Environment variables — complete reference

All configuration is via a repo-root `.env` (git-ignored), loaded by every
service (`env_file: .env`) and by `python-dotenv` in code. Start from
`example.env`.

### Database

| Variable | Example / default | Used by | Purpose |
|---|---|---|---|
| `POSTGRES_USER` | `postgres` | all | Postgres role (both databases). |
| `POSTGRES_PASSWORD` | *(you set)* | all | Postgres password. |
| `POSTGRES_DB` | `postgres` | raster layer | **Raster catalog** DB name. |
| `AUTHDB_NAME` | `auth_db` | auth layer | **Auth** DB name. |
| `LOCAL_DATABASE_FOLDER` | `./pgdata/db` | compose | Host path bind-mounted as the Postgres data dir. |
| `POSTGRES_HOST` † | `postgis` | `routes_admin` catalog conn | DB host for the admin catalog endpoints. |
| `POSTGRES_PORT` † | `5432` | `routes_admin` catalog conn | DB port for the admin catalog endpoints. |
| `CATALOG_QUERY_TIMEOUT_MS` † | `60000` | `routes_admin` | `statement_timeout` for catalog-stats/coverage queries. |

### Private S3 bucket (GeoTIFF cache)

| Variable | Example / default | Purpose |
|---|---|---|
| `MYS3_ACCESS_KEY_ID` | *(you set)* | Access key for the private bucket. |
| `MYS3_SECRET_ACCESS_KEY` | *(you set)* | Secret key. |
| `MYS3_S3_ENDPOINT` | `my.s3.endpoint.tld` | Endpoint **host only** (no `https://` — the code prepends it). |
| `MYS3_DEFAULT_REGION` | `region` | Region (match your endpoint). |
| `MYS3_VIRTUAL_HOSTING` | `FALSE` | `FALSE` → path-style addressing (needed for most non-AWS S3). `TRUE` → virtual-host style. |
| `MYS3_BUCKET_NAME` | `weatherapi` | Bucket name. |

> ⚠️ **Naming gotcha (was wrong in the old README):** the application reads
> **`MYS3_*`**, not `AWS_*`. The compose files remap `MYS3_*` → `AWS_*`
> *inside the postgis container* so GDAL/`raster2pgsql` can read out-DB rasters,
> and `register_raster` sets `AWS_*` in the `raster2pgsql` subprocess env. You
> only ever set `MYS3_*`. (A legacy `S3_BUCKET_NAME` fallback exists in two dead
> code paths — ignore it.)

### GDAL / raster

| Variable | Example / default | Purpose |
|---|---|---|
| `GDAL_DISABLE_READDIR_ON_OPEN` | `YES` | Perf: stops GDAL listing the S3 "directory" on each out-DB read. |

### State boundaries

| Variable | Example / default | Purpose |
|---|---|---|
| `SHAPEFILE_URL` | Census `cb_2018_us_state_500k` zip | Downloaded on first DB boot and loaded as the states table. |

### Admin bootstrap (required — app won't start without these)

| Variable | Example / default | Purpose |
|---|---|---|
| `API_ADMIN_USER_EMAIL` | `admin@example.com` | Seeds the first admin user. |
| `API_ADMIN_UI_PASSWORD` | *(you set)* | That admin's UI password. |
| `API_ADMIN_KEY` | *(you set, long random)* | Seeds the first admin **API key** (this string is a working key). |

### API ↔ UI wiring & auth policy

| Variable | Example / default | Purpose |
|---|---|---|
| `API_URL` | `http://weatherapi:80/admin` | Base URL the UI uses to reach the admin API. |
| `STREAMLIT_URL` | `http://localhost:8080` | Where the API redirects users after email confirm/reset. |
| `SESSION_DURATION_MINUTES` | `60` | Admin-UI session lifetime. |
| `MINIMUM_PASSWORD_LENGTH` | `8` | Password policy for register/reset. |

### Email (SMTP) — needed for self-service registration/reset

| Variable | Example / default | Purpose |
|---|---|---|
| `SMTP_HOST` | `smtp.example.com` | SMTP server (empty ⇒ no host; sending will fail). |
| `SMTP_PORT` | `587` (code default 25) | SMTP port. |
| `SMTP_FROM` | `noreply@example.com` (code default `info@weatherapi.wisc.edu`) | From address. |
| `BASE_URL` | `http://localhost:80` | Public API URL used to build confirmation/reset links. |

### Logging

| Variable | Example / default | Purpose |
|---|---|---|
| `LOG_LEVEL` | `20` (INFO); code default 40 (ERROR) if unset | App log level (Python numeric level). |
| `UVICORN_LOG_LEVEL` | `info` | uvicorn `--log-level` (compose command). |
| `LOG_PATH` | `./logs/` | Log directory (mounted into the API container). |

### Data paths

| Variable | Example / default | Purpose |
|---|---|---|
| `EPSG_DEFINITIONS_CSV_PATH` | `/app/data/conus_epsg_bounds_list.csv` | The EPSG-bounds whitelist. **Container path** — on the host, point it at `weather_api/data/...`. Read at import time. |

### Behavior tuning

| Variable | Example / default | Purpose |
|---|---|---|
| `INDB_RETENTION_MONTHS` | `1`; **code default 0** | In-DB hot-window size in months (0 ⇒ everything out-DB). |
| `HRRR_FETCH_DELAY_MINUTES` | `10` | Minutes past the hour the hourly refresh runs. |
| `HRRR_LOOKBACK_HOURS` | `3` | Hours refreshed each cycle. |
| `MAX_TIME_RANGE_DAYS` | `7`; **validator default 7, docs-text default 31** | Max span per request (see note). |
| `MAX_CONCURRENT_BATCH_JOBS` | `2` | Simultaneous fetch jobs (semaphore). |

† = **read by code but absent from `example.env`.** They have in-code defaults, so
the app runs without them, but add them to your `.env` for clarity.

> **`MAX_TIME_RANGE_DAYS` caveat:** the enforcing validator defaults to **7**;
> the `/docs` description text is built from a separate default of **31** in
> `main.py`. They only agree because `example.env` sets 7. Set it explicitly.

---

## Secrets handling

- Secrets live only in the git-ignored `.env` (both `.gitignore` and
  `.dockerignore` exclude it; the built image does **not** contain `.env`). There
  is **no** secrets manager / vault integration in this repo.
- Sensitive values: `POSTGRES_PASSWORD`, `API_ADMIN_UI_PASSWORD`, `API_ADMIN_KEY`,
  `MYS3_ACCESS_KEY_ID`/`MYS3_SECRET_ACCESS_KEY`, and SMTP creds.
- API keys and UI passwords are stored **hashed** in the DB (SHA-256 and bcrypt
  respectively); the raw `.env` values are the only plaintext copies — protect
  the `.env`.
- `[UNVERIFIED — how secrets are provisioned on the production DSI host (env
  injection, a managed `.env`, etc.) is not in this repo. Confirm with DSI.]`

## CI/CD summary

| Workflow | Trigger | Does |
|---|---|---|
| `lint.yml` | push/PR to `main` | `pixi run lint` + `pixi run format-check` (scope: `weather_api/src` only) |
| `test.yml` | push/PR to `main` (+ callable) | `pixi run -e test pytest` (all external services mocked — see [`testing.md`](testing.md)) |
| `build.yml` | push to `main` (+ manual) | runs tests, then builds & pushes the two GHCR images |

There is **no CD step** in the repo — building the image is automated, but
deploying it to the DSI host is a manual/out-of-repo step.

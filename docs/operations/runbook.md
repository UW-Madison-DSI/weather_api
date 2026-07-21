# Operations runbook

Practical procedures for running the stack: lifecycle, monitoring, caching,
backup/restore, key management, and diagnosing common failures. Commands assume
the **local** stack (container names from `docker-compose-local.yml`); in
production the UI container is `weather_api_manager` (not
`weather_api_key_manager_ui`) — otherwise the same.

Container names:
`weather_api_postgis_db` · `weather_api_interface` · `weather_api_key_manager_ui`

Set these once per shell for the DB commands below:
```bash
export PGUSER=$(grep -E '^POSTGRES_USER=' .env | cut -d= -f2- | tr -d '"')
export PGDB=$(grep -E '^POSTGRES_DB=' .env | cut -d= -f2- | tr -d '"')
export AUTHDB=$(grep -E '^AUTHDB_NAME=' .env | cut -d= -f2- | tr -d '"')
```

---

## Lifecycle

```bash
# start / stop (keeps data)
docker compose -f docker-compose-local.yml up -d
docker compose -f docker-compose-local.yml down

# restart just the API (e.g. after an env change)
docker compose -f docker-compose-local.yml restart weatherapi

# status
docker ps --format '{{.Names}}\t{{.Status}}' | grep weather
```

> `down` keeps the DB (it's a bind-mount at `${LOCAL_DATABASE_FOLDER}`, default
> `./pgdata/db`). `down -v` removes named volumes but **not** the bind-mounted
> `pgdata` — to wipe the DB you delete that folder (see "Re-provision the DB").

## Health & logs

```bash
curl -s http://localhost/health                 # {"status":"healthy"}
docker logs -f weather_api_interface             # API logs (also logs/weatherapi.log)
docker logs -f weather_api_postgis_db            # DB logs
docker logs -f weather_api_key_manager_ui        # UI logs
```

Log locations:
- **API app log:** `logs/weatherapi.log` (rotating, mounted from `LOG_PATH`).
- **Perf log:** `logs/perf_log.jsonl` (per-request step timings; visualize with
  `weather_api/src/weather_api/perf/plot.py`).
- **Container stdout/stderr:** `docker logs`.

## Monitor the cache / data coverage

Fastest: **Admin UI → Raster Catalog** (`http://localhost:8080`) for totals,
per-variable × storage-type counts, and a coverage report.

By SQL:
```bash
docker exec weather_api_postgis_db psql -U "$PGUSER" -d "$PGDB" -c \
 "SELECT data_var, storage_type, COUNT(*) tiles, MIN(timepoint), MAX(timepoint)
  FROM conus_raster_catalog GROUP BY 1,2 ORDER BY 1,2;"
```
An **empty** result means nothing is cached yet — every data request will be a
`202`. That's expected on a fresh deployment; pre-populate with `cache_cli`.

---

## Re-cache / backfill data

Pre-populate a date range (all 10 variables). Fire-and-forget inside the
container, then watch logs:

```bash
docker exec -d weather_api_interface \
  pixi run python -m weather_api.cache_cli --start 2025-07-01T00 --end 2025-08-01T00
docker logs -f weather_api_interface
```

- Recent hours are also kept warm automatically by the hourly refresh loop.
- Use `--retention-months N` to force recent data in-DB (or set
  `INDB_RETENTION_MONTHS`). **There is no `--in-db` flag.**
- Non-zero exit ⇒ some hours were `not_in_archive` (a gap in HRRRZarr, or repeated
  fetch failure — check the per-variable report and logs).
- Full details: [`../developer/caching-subsystem.md`](../developer/caching-subsystem.md).

## Backup & restore

### The private S3 bucket is the durable copy
Every cached GeoTIFF lives in the `MYS3_*` bucket
(`YYYY/MM/DD/HH/VAR_YYYYMMDDHH.tif`) as well as (sometimes) in PostGIS. The bucket
is effectively the system of record for weather data — **back it up / know its
retention policy** (`[UNVERIFIED — bucket backup/retention is external to this
repo]`).

### Restore the catalog from S3
If PostGIS raster data is lost but the bucket survives, rebuild the catalog:

```bash
# preview
docker exec weather_api_interface pixi run python -m weather_api.restore_cli --dry-run
# do it (concurrency via --workers; re-register everything via --force)
docker exec weather_api_interface pixi run python -m weather_api.restore_cli --workers 8
```
Restore scans the bucket, parses each key, and re-registers each raster (tier
decided by age vs `INDB_RETENTION_MONTHS`). Exits non-zero if any registration
errored.

### Back up the auth DB (users, keys, jobs, usage)
The auth DB is **not** reconstructable from S3 — back it up separately:

```bash
# dump
docker exec weather_api_postgis_db pg_dump -U "$PGUSER" -d "$AUTHDB" -Fc -f /tmp/auth.dump
docker cp weather_api_postgis_db:/tmp/auth.dump ./auth_$(date +%F).dump
# restore
docker cp ./auth_YYYY-MM-DD.dump weather_api_postgis_db:/tmp/auth.dump
docker exec weather_api_postgis_db pg_restore -U "$PGUSER" -d "$AUTHDB" --clean /tmp/auth.dump
```

You can dump the raster DB the same way, but for large in-DB rasters the S3
bucket + `restore_cli` is the lighter recovery path.

### Re-provision the DB from scratch
The `postgis_db/docker-entrypoint-initdb.d/` scripts run **only on an empty data
dir**. To re-run them (e.g. after changing provisioning SQL):
```bash
docker compose -f docker-compose-local.yml down
rm -rf ./pgdata/db            # DESTRUCTIVE — wipes both databases
docker compose -f docker-compose-local.yml up -d
```
> ⚠️ This deletes users, keys, and jobs too. Back up the auth DB first.

---

## Key management & rotation

Day-to-day (create/deactivate/delete keys, promote users) is done in the
**Admin UI** — see [`../end-user/web-ui-guide.md`](../end-user/web-ui-guide.md).

- **Deactivate a compromised key:** UI → Key Usage / User Management →
  Deactivate. Effective immediately (`verify_api_key` requires `is_active`).
- **Rotate the admin key (`API_ADMIN_KEY`):** the bootstrap only seeds an admin
  key if the admin user has none. To rotate, generate a new admin key **through
  the UI** (log in as the admin, generate a key) and update any operator scripts;
  deactivate/delete the old key. Changing the `.env` value alone won't reseed if
  a key already exists.
- Keys are stored only as SHA-256 hashes — you cannot recover a lost plaintext,
  only issue a new key.

---

## Common failure modes & diagnosis

| Symptom | Likely cause | Diagnosis / fix |
|---|---|---|
| **NetCDF request → 500** | Known code bug (int64 time coord + scipy backend) | Not a config issue. Use `json`/`geotiff`; fix per [`../HANDOFF.md`](../HANDOFF.md#41-netcdf-output-returns-http-500-highest-impact). |
| **All data requests → 403** | Missing/invalid `X-API-Key` | Confirm the header and that the key `is_active`. Bogus key returns `{"detail":"Unauthorized: Invalid API Key"}`. |
| **Every request → 202 (never 200)** | Empty/sparse cache | Expected when nothing is cached. Pre-populate with `cache_cli`; verify with the catalog query above. |
| **Job stuck `pending`** | Both job slots busy (`MAX_CONCURRENT_BATCH_JOBS=2`) or the background task isn't progressing | Check Admin UI → Batch Jobs (active) and API logs. Other jobs must finish first; a wedged job can be cancelled from the UI. |
| **Job → `error`** | S3 unreachable/creds wrong, or HRRRZarr fetch failed | Check API logs for the traceback; verify `MYS3_*` and outbound network. Confirm the hour exists in HRRRZarr. |
| **Caching "succeeds" but data missing** | S3 upload ok but PostGIS registration failed | `cache_cli` has a repair pass; check the report for `not_in_archive` and the `raster2pgsql` stderr in logs. |
| **`503` on Raster Catalog page** | Admin can't reach the raster DB | Check `POSTGRES_HOST/PORT`, DB health, and `CATALOG_QUERY_TIMEOUT_MS` (long scans can time out). |
| **API won't start** | Missing admin bootstrap env | `init_auth_db` raises if `API_ADMIN_USER_EMAIL`/`API_ADMIN_UI_PASSWORD`/`API_ADMIN_KEY` are unset. Set them. |
| **API can't reach DB on boot** | DB not healthy yet | Compose waits for the postgis healthcheck; check `docker logs weather_api_postgis_db`. |
| **State endpoint returns nothing** | States table missing/not reprojected | `SELECT COUNT(*), ST_SRID(geom) FROM cb_2018_us_state_500k GROUP BY 2;` should show 56 rows @ SRID 990099. |
| **UI logs admins out randomly** | Transient API error treated as session expiry | Check API health/logs; the UI hard-depends on the backend. |
| **`cache_cli` prints `Error in sys.excepthook`** | Harmless Dask/atexit noise at shutdown | Ignore if exit code is 0 and the report printed. |
| **Disk filling up** | In-DB rasters + S3 growth | Lower `INDB_RETENTION_MONTHS` (more data out-DB) and ensure daily rollover runs; monitor bucket size. |

### Quick triage commands
```bash
# is each service healthy?
docker ps --format '{{.Names}}\t{{.Status}}' | grep weather
# recent API errors
docker logs --tail 200 weather_api_interface 2>&1 | grep -iE 'error|traceback|exception'
# DB reachable?
docker exec weather_api_postgis_db pg_isready -U "$PGUSER" -d "$PGDB"
# what's cached?
docker exec weather_api_postgis_db psql -U "$PGUSER" -d "$PGDB" -c \
 "SELECT COUNT(*), COUNT(DISTINCT timepoint), COUNT(DISTINCT data_var) FROM conus_raster_catalog;"
```

## Health checklist (post-deploy or post-incident)

- [ ] `GET /health` → 200; `GET /docs` loads.
- [ ] A known-cached request returns `200`; an uncached one returns `202` and the
      job reaches `complete`.
- [ ] Catalog query shows expected variables/timepoints.
- [ ] States table: 56 rows @ SRID 990099.
- [ ] Admin UI loads and login works.
- [ ] Hourly refresh appears in logs near `HRRR_FETCH_DELAY_MINUTES` past the hour.
- [ ] Auth DB backed up recently.

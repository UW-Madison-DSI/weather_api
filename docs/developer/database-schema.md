# Database schema

The single PostGIS container hosts **two logical databases**. Know which is
which — they hold completely different things and are accessed by different code.

| Database | Env var (default) | Holds | Accessed by |
|---|---|---|---|
| Raster catalog | `POSTGRES_DB` (`postgres`) | weather rasters + US-state geometries | `postgis/interface.py` (`psycopg`), and the admin catalog endpoints |
| Auth | `AUTHDB_NAME` (`auth_db`) | users, keys, sessions, tokens, usage, jobs | `auth/` (SQLAlchemy) |

Both live in the container `weather_api_postgis_db` on port 5432. The auth DB is
created at app startup by `init_auth_db`; the raster DB and its state table are
provisioned on first container boot by
`postgis_db/docker-entrypoint-initdb.d/`.

---

## Raster catalog database (`POSTGRES_DB`)

### Custom projection: SRID 990099

HRRR's native grid is a Lambert Conformal Conic projection on a **sphere**
(radius 6,371,229 m; standard parallels & origin 38.5°; central meridian 262.5°)
that has no standard EPSG code. It is registered by hand into `spatial_ref_sys`:

```sql
INSERT INTO spatial_ref_sys (srid, auth_name, auth_srid, proj4text, srtext)
VALUES (990099, 'NOAA', 990099,
        '+proj=lcc +lat_1=38.5 +lat_2=38.5 +lat_0=38.5 +lon_0=262.5 +x_0=0 +y_0=0 +a=6371229.0 +b=6371229.0 +units=m +no_defs',
        'PROJCS[...Lambert_Conformal_Conic_2SP...]');
```

All rasters are stored in SRID 990099 and reprojected to the caller's `epsg` at
query time (`ST_Transform`).

### Table: `conus_raster_catalog`

The heart of the system — one logical entry per (variable, hour), physically
stored as multiple 128×128 raster tiles.

| Column | Type | Notes |
|---|---|---|
| `id` | `SERIAL` PK | |
| `rast` | `raster` | The tile. **In-DB** = pixels here; **out-DB** = a pointer to the S3 GeoTIFF (via GDAL `/vsis3/`). `CHECK (ST_SRID(rast)=990099)`. |
| `timepoint` | `timestamptz` | The data hour (UTC). |
| `data_var` | `text` | e.g. `TMP`, `WDIR`. |
| `source_file` | `text` | GeoTIFF filename (basename of the S3 key). |
| `storage_type` | `text` | `'in_db'` or `'out_db'` (default `'out_db'`). |
| `created_at` | `timestamptz` | Insert time (default `now()`); used to pick the newest tile per timepoint. |

Indexes created at provisioning:
`GIST(ST_ConvexHull(rast))`, and B-trees on `timepoint`, `data_var`,
`(data_var, timepoint)`, and `(storage_type, timepoint)`.

**Registration behavior** (`register_raster`): before inserting, existing rows
for the same `(data_var, timepoint)` are `DELETE`d, then `raster2pgsql` appends
the new tiles, then a follow-up `UPDATE` stamps `timepoint`/`data_var`/
`storage_type`. One GeoTIFF for the full CONUS grid registers as ~135 tiles
(verified: a `COPY 50 / COPY 50 / COPY 35` pattern).

> `raster2pgsql` is run with `-Y 50 -b 1 -a -t 128x128 -F -n source_file` and,
> for out-DB, `-R`. Spatial-index (`-I`) and constraint (`-C`) creation are
> **deliberately omitted per-registration** (to avoid deadlocks); the index is
> ensured once in `run_maintenance` instead.

### Table: `cb_2018_us_state_500k`

US-state polygons from the Census `cb_2018_us_state_500k` shapefile, loaded via
`shp2pgsql` (originally SRID 4269) and then reprojected to SRID 990099. Verified:
**56 features** (50 states + DC + 5 territories), all at SRID 990099. The state
endpoint joins rasters against this table on `stusps = <state>`. (The API only
exposes the 48 CONUS states via the `CONUSState` enum.)

### The three query patterns (`postgis/queries.py`)

- **Point** — `ST_Value` at a transformed point; `DISTINCT ON (timepoint)`
  ordered by `created_at DESC` (newest tile wins). Returns one float per hour.
- **Bounding box** — `ST_Clip` to a transformed envelope, `ST_Union`,
  `ST_Transform` to `export_epsg`, `ST_AsGDALRaster('GTiff')`. Returns GeoTIFF
  bytes per hour.
- **State** — like bbox but clips against the joined state geometry.

---

## Auth database (`AUTHDB_NAME`, default `auth_db`)

SQLAlchemy models in `auth/models.py`. Created/seeded by `init_auth_db` on
startup (which also seeds the admin user + admin API key from env).

```mermaid
erDiagram
    users ||--o{ api_keys : owns
    users ||--o{ user_sessions : has
    api_keys ||--o{ api_key_usage_records : logs
    api_keys ||--o{ batch_jobs : creates

    users {
      int id PK
      string email UK
      string hashed_password "bcrypt"
      bool is_admin
      int key_count_limit "default 2"
      datetime created
      datetime updated
    }
    api_keys {
      int id PK
      int user_id FK
      string key_hash UK "sha256"
      string prefix "default sk_ (keys start wx_)"
      bool is_active
      datetime expiry "nullable; NOT enforced at auth"
      datetime last_used
      string tier
      string key_type
    }
    user_sessions {
      int id PK
      int user_id FK
      string token UK
      datetime expires
    }
    api_key_usage_records {
      bigint id PK
      int api_key_id FK "ON DELETE CASCADE"
      datetime timestamp
      string endpoint_type
      string output_format
      bigint bytes_returned
    }
    batch_jobs {
      string id PK "uuid"
      int api_key_id FK "ON DELETE CASCADE"
      string status "pending|processing|complete|error|cancelled"
      string endpoint_type
      string output_format
      text request_params "pydantic json"
      int n_missing "parallelism-adjusted"
      bool is_all_vars
      datetime created_at
      datetime started_at
      datetime completed_at
      int estimated_seconds
      string result_s3_key
      text error_message
    }
```

Plus two token tables (not shown): `registration_tokens` and
`password_reset_tokens` (`email`, `token`, `expires`, `used`) backing the email
confirmation and reset flows.

Notable facts (also flagged in [`../HANDOFF.md`](../HANDOFF.md)):
- Passwords are **bcrypt**; API keys are **SHA-256** (fast, fine for
  high-entropy random tokens).
- `api_keys.prefix` defaults to `"sk_"` in the schema, but generated keys start
  with `"wx_"` — the stored prefix doesn't match the real key prefix.
- `api_keys.expiry` exists but `verify_api_key` only checks `is_active`, so
  expiry is **not enforced** — `[UNVERIFIED whether intended]`.
- `batch_jobs` and `api_key_usage_records` cascade-delete with their API key.

---

## Inspecting the databases

```bash
# raster catalog: what's cached?
docker exec weather_api_postgis_db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c \
 "SELECT data_var, storage_type, COUNT(*), MIN(timepoint), MAX(timepoint)
  FROM conus_raster_catalog GROUP BY 1,2 ORDER BY 1,2;"

# auth DB: list tables
docker exec weather_api_postgis_db psql -U "$POSTGRES_USER" -d "$AUTHDB_NAME" -c "\dt"
```

Or use the admin UI's **Raster Catalog** page for the same information with
charts. See [`caching-subsystem.md`](caching-subsystem.md) and
[`../operations/runbook.md`](../operations/runbook.md).

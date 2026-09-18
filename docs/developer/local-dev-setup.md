# Local development setup

Two ways to work on this project: **all-in-Docker** (simplest, matches
production) or **Pixi-on-host** (for fast iteration, linting, and tests without
rebuilding containers). Most contributors use both.

---

## The three compose files (and when to use each)

All three define the **same three-service stack** but differ in networking. Pick
by what you're doing:

| File | Use it when… | Networking | Services |
|---|---|---|---|
| `docker-compose-local.yml` | **developing locally** | Publishes `80:80` (API) and `8080:8080` (UI); private `backend` bridge network; **no Traefik** | postgis, weatherapi, key-manager-ui |
| `docker-compose.yml` | **deploying to the DSI server** | Behind **Traefik** (TLS, host-routing on `*.services.dsi.wisc.edu`); joins the `external` `traefik_network`; no published ports | postgis, weatherapi, key-manager |
| `docker-compose-db-only.yml` | running the API/CLI **on the host** against a containerized DB | Publishes only `5432:5432` | postgis only |

What actually differs between them (diffed line-by-line):

- **Ports vs Traefik.** `local` publishes 80/8080 for direct browser access.
  Production publishes nothing and instead carries Traefik labels (TLS cert
  resolver, host rules, service ports). `db-only` publishes just 5432.
- **Service/container names.** The UI service is `key-manager-ui`
  (container `weather_api_key_manager_ui`) locally but `key-manager`
  (container `weather_api_manager`) in production — mind this when scripting
  `docker exec`.
- **Live-reload mounts.** Both `local` and prod bind-mount `./weather_api/src`
  into the container and run uvicorn with `--reload`. That means **editing
  source on the host hot-reloads the running container** — very handy locally,
  but note production also runs with `--reload` (a quirk worth revisiting; the
  image's own `CMD` is `fastapi run … --port 80` without reload, but the compose
  `command:` overrides it).
- **DB volume.** `local`/prod bind-mount `${LOCAL_DATABASE_FOLDER}` (default
  `./pgdata/db`) for the Postgres data dir; `db-only` also declares an unused
  named `pgdata` volume (harmless leftover).
- **S3 env remap.** In all files the postgis service gets `AWS_*` env vars
  remapped from your `MYS3_*` values (GDAL/`raster2pgsql` read `AWS_*`).

> **First run provisions the DB.** The provisioning scripts in
> `postgis_db/docker-entrypoint-initdb.d/` run **only when `pgdata` is empty**. If
> you change them, you must delete the data dir (see the runbook) to re-run them.

### Typical local workflow

```bash
cp example.env .env          # fill in credentials (see deployment-guide.md)
docker compose -f docker-compose-local.yml up          # add -d to detach
# ... edit files under weather_api/src — uvicorn --reload picks them up ...
docker compose -f docker-compose-local.yml down        # stop (keeps pgdata)
```

Handy:
```bash
docker logs -f weather_api_interface          # API logs
docker exec -it weather_api_interface bash    # shell in the API container
docker exec weather_api_interface pixi run python -m weather_api.cache_cli --help
```

---

## Pixi (host-side dev)

The API uses [Pixi](https://pixi.sh) (conda-forge) for its environment. Install
it once:

```bash
curl -fsSL https://pixi.sh/install.sh | bash
```

Then, **from `weather_api/`** (the manifest lives there, not the repo root):

```bash
pixi install                 # create the default environment from pixi.lock
pixi run pre-commit-install  # install the ruff pre-commit git hook
```

Defined tasks (`pyproject.toml` → `[tool.pixi.tasks]`):

| Command | Does |
|---|---|
| `pixi run lint` | `ruff check src/` |
| `pixi run format` | `ruff format src/` (auto-fix) |
| `pixi run format-check` | `ruff format --check src/` (CI-style, no changes) |
| `pixi run lint-fix` | `ruff check --fix src/` |
| `pixi run -e test pytest` | run the offline test suite (uses the `test` environment) |
| `pixi run -e test test-integration` | run the Docker integration suite (real PostGIS + MinIO) |
| `pixi run ok-to-push` | **format + lint + test** — run this before every PR |
| `pixi run cache -- --start … --end …` | run `cache_cli` on the host |
| `pixi run restore [--dry-run]` | run `restore_cli` on the host |
| `pixi run pyclean` | delete `__pycache__`/`.pyc` |

There are **two Pixi environments**: `default` and `test` (adds `pytest`,
`pytest-mock`, `tenacity`, `moto`, `testcontainers`, `minio`). Both share one solve
group.

### Running the app on the host (against a containerized DB)

If you want to run/debug the API process directly (not in Docker):

```bash
docker compose -f docker-compose-db-only.yml up -d        # just PostGIS on :5432
cd weather_api
# point the app at localhost DB and the local EPSG CSV, then:
pixi run uvicorn src.weather_api.main:app --reload --port 8000
```

Caveats when running on the host:
- Set env vars yourself (the container gets them from `.env`; on the host, export
  them or use a dotenv). In particular `EPSG_DEFINITIONS_CSV_PATH` in
  `example.env` is a **container** path (`/app/data/...`); on the host point it at
  `weather_api/data/conus_epsg_bounds_list.csv`.
- The CLIs accept `--postgres-host localhost` for exactly this (host → the
  db-only container on `localhost:5432`).
- Importing the app starts a local Dask cluster.

---

## Linting & formatting

- **Tool:** [ruff](https://docs.astral.sh/ruff/) (line length 100, target
  py313; rule sets `E,W,F,I,UP,B`; ignores `E501`, `B008`).
- **Pre-commit:** `.pre-commit-config.yaml` runs `ruff --fix` and `ruff-format`,
  scoped to `^weather_api/src/`. Install with `pixi run pre-commit-install`.
- **CI:** the Lint workflow runs `pixi run lint` + `pixi run format-check` on
  every push/PR to `main`.

> ⚠️ Pre-commit only covers `weather_api/src/`. CI lints **both** `weather_api/src/`
> and `key_manager_ui/src/` (a matrix in `lint.yml`); `postgis_db/` is SQL/shell
> (no Python to lint). If you edit `key_manager_ui`, run `pixi run lint` /
> `pixi run format-check` from that directory.

See [`contributing.md`](contributing.md) for the PR flow and CI details, and
[`testing.md`](testing.md) for the test suite.

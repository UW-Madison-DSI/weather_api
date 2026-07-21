# Documentation Plan — `weather_api`

**Status:** active · **Author:** documentation handoff audit · **Date:** 2026-07-21

This file is the plan and gap analysis that drives the rest of `docs/`. It is
written for the same audience as the rest of the handoff: a data scientist with
solid Python/API experience but **no prior context** on this codebase and **no
assumed HRRR/meteorology background**.

---

## 1. How this documentation was produced (evidence base)

Everything in `docs/` is grounded in one of:

- **Source read directly** — all ~5,500 lines of `weather_api/src`, the
  `key_manager_ui` Streamlit pages, `postgis_db` provisioning SQL, all three
  compose files, Dockerfiles, `pyproject.toml`, CI workflows, `example.env`, and
  the test suite.
- **Live behavior verified** against a running local stack
  (`docker compose -f docker-compose-local.yml up`) on 2026-07-21: auth,
  validation errors, the 202→complete→download job lifecycle, a 200 cache-hit,
  the raster catalog contents, and the NetCDF failure documented below.
- **Git history** mined for design rationale (single author, ~103 commits,
  2025-06-11 → 2026-04-03).

Where a claim could not be verified against running code or history, it is
tagged inline `[UNVERIFIED — ...]`. All such tags are consolidated in
`HANDOFF.md` and the final summary.

---

## 2. Proposed documentation architecture

The structure below matches the brief's suggested layout, which fits the
codebase well. Deviations are justified inline.

```
docs/
  DOCUMENTATION_PLAN.md        # this file
  HANDOFF.md                   # ⭐ read first if you are inheriting this project
  getting-started/
    quickstart.md              # zero → running local stack → first API call
    obtaining-api-keys.md      # how end users get/use X-API-Key credentials
  end-user/
    api-reference.md           # narrative reference; supplements /openapi.json
    capabilities-and-limits.md # verified coverage, limits, failure modes
    web-ui-guide.md            # key_manager_ui admin walkthrough
    glossary.md                # HRRR, Zarr, CRS/EPSG, PostGIS, WSPD/WDIR, ...
  developer/
    architecture-overview.md   # system + request-lifecycle Mermaid diagrams
    codebase-map.md            # module-by-module tour of all three services
    local-dev-setup.md         # pixi, pre-commit, the 3 compose files
    database-schema.md         # both PostGIS databases, tables, the custom SRID
    caching-subsystem.md       # cache_cli, in-DB vs out-DB, rollover, refresh
    deployment-guide.md        # full env-var reference, Traefik, secrets
    testing.md                 # what is/isn't tested (honest coverage map)
    contributing.md            # expanded from README's contribute section
  operations/
    runbook.md                 # monitoring, re-caching, backup/restore, failures
  reference/
    code-api/
      index.md                 # mkdocstrings landing page
      *.md                     # one page per package (api, hrrr, postgis, ...)
  mkdocs.yml                   # (repo root) MkDocs + mkdocstrings site config
README.md                      # rewritten: short, points into docs/
```

**Justified deviations / judgment calls (logged per the brief):**

1. **`mkdocs.yml` lives at the repo root, not under `docs/`.** MkDocs
   conventionally reads `docs_dir` relative to the config file; keeping it at the
   root lets `mkdocs serve` find `docs/` with zero extra config. (Judgment call —
   no existing convention to follow.)
2. **No dedicated notebooks doc.** Per the brief, the notebooks are
   demo/illustrative. I confirmed this (9 notebooks, none imported by `src`;
   `wind.ipynb` is the original WSPD/WDIR derivation prototype). They are
   mentioned only in `codebase-map.md` and `HANDOFF.md` as reading material, with
   no dedicated section.
3. **`HANDOFF.md` sits at the top of `docs/`, not buried.** It is the single most
   important artifact for the incoming maintainer, so it is one level up from the
   themed subfolders.
4. **The code-API reference is generated, not hand-written** (see §4), so
   `reference/code-api/` contains thin mkdocstrings stub pages rather than prose.

---

## 3. Gap analysis of the existing `README.md`

### 3a. What the current README does well
- Correct high-level pitch (point/bbox/state/time-range interface to HRRRZarr).
- Correct three headline features (single-call time series, CRS reprojection,
  derived WSPD/WDIR).
- The **Python request example is accurate** — I ran an equivalent request and it
  behaves as shown (200 with inline JSON when cached; header is `X-API-Key`).
- Contribute section (pixi install, pre-commit, ruff, CI) is accurate.
- Correctly notes production `docker compose up` assumes a Traefik server and
  points local users to `docker-compose-local.yml`.

### 3b. What is missing from the README
- **No architecture explanation** — nothing on the 202 async job flow, PostGIS+S3
  caching, in-DB vs out-DB storage, or the separate auth database.
- **No capabilities/limits** — coverage area (CONUS only), variables, temporal
  range (2016-08-23 → ~now-1h), the 7-day per-request limit, cache-miss behavior.
- **Env-var table is drastically incomplete** — it lists ~12 variables; the app
  actually reads ~33 (see §3c).
- **No operations content** — caching, restore-from-S3, backups, key rotation,
  monitoring, failure diagnosis.
- **No developer onboarding** beyond lint/format — no codebase map, DB schema, or
  test guidance.
- **No admin-UI documentation** for `key_manager_ui`.

### 3c. What is wrong or stale in the README / `CLAUDE.md` (verified)

| # | Doc claim | Reality (verified) |
|---|-----------|---------------------|
| D1 | Env table lists `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_S3_ENDPOINT`, `S3_BUCKET_NAME`, … | Code reads **`MYS3_`-prefixed** vars (`MYS3_ACCESS_KEY_ID`, `MYS3_SECRET_ACCESS_KEY`, `MYS3_S3_ENDPOINT`, `MYS3_BUCKET_NAME`, `MYS3_VIRTUAL_HOSTING`, `MYS3_DEFAULT_REGION`). The `AWS_*` names exist only *inside* the postgis container, remapped from `MYS3_*` in compose for GDAL/`raster2pgsql`. |
| D2 | `cache_cli` takes an `--in-db` flag (README step 4.3) | **No such flag.** Verified: `--in-db` → `error: unrecognized arguments`. The real control is `--retention-months N` (or `INDB_RETENTION_MONTHS`). |
| D3 | S3 layout `weatherapi/{var}/{timestamp}.tif` (`CLAUDE.md`) | Actual keys are `{YYYY}/{MM}/{DD}/{HH}/{VAR}_{YYYYMMDDHH}.tif`. Job results at `jobs/{job_id}/{filename}`. |
| D4 | GeoTIFF upload uses **DEFLATE** compression (`CLAUDE.md`) | Uploads use **LZW** + `predictor=3`, tiled 128×128 (`s3.py`). |
| D5 | `MAX_TIME_RANGE_DAYS` default | `main.py` uses **31** in the `/docs` blurb; `api/schema.py` (the enforced validator) defaults to **7**. `example.env` sets 7, so both agree in practice, but the two hard-coded defaults disagree. |
| D6 | Job statuses `pending → processing → complete \| error` | A **`cancelled`** state also exists (admin cancel). |
| D7 | API description calls NetCDF the "recommended" output format | **NetCDF output currently returns HTTP 500** on all three endpoints (see `capabilities-and-limits.md`). JSON (point) and GeoTIFF (bbox/state) work. |

These are corrected in the new docs, and each is flagged for the next maintainer
in `HANDOFF.md` (a stale doc is itself a useful signal).

---

## 4. Tooling decision for the code-level API reference

**Decision: MkDocs + Material theme + `mkdocstrings[python]`.**

Rationale, based on what is actually in the repo:

- **Type hints are pervasive and modern** (PEP 604 unions, `Annotated`,
  `Mapped[...]`). `mkdocstrings` renders signatures directly from them, so the
  generated reference is high quality with little hand-writing.
- **Docstrings already exist** on the load-bearing modules (`jobs.py`,
  `cache.py`, `postgis/interface.py`, `s3.py`, `hrrr/data.py`, `restore.py`),
  many of which encode the *design rationale* (git commit messages do not — see
  `HANDOFF.md`). A generated reference surfaces exactly this tacit knowledge.
- **All narrative docs are already Markdown**, so MkDocs unifies the hand-written
  guides and the generated API reference into one searchable static site with a
  single `mkdocs serve`.
- **Sync, not drift** — `mkdocstrings` reads the code at build time, so the
  reference cannot go stale the way a hand-copied API list would.
- **Low adoption cost** — one `mkdocs.yml`, installable via pip/pixi, publishable
  to GitHub Pages from a CI job. There is faint evidence Sphinx was once
  considered (`.gitignore` still ignores `docs/_build/`) but **nothing is wired
  up today**, so there is no existing tool to stay compatible with.

**Rejected alternative — hand-written Markdown API reference:** guaranteed to
drift from the code, and redundant with the type hints that already exist.

**Pragmatic hedge:** because the environment cannot be assumed to have MkDocs
installed, `developer/codebase-map.md` is written as a complete, always-readable
module tour on its own. If a reader never builds the MkDocs site, they still get
a full narrative map of the code from that file. The generated site is the
richer, browsable option on top.

> `[UNVERIFIED — the MkDocs site build was not executed in this environment;
> mkdocs/mkdocstrings are not installed here. The config and stub pages are
> provided; run "pixi add --pypi mkdocs-material mkdocstrings[python]" (or pip)
> then "mkdocs build" to confirm.]`

---

## 5. Relationship to the FastAPI OpenAPI schema

FastAPI already publishes an **authoritative, always-current** API contract:

- Interactive docs: `GET /docs` (Swagger UI) — verified reachable (200).
- Raw schema: `GET /openapi.json` — verified; title "HRRR Data API", version
  "1.0.0", 5 data/job paths.

**Policy for these docs:** the hand-written `end-user/api-reference.md`
**supplements** the OpenAPI schema; it does **not** duplicate it. The schema is
treated as the source of truth for parameter names, types, and enums. The
narrative reference adds what the schema cannot express:

- worked, verified request/response **examples** (including exact error bodies);
- **behavioral notes** (200 vs 202, cache-miss semantics, the NetCDF failure);
- **units, CRS/EPSG handling**, and cross-endpoint format restrictions;
- guidance on **consuming** each output format.

Readers are pointed to `/docs` and `/openapi.json` as the definitive parameter
list, so the narrative never has to be kept byte-for-byte in sync with the code.

> Note: the admin sub-app mounted at `/admin` is created with `docs_url=None`, so
> its routes do **not** appear in `/openapi.json`. They are documented by hand in
> `web-ui-guide.md` and `deployment-guide.md`.

---

## 6. Docstring/type-hint changes (scope guard)

Per the brief, code changes are limited to **docstring/type-hint additions that
support the generated reference** — no behavior changes. Concretely: adding
concise module-level docstrings to the few modules that lack them
(`config.py`, `dependencies.py`, `logging_setup.py`, `dask.py`). Business logic,
signatures, and control flow are left untouched. Discovered bugs are
**documented, not fixed** (that is a decision for the incoming maintainer).

---

## 7. Build order

1. `HANDOFF.md` (highest priority for the audience)
2. Rewrite `README.md`
3. `getting-started/` → `end-user/` → `developer/` → `operations/`
4. `reference/code-api/` + `mkdocs.yml` + docstring additions
5. Final summary + consolidated `[UNVERIFIED]` list

# Code API reference

This section is a **generated** reference for the Python modules under
`weather_api/src/weather_api/`. It is produced from the code's own docstrings and
type hints by [`mkdocstrings`](https://mkdocstrings.github.io/), so it stays in
sync with the code rather than drifting like a hand-maintained list.

> **You need the doc toolchain to render this.** These pages contain
> `mkdocstrings` directives that only resolve when built with MkDocs. If you're
> reading raw Markdown, use [`../../developer/codebase-map.md`](../../developer/codebase-map.md)
> instead — it's a complete, always-readable narrative tour of the same modules.

## Building the site

From the repo root:

```bash
# with pip
pip install mkdocs-material "mkdocstrings[python]"
mkdocs serve            # live preview at http://127.0.0.1:8000
mkdocs build            # static site into ./site

# or add to the pixi env (from weather_api/)
pixi add --pypi mkdocs-material "mkdocstrings[python]"
```

> `[UNVERIFIED — the MkDocs build was not run in this environment (mkdocs/
> mkdocstrings are not installed here). The configuration and stub pages are
> provided and follow the standard mkdocstrings layout; run the commands above to
> confirm the build.]`

## How the reference is organized

| Page | Modules |
|---|---|
| [Application & config](application.md) | `main`, `lifespan`, `config`, `dependencies`, `dask`, `logging_setup` |
| [API layer](api.md) | `api.routes`, `api.engine`, `api.schema` |
| [HRRR data core](hrrr.md) | `hrrr.schema`, `hrrr.data`, `hrrr.calculated` |
| [Storage](storage.md) | `s3`, `postgis.interface`, `postgis.queries` |
| [Jobs & caching](jobs-caching.md) | `jobs`, `cache`, `cache_cli`, `restore`, `restore_cli` |
| [Auth](auth.md) | `auth.security`, `auth.models`, `auth.database`, `auth.password`, `auth.usage`, `auth.email`, `auth.routes_admin` |

The richest tacit knowledge lives in the docstrings of `cache`, `jobs`,
`postgis.interface`, and `hrrr.data` — start there when you need the "why."

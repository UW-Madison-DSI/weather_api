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

**Requires Python 3.12+** (3.13 recommended, to match the project): `mkdocstrings`
parses the source statically with the running interpreter, so an older Python can't handle the codebase's `match`/`case` and `type` syntax. griffe reads the source, it never imports the heavy geo dependencies.

Using [`uv`](https://docs.astral.sh/uv/) (the mkdocs toolchain isn't in the pixi env):

```bash
# from the repo root
uv venv --python 3.13 .venv-docs
uv pip install --python .venv-docs/bin/python mkdocs-material "mkdocstrings[python]" black
.venv-docs/bin/mkdocs serve      # live preview at http://127.0.0.1:8000
.venv-docs/bin/mkdocs build      # static site into ./site
```

Or with any Python 3.12+ and plain `pip`:

```bash
python3.13 -m venv .venv-docs && source .venv-docs/bin/activate
pip install mkdocs-material "mkdocstrings[python]" black
mkdocs serve
```

> Verified 2026-07-21: builds cleanly (25 pages, no errors) with `uv` + CPython
> 3.13. `black` is optional (it pretty-formats generated signatures). Recent
> `mkdocs-material` prints a promotional "MkDocs 2.0" banner during the build —
> it's harmless. `site/` and `.venv-docs/` are build artifacts — add them to
> `.gitignore` if you build in-tree.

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

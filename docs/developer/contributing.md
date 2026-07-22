# Contributing

How to make a safe change and get it merged. Assumes you've read
[`local-dev-setup.md`](local-dev-setup.md).

## One-time setup

Install [Pixi](https://pixi.sh), then from `weather_api/`:

```bash
pixi install
pixi run pre-commit-install    # installs the ruff lint+format git hook
```

## The change → PR loop

1. **Branch** off `main`.
2. Make your change. If you touch `weather_api/src`, the pre-commit hook runs
   `ruff --fix` and `ruff-format` on commit.
3. **Before pushing, run the full gate:**
   ```bash
   pixi run ok-to-push        # = ruff format + ruff check + pytest
   ```
4. Open a PR against `main`. CI runs **Lint** and **Test** (and, on merge to
   `main`, **Build** pushes new images). All must pass.
5. Merge. (History shows the original author self-merged PRs; there is no
   documented reviewer requirement — `[UNVERIFIED whether reviews are expected
   now]`.)

## Code style

- **ruff** is the only linter/formatter. Config in `pyproject.toml`:
  line length **100**, target **py313**, rule sets `E,W,F,I,UP,B`, ignoring
  `E501` (formatter handles length) and `B008` (FastAPI's `Depends()`-in-defaults
  pattern). Double quotes, space indent.
- Match the surrounding style. Type hints are used pervasively (modern
  `X | None`, `Annotated`, SQLAlchemy `Mapped[...]`) — keep adding them; the
  generated API docs depend on them.
- Timestamps are **UTC everywhere**. Be careful with datetime handling (it's been
  a source of bugs historically).

> ⚠️ **Linting scope:** pre-commit checks `weather_api/src/`; CI lints **both**
> `weather_api/src/` and `key_manager_ui/src/`. `postgis_db/` is SQL/shell (no
> Python to lint). If you edit `key_manager_ui`, run `ruff check` / `ruff format`
> from that directory.

## Tests

- Add or update tests for anything you change. See [`testing.md`](testing.md) for
  what exists and the large gaps (jobs, auth, cache, restore, real DB/S3).
- New tests go under `tests/unit/<area>/` (pure logic, mock I/O) or
  `tests/integration/` (endpoint-level with the mocked stack).
- Async code is tested by calling `asyncio.run(...)` directly (there is no
  `pytest-asyncio`).
- If you fix one of the known bugs (e.g. the dead S3 helper, or unenforced key
  `expiry`), **add a regression test** — several current bugs exist precisely
  because those paths are untested.

## Documentation

- User-facing behavior changes → update the relevant page under `docs/`.
- New/changed public functions → keep **docstrings and type hints** current; the
  [code-API reference](../reference/code-api/index.md) is generated from them.
- If you resolve something in [`../HANDOFF.md`](../HANDOFF.md) (a known bug, a
  `[UNVERIFIED]` item, an open question), update or remove that entry so the
  handoff stays trustworthy.

## Commit / PR conventions

Historical commit messages are terse one-liners (imperative mood, e.g. "Fix
cache-cli not working for calculated vars"). There's no enforced convention, but
because commit messages here carry almost none of the "why," **put rationale in
the PR description and in code docstrings**, not just the commit subject — that's
where future maintainers will look.

## Safe-change checklist

- [ ] `pixi run ok-to-push` passes.
- [ ] Ran ruff manually if you touched `key_manager_ui/` or `postgis_db/`.
- [ ] Added/updated tests (especially if you touched an untested area).
- [ ] Updated affected `docs/` pages and any relevant `HANDOFF.md` entries.
- [ ] For behavior you can't unit-test (jobs, DB, S3, caching), **manually
      verified** against a local `docker compose -f docker-compose-local.yml up`
      and said so in the PR.
- [ ] No secrets committed (`.env` stays local).

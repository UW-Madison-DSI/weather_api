# Jobs & caching

The async batch-job system and the pre-population / restore machinery. Concepts:
[caching subsystem](../../developer/caching-subsystem.md).

## `weather_api.jobs`

Batch-job lifecycle, ETA estimation, concurrency semaphore, cancellation.
**Untested** — see [testing](../../developer/testing.md).

::: weather_api.jobs

## `weather_api.cache`

`cache_range` / `_cache_single_var`: retrying, repairing pre-population engine.

::: weather_api.cache

## `weather_api.cache_cli`

CLI entry point for bulk caching (`--start/--end/--retention-months/...`).

::: weather_api.cache_cli

## `weather_api.restore`

Rebuild the PostGIS catalog by scanning the S3 bucket.

::: weather_api.restore

## `weather_api.restore_cli`

CLI entry point for restore.

::: weather_api.restore_cli

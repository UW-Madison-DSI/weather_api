# API layer

The HTTP endpoints, request/response orchestration, and request validation
models. Human-readable endpoint docs:
[API reference](../../end-user/api-reference.md).

## `weather_api.api.routes`

The five data/job endpoints and the sync-vs-async dispatch.

::: weather_api.api.routes

## `weather_api.api.engine`

Fetch orchestration and output formatting (JSON / NetCDF / GeoTIFF).

> The NetCDF serialization bug (`to_netcdf()` with no path → scipy/netCDF3 →
> int64 time-coord failure) lives in `format_result_da`. See
> [capabilities & limits](../../end-user/capabilities-and-limits.md#netcdf-output-is-broken).

::: weather_api.api.engine

## `weather_api.api.schema`

Pydantic request models, validation, and `EPSGBounds`.

::: weather_api.api.schema

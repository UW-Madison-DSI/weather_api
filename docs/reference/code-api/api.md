# API layer

The HTTP endpoints, request/response orchestration, and request validation
models. Human-readable endpoint docs:
[API reference](../../end-user/api-reference.md).

## `weather_api.api.routes`

The five data/job endpoints and the sync-vs-async dispatch.

::: weather_api.api.routes

## `weather_api.api.engine`

Fetch orchestration and output formatting (JSON / NetCDF / GeoTIFF).

> `time` coordinates are normalized to tz-naive UTC (`datetime64[ns]`) in
> `postgis/interface.py` before formatting, so JSON and NetCDF serialize
> consistently. See
> [datetimes & output formats](../../end-user/capabilities-and-limits.md#datetimes-and-output-formats).

::: weather_api.api.engine

## `weather_api.api.schema`

Pydantic request models, validation, and `EPSGBounds`.

::: weather_api.api.schema

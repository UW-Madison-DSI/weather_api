# HRRR data core

Variable definitions, the async fetch pipeline against the public HRRRZarr
archive, and the derived-variable (WSPD/WDIR) math.

## `weather_api.hrrr.schema`

The `HRRRVar` enum + metadata and the `CONUSState` enum.

::: weather_api.hrrr.schema

## `weather_api.hrrr.data`

Async download from HRRRZarr, the calculated-var path, and the
download → S3 → PostGIS pipeline. `fetch_data` is the synchronous entry point.

::: weather_api.hrrr.data

## `weather_api.hrrr.calculated`

Wind speed/direction from U/V components.

::: weather_api.hrrr.calculated

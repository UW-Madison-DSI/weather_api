# Storage (S3 & PostGIS)

The private-bucket S3 client and the PostGIS raster catalog gateway. Schema
details: [database schema](../../developer/database-schema.md).

## `weather_api.s3`

GeoTIFF upload/download and S3 key/URL helpers.

::: weather_api.s3

## `weather_api.postgis.interface`

`PostGISRasterInterface`: register rasters (in-DB/out-DB), query point/bbox/state,
rollover, maintenance, and result→`DataArray` conversion.

::: weather_api.postgis.interface

## `weather_api.postgis.queries`

The three parameterized SQL query templates.

::: weather_api.postgis.queries

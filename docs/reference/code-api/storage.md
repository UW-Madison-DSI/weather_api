# Storage (S3 & PostGIS)

The private-bucket S3 client and the PostGIS raster catalog gateway. Schema
details: [database schema](../../developer/database-schema.md).

## `weather_api.s3`

GeoTIFF upload/download and S3 key/URL helpers.

> Contains dead/latent-bug helpers (`upload_geotiff_path_to_s3`, the
> filename-inference branch of `s3_object_name_from_filename`) — see
> [HANDOFF §4.3](../../HANDOFF.md#43-small-latent-bugs-documented-not-fixed).

::: weather_api.s3

## `weather_api.postgis.interface`

`PostGISRasterInterface`: register rasters (in-DB/out-DB), query point/bbox/state,
rollover, maintenance, and result→`DataArray` conversion.

::: weather_api.postgis.interface

## `weather_api.postgis.queries`

The three parameterized SQL query templates.

::: weather_api.postgis.queries

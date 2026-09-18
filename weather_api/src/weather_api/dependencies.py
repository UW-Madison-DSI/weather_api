"""Shared singletons (Dask client, PostGIS interface, S3 interface) used across the app.

Importing this module creates/attaches a local Dask cluster as a side effect.
"""

from weather_api.dask import get_new_or_existing_dask_client
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface

dask_client = get_new_or_existing_dask_client(threads_per_worker=1, memory_limit="2GB")
postgis = PostGISRasterInterface()
s3 = S3Interface()

"""Out-of-DB (/vsis3) raster path against a real MinIO (marked `integration`).

The GeoTIFF lives only in MinIO; the DB stores an out-DB reference and dereferences
pixels over the network via GDAL /vsis3 at query time.
"""

from datetime import UTC, datetime

import numpy as np
import psycopg
import pytest

from weather_api.api.schema import CONUSPoint
from weather_api.hrrr.schema import HRRRVar
from weather_api.s3 import full_s3_url, s3_object_name

pytestmark = pytest.mark.integration

TS = datetime(2025, 7, 1, 0, tzinfo=UTC)


def _madison():
    return CONUSPoint(lat=43.07, lon=-89.40, crs=4326)


def _upload_tif(minio_s3, make_geotiff) -> str:
    """Put a SRID-990099 GeoTIFF into MinIO at its canonical key; return the key."""
    path = make_geotiff(fill=42.0)
    key = s3_object_name(HRRRVar.TMP, TS)
    with open(path, "rb") as fh:
        minio_s3.s3_client.put_object(Bucket=minio_s3.bucket, Key=key, Body=fh.read())
    return key


def test_register_outdb_and_fetch(postgis, minio_s3, make_geotiff):
    key = _upload_tif(minio_s3, make_geotiff)
    s3_path = full_s3_url(key, for_postgis=True, s3_bucket_name="testbucket")
    postgis.register_raster(geotiff_path=s3_path, data_var=HRRRVar.TMP, timepoint=TS, in_db=False)

    da = postgis.fetch(HRRRVar.TMP, [TS], _madison(), export_epsg=4326)
    assert da is not None
    assert float(np.asarray(da.values).flatten()[0]) == pytest.approx(42.0)


def test_rollover_indb_to_outdb(postgis, minio_s3, make_geotiff, conn_string):
    # Upload so the out-DB reference resolves after rollover.
    _upload_tif(minio_s3, make_geotiff)
    postgis.register_raster(
        geotiff_path=make_geotiff(), data_var=HRRRVar.TMP, timepoint=TS, in_db=True
    )

    assert postgis.rollover_to_outdb(retention_months=1) >= 1

    with psycopg.connect(conn_string.string()) as conn:
        storage_type = conn.execute(
            "SELECT storage_type FROM conus_raster_catalog WHERE data_var='TMP'"
        ).fetchone()[0]
    assert storage_type == "out_db"

    da = postgis.fetch(HRRRVar.TMP, [TS], _madison(), export_epsg=4326)
    assert da is not None

"""Fixtures for the real-PostGIS integration suite (marked `integration`).

Spins an ephemeral PostGIS container via testcontainers, provisions the custom
SRID 990099 + `conus_raster_catalog` + a fake `cb_2018_us_state_500k` state polygon
(the real census shapefile is avoided), and yields a `PostGISRasterInterface`
pointed at it. Requires Docker; `raster2pgsql`/`psql` come from the pixi env.
"""

import os
from pathlib import Path

# EPSG bounds CSV is read at import of weather_api.api.schema (pulled in transitively).
os.environ.setdefault(
    "EPSG_DEFINITIONS_CSV_PATH",
    str(Path(__file__).parent.parent.parent / "data" / "conus_epsg_bounds_list.csv"),
)

import docker
import numpy as np
import psycopg
import pytest
import rioxarray  # noqa: F401  (registers the .rio accessor)
import xarray as xr
from testcontainers.core.network import Network
from testcontainers.minio import MinioContainer
from testcontainers.postgres import PostgresContainer

from weather_api.postgis.interface import ConnectionString, PostGISRasterInterface
from weather_api.s3 import S3Interface

BUCKET = "testbucket"

# postgis/postgis publishes amd64 only. Pre-pull the amd64 variant explicitly so
# testcontainers finds it locally and skips its own (arch-matching) pull — it then
# runs natively on CI (amd64) and under Docker Desktop emulation on Apple Silicon.
POSTGIS_IMAGE = "postgis/postgis:17-3.5"

HRRR_PROJ4 = (
    "+proj=lcc +lat_1=38.5 +lat_2=38.5 +lat_0=38.5 +lon_0=262.5 +x_0=0 +y_0=0 "
    "+a=6371229.0 +b=6371229.0 +units=m +no_defs"
)
_SRTEXT = (
    'PROJCS["unknown",GEOGCS["unknown",DATUM["unknown",SPHEROID["unknown",6371229,0]],'
    'PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],'
    'UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]]],'
    'PROJECTION["Lambert_Conformal_Conic_2SP"],PARAMETER["latitude_of_origin",38.5],'
    'PARAMETER["central_meridian",262.5],PARAMETER["standard_parallel_1",38.5],'
    'PARAMETER["standard_parallel_2",38.5],PARAMETER["false_easting",0],'
    'PARAMETER["false_northing",0],UNIT["metre",1,AUTHORITY["EPSG","9001"]],'
    'AXIS["Easting",EAST],AXIS["Northing",NORTH]]'
)

# CONUS-scale bounding box in SRID 990099 metres, used for both the raster fixture
# extent and the fake state polygon.
_EXTENT = 3_000_000


def _provision(dsn: str, db: str) -> None:
    statements = [
        "CREATE EXTENSION IF NOT EXISTS postgis",
        "CREATE EXTENSION IF NOT EXISTS postgis_raster",
        f"ALTER DATABASE {db} SET postgis.enable_outdb_rasters = true",
        f"ALTER DATABASE {db} SET postgis.gdal_enabled_drivers TO 'ENABLE_ALL'",
        f"""INSERT INTO spatial_ref_sys (srid, auth_name, auth_srid, proj4text, srtext)
            VALUES (990099, 'NOAA', 990099, '{HRRR_PROJ4}', '{_SRTEXT}')
            ON CONFLICT (srid) DO NOTHING""",
        """CREATE TABLE IF NOT EXISTS conus_raster_catalog (
            id SERIAL PRIMARY KEY, rast raster, timepoint timestamptz, data_var TEXT,
            source_file TEXT, storage_type TEXT NOT NULL DEFAULT 'out_db',
            created_at timestamptz DEFAULT now(),
            CONSTRAINT enforce_srid CHECK (ST_SRID(rast) = 990099))""",
        "CREATE INDEX IF NOT EXISTS idx_rast_var_time ON conus_raster_catalog (data_var, timepoint)",
        """CREATE TABLE IF NOT EXISTS cb_2018_us_state_500k (
            gid SERIAL PRIMARY KEY, stusps TEXT, geom geometry(MultiPolygon, 990099))""",
        f"""INSERT INTO cb_2018_us_state_500k (stusps, geom) VALUES ('WI', ST_Multi(ST_GeomFromText(
            'POLYGON(({-_EXTENT} {-_EXTENT}, {_EXTENT} {-_EXTENT}, {_EXTENT} {_EXTENT},
                     {-_EXTENT} {_EXTENT}, {-_EXTENT} {-_EXTENT}))', 990099)))""",
    ]
    with psycopg.connect(dsn, autocommit=True) as conn:
        for stmt in statements:
            conn.execute(stmt)


@pytest.fixture(scope="session")
def _network():
    with Network() as net:
        yield net


@pytest.fixture(scope="session")
def _minio(_network):
    minio = MinioContainer()
    minio.with_network(_network).with_network_aliases("minio")
    minio.start()
    try:
        minio.get_client().make_bucket(BUCKET)
        yield minio
    finally:
        minio.stop()


@pytest.fixture(scope="session")
def _pg(_network, _minio):
    docker.from_env().images.pull(POSTGIS_IMAGE, platform="linux/amd64")
    pg = PostgresContainer(POSTGIS_IMAGE, username="test", password="test", dbname="test")
    pg.with_network(_network).with_network_aliases("postgis")
    # DB-side GDAL /vsis3 config so out-DB rasters resolve against the MinIO container.
    db_env = {
        "AWS_S3_ENDPOINT": "minio:9000",
        "AWS_HTTPS": "NO",
        "AWS_VIRTUAL_HOSTING": "FALSE",
        "AWS_ACCESS_KEY_ID": "minioadmin",
        "AWS_SECRET_ACCESS_KEY": "minioadmin",
        "AWS_DEFAULT_REGION": "us-east-1",
        "GDAL_DISABLE_READDIR_ON_OPEN": "YES",
    }
    for k, v in db_env.items():
        pg.with_env(k, v)
    pg.start()
    try:
        host = pg.get_container_host_ip()
        port = int(pg.get_exposed_port(5432))
        _provision(f"postgresql://test:test@{host}:{port}/test", "test")
        yield pg
    finally:
        pg.stop()


@pytest.fixture
def conn_string(_pg) -> ConnectionString:
    return ConnectionString(
        postgres_host=_pg.get_container_host_ip(),
        postgres_port=int(_pg.get_exposed_port(5432)),
        postgres_user="test",
        postgres_password="test",
        postgres_db="test",
    )


@pytest.fixture
def postgis(conn_string):
    iface = PostGISRasterInterface(connection_string=conn_string)
    yield iface
    with psycopg.connect(conn_string.string(), autocommit=True) as conn:
        conn.execute("TRUNCATE conus_raster_catalog")


@pytest.fixture
def s3_env(_minio, monkeypatch):
    """Point the app-side S3 client and host-side raster2pgsql at MinIO (http)."""
    host = _minio.get_container_host_ip()
    port = _minio.get_exposed_port(9000)
    monkeypatch.setenv("MYS3_S3_ENDPOINT", f"{host}:{port}")  # scheme-less; MYS3_HTTPS picks http
    monkeypatch.setenv("MYS3_HTTPS", "NO")
    monkeypatch.setenv("MYS3_ACCESS_KEY_ID", "minioadmin")
    monkeypatch.setenv("MYS3_SECRET_ACCESS_KEY", "minioadmin")
    monkeypatch.setenv("MYS3_VIRTUAL_HOSTING", "FALSE")
    monkeypatch.setenv("MYS3_BUCKET_NAME", BUCKET)
    monkeypatch.setenv("MYS3_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def minio_s3(s3_env):
    return S3Interface()


@pytest.fixture
def make_geotiff(tmp_path):
    """Write a tiny SRID-990099 GeoTIFF covering CONUS; returns its local path."""

    def _make(fill: float = 42.0, n: int = 60) -> str:
        xs = np.linspace(-_EXTENT, _EXTENT, n)
        ys = np.linspace(_EXTENT, -_EXTENT, n)  # north-up
        da = xr.DataArray(
            np.full((n, n), fill, dtype="float32"),
            coords={"y": ys, "x": xs},
            dims=["y", "x"],
            name="TMP",
        ).rio.write_crs(HRRR_PROJ4)
        path = tmp_path / "TMP_2025070100.tif"
        da.rio.to_raster(path)
        return str(path)

    return _make

"""PostGIS raster-catalog gateway: register (in-DB/out-DB), query (point/bbox/state),
roll over, and maintain the ``conus_raster_catalog`` table.
"""

import logging
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
import psycopg
import rioxarray
import xarray as xr
from psycopg import sql
from rasterio.io import MemoryFile

from weather_api.api.schema import CONUSBoundingBox, CONUSPoint
from weather_api.hrrr.schema import CONUSState, HRRRVar
from weather_api.postgis.queries import bbox_query, point_query, state_query
from weather_api.s3 import full_s3_url, s3_object_name_from_filename

logger = logging.getLogger(__name__)


class ConnectionString:
    def __init__(
        self,
        postgres_host: Literal["postgis", "localhost"] = "postgis",
        postgres_port: str | int = 5432,
        postgres_user: str | None = None,
        postgres_password: str | None = None,
        postgres_db: str | None = None,
    ) -> None:
        if not postgres_user:
            postgres_user = os.environ.get("POSTGRES_USER")
        if not postgres_password:
            postgres_password = os.environ.get("POSTGRES_PASSWORD")
        if not postgres_db:
            postgres_db = os.environ.get("POSTGRES_DB")

        self.postgres_user = postgres_user
        self.postgres_password = postgres_password
        self.postgres_db = postgres_db
        self.postgres_host = postgres_host
        self.postgres_port = postgres_port

    def string(self) -> str:
        return f"postgresql://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"


class PostGISRasterInterface:
    """
    configure a resuable object to upload outdb raster information for (s3) files to the PostGIS DB using raster2pgsql

    methods:
        command:
            parameters:
                raster_path: str of path to raster file (either local file path or http:// s3 url)
            returns the raster2pgsql command for the
    """

    def __init__(
        self,
        connection_string: ConnectionString | None = None,
        tile: int = 128,
        srid: int = 990099,
        schema_name: str = "public",
        table_name: str = "conus_raster_catalog",
        filename_column_name: str = "source_file",
        postgres_host: Literal["postgis", "localhost"] = "postgis",
    ) -> None:
        """
        parameters:
        connection_string: connection string object for DB
        tile: tile size (one side)
        srid: srid of postgis DB raster table defualt is 990099
        schema_name: schema name of table to upload int the postgis DB
        table_name: name of table to upload to in the postgis DB
        """
        if not connection_string:
            connection_string = ConnectionString(postgres_host=postgres_host)

        self.raster2pgsql_path = shutil.which("raster2pgsql")
        self.psql_path = shutil.which("psql")
        self.postgres_connection_string = connection_string.string()
        self.tile = tile
        self.tile_size = f"{self.tile}x{self.tile}"
        self.srid = srid
        self.schema_name = schema_name
        self.table_name = table_name
        self.raster_table = f"{schema_name}.{table_name}"
        self.filename_column_name = filename_column_name

    def _raster2pgsql_command(
        self,
        raster_path: Path | str,
        in_db: bool = False,
        raster2pgql_flags: list[str] | None = None,
    ) -> str:
        """
        raster2pgsql command to create entry in raster table in postGIS pointing to geotif outside DB
        raster_path: url/path to geotiff to register as outdb geotiff. path must be reachable by the DB from the DB container.
        s3 urls should be formatted "/vsis/<s3_storage_url>/<bucket_name>/<key>"
        in_db: if True, raster pixel data is copied into PostGIS (omits -R flag); if False (default), registers as out-DB reference
        """
        if not raster2pgql_flags:
            raster2pgql_flags = [
                "Y 50",  # copy not update
                "b 1",  # extract band 1 of the raster
                "a",  # append to existing table
                # "I", # create spatial index (don't do this per registration - avoid deadlock)
                # "M",  #vacuum analyze after load
                # "C",  #use standard raster constraints
            ]
            if not in_db:
                raster2pgql_flags.append("R")  # register raster as outdb
        flags_str = " -" + " -".join(raster2pgql_flags)
        return f'{self.raster2pgsql_path} -s {self.srid}{flags_str} -t {self.tile_size} -F -n "{self.filename_column_name}" "{raster_path}" {self.raster_table} | {self.psql_path} -d {self.postgres_connection_string}'

    def get_missing_timestamps(self, var: HRRRVar, timestamps: list[datetime]) -> list[datetime]:
        """
        check if rasters exist for every timestamp for specified HRRRvar in postGIS,
        returns timestamps NOT found in postGIS
        """
        existing_timestamps_sql = sql.SQL("""
            SELECT DISTINCT s.tp
            FROM unnest(%s) AS s(tp)
            JOIN {schema}.{table} r ON s.tp = r.timepoint
            WHERE r.data_var = %s
            GROUP BY s.tp
            ORDER BY s.tp;
        """).format(schema=sql.Identifier(self.schema_name), table=sql.Identifier(self.table_name))

        existing_set: set[datetime] = set()
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    existing = cur.execute(
                        existing_timestamps_sql, (timestamps, var.value)
                    ).fetchall()
                    existing_set = {row[0] for row in existing}
                    logger.info(f"check for existing retrieved {existing_set=}")
                except psycopg.Error as e:
                    conn.rollback()
                    logger.error(f"unable to check for existing data with {e}")

        return [ts for ts in timestamps if ts not in existing_set]

    def single_raster_data_exists(self, var: HRRRVar, timestamp: datetime) -> bool:
        """check if a single timestamp exists for a single HRRRVar in postGIS"""
        check_exists_query = sql.SQL("""
            SELECT COUNT(1)
            FROM {schema}.{table}
            WHERE data_var = %s
            AND timepoint = %s;
        """).format(schema=sql.Identifier(self.schema_name), table=sql.Identifier(self.table_name))
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(check_exists_query, (var.value, timestamp))
                    result = cur.fetchone()
                    conn.commit()

                except psycopg.Error as e:
                    conn.rollback()
                    logger.warning(
                        f"single_raster_data_exists db query error, rolled back. Error: {e}"
                    )
                    return False

        logger.info(f"single_raster_data_exists {result=}")
        try:
            data_exists = result[0]
            if data_exists:
                data_exists = True
            if not data_exists:
                data_exists = False

        except IndexError:
            data_exists = False
        logger.info(f"{data_exists=}")
        return data_exists

    def get_registered_pairs(self) -> set[tuple[str, datetime]]:
        """Return set of (data_var, timepoint) tuples currently registered in PostGIS."""
        query = sql.SQL("SELECT DISTINCT data_var, timepoint FROM {schema}.{table}").format(
            schema=sql.Identifier(self.schema_name),
            table=sql.Identifier(self.table_name),
        )
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    rows = cur.execute(query).fetchall()
                    conn.commit()
                except psycopg.Error as e:
                    conn.rollback()
                    logger.error(f"get_registered_pairs failed: {e}")
                    return set()
        return {(row[0], row[1]) for row in rows}

    def register_raster(
        self,
        geotiff_path: Path | str,
        data_var: HRRRVar,
        timepoint: datetime,
        in_db: bool = False,
        raster2pgql_flags: list[str] | None = None,
    ) -> None:
        """
        upload raster to DB and include data var and timing information about the data.
        https://postgis.net/docs/using_raster_dataman.html
        in_db: if True, copies pixel data into PostGIS; if False (default), registers as out-DB reference to S3
        """

        delete_sql = sql.SQL(
            "DELETE FROM {schema}.{table} WHERE data_var = %s AND timepoint = %s"
        ).format(
            schema=sql.Identifier(self.schema_name),
            table=sql.Identifier(self.table_name),
        )
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(delete_sql, (data_var, timepoint))
                    conn.commit()
                    logger.info(f"old data removed for {data_var} at {timepoint}")
                except psycopg.Error as e:
                    conn.rollback()
                    logger.info(
                        f"couldn't remove old data for {data_var} at {timepoint} with error: {e}"
                    )

        cmd = self._raster2pgsql_command(
            raster_path=geotiff_path, in_db=in_db, raster2pgql_flags=raster2pgql_flags
        )
        file_name = Path(geotiff_path).name
        custom_env = os.environ.copy()
        custom_env.update(
            {
                key: value
                for key, value in dict(
                    AWS_ACCESS_KEY_ID=os.environ.get("MYS3_ACCESS_KEY_ID"),
                    AWS_SECRET_ACCESS_KEY=os.environ.get("MYS3_SECRET_ACCESS_KEY"),
                    AWS_S3_ENDPOINT=os.environ.get("MYS3_S3_ENDPOINT"),
                    AWS_DEFAULT_REGION=os.environ.get("MYS3_DEFAULT_REGION"),
                    AWS_VIRTUAL_HOSTING=os.environ.get("MYS3_VIRTUAL_HOSTING"),
                    AWS_BUCKET_NAME=os.environ.get("MYS3_BUCKET_NAME"),
                    AWS_HTTPS=os.environ.get("MYS3_HTTPS", "YES"),
                    GDAL_DISABLE_READDIR_ON_OPEN="YES",
                ).items()
                if value is not None
            }
        )
        logger.info(
            f"running raster2pgsql with command: {cmd.split('postgresql')[0]} <connection_string>"
        )
        completed_process = subprocess.run(
            cmd, env=custom_env, capture_output=True, text=True, shell=True
        )
        logger.info(f"raster2pgsql stdout: {completed_process.stdout.strip()}")
        logger.info(f"raster2pgsql stderr: {completed_process.stderr.strip()}")
        logger.info(f"raster2pgsql returncode: {completed_process.returncode}")
        if completed_process.returncode != 0 or "ERROR" in completed_process.stderr:
            logger.error("S3 raster not registered in PostGIS DB!")
            logger.error(f"raster2pgsql stdout: {completed_process.stdout.strip()}")
            logger.error(f"raster2pgsql stderr: {completed_process.stderr.strip()}")
            logger.error(f"raster2pgsql returncode: {completed_process.returncode}")
            return None

        else:
            logger.info(f"S3 raster successfully registered in postGIS for {geotiff_path}")

        # update raster register table row with timepoint, data_var, and storage_type
        update_raster_table_values_sql = sql.SQL("""
            UPDATE {schema}.{table}
            SET timepoint = %s,
            data_var = %s,
            storage_type = %s
            WHERE source_file = %s
        """).format(schema=sql.Identifier(self.schema_name), table=sql.Identifier(self.table_name))
        storage_type = "in_db" if in_db else "out_db"
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(
                        update_raster_table_values_sql,
                        (timepoint, data_var, storage_type, file_name),
                    )
                    conn.commit()
                    logger.info(f"updated raster register table for: {geotiff_path}")
                except psycopg.Error as e:
                    conn.rollback()
                    logger.error(
                        f"rolling back - raster register table update in postGIS failed: {e}"
                    )

    def rollover_to_outdb(self, retention_months: int) -> int:
        """
        Convert in-DB rasters older than retention_months to out-DB references.
        The GeoTIFF must already exist on S3 (it is always uploaded before registration).
        Returns count of (data_var, timepoint) pairs rolled over.
        """
        if retention_months <= 0:
            return 0

        find_sql = sql.SQL("""
            SELECT DISTINCT data_var, timepoint, source_file
            FROM {schema}.{table}
            WHERE storage_type = 'in_db'
              AND timepoint < NOW() - (%s * INTERVAL '1 month')
            ORDER BY timepoint
        """).format(
            schema=sql.Identifier(self.schema_name),
            table=sql.Identifier(self.table_name),
        )

        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                rows = cur.execute(find_sql, (retention_months,)).fetchall()

        logger.info(f"rollover_to_outdb: found {len(rows)} (var, timepoint) pairs to roll over")

        rolled = 0
        for data_var_str, timepoint, source_file in rows:
            var = HRRRVar(data_var_str)
            object_key = s3_object_name_from_filename(Path(source_file))
            s3_path = full_s3_url(
                object_key,
                for_postgis=True,
                s3_bucket_name=os.environ.get("MYS3_BUCKET_NAME"),
            )
            try:
                self.register_raster(
                    geotiff_path=s3_path,
                    data_var=var,
                    timepoint=timepoint,
                    in_db=False,
                )
                rolled += 1
            except Exception as e:
                logger.error(f"rollover failed for {var} at {timepoint}: {e}")

        logger.info(f"rollover_to_outdb: rolled over {rolled} records")
        return rolled

    def run_maintenance(self, retention_months: int = 0) -> None:
        """
        Finalizes the batch registration of rasters.
        Safe to run even if constraints or indexes already exist.
        retention_months: if > 0, rolls over in-DB rasters older than this many months to out-DB
        """
        logger.info(f"Running PostGIS maintenance on {self.schema_name}.{self.table_name}...")

        try:
            with psycopg.connect(self.postgres_connection_string, autocommit=True) as conn:
                with conn.cursor() as cur:
                    # Apply PostGIS raster constraints, replaces raster2pgsql -C flag
                    # create check constraints for SRID, scale, etc.
                    # logger.error("Applying/refreshing raster constraints...")
                    # cur.execute(
                    #     f"SELECT AddRasterConstraints('{self.table_name}'::name, 'rast'::name);"
                    # )
                    # Ensure spatial index exists, replaces raster2pgsql '-I' flag.
                    # named index so 'IF NOT EXISTS' works
                    index_name = f"{self.table_name}_spatial_idx"
                    logger.info(f"Ensuring GIST index {index_name} exists...")
                    cur.execute(
                        sql.SQL("""
                            CREATE INDEX IF NOT EXISTS {index}
                            ON {schema}.{table}
                            USING gist (st_convexhull(rast));
                        """).format(
                            index=sql.Identifier(index_name),
                            schema=sql.Identifier(self.schema_name),
                            table=sql.Identifier(self.table_name),
                        )
                    )
                    # Analyze for the query planner - maintain perf
                    logger.info("Running ANALYZE...")
                    cur.execute(
                        sql.SQL("ANALYZE {schema}.{table};").format(
                            schema=sql.Identifier(self.schema_name),
                            table=sql.Identifier(self.table_name),
                        )
                    )

            logger.info("POSTGIS raster table maintenance complete.")

        except Exception as e:
            logger.error(f"Maintenance failed: {e}")

        if retention_months > 0:
            self.rollover_to_outdb(retention_months)

    def fetch(
        self,
        var: HRRRVar,
        timestamps: list[datetime],
        shape: CONUSState | CONUSBoundingBox | CONUSPoint,
        export_epsg: int,
    ) -> xr.DataArray | None:
        """query DB and return data array for given params"""
        common_params = dict(
            hrrr_var=var.value,
            start_timestamp=timestamps[0],
            end_timestamp=timestamps[-1],
        )
        match shape:
            case CONUSBoundingBox():
                logger.info("BBox query selected")
                query_params = (
                    dict(
                        bbox_ll_x=shape.ll_lon,
                        bbox_ll_y=shape.ll_lat,
                        bbox_ur_x=shape.ur_lon,
                        bbox_ur_y=shape.ur_lat,
                        bbox_coords_epsg=shape.crs,
                        export_epsg=export_epsg,
                        hrrr_srid=990099,
                    )
                    | common_params
                )
                query = bbox_query

            case CONUSPoint():
                logger.info("Point query selected")
                query_params = (
                    dict(
                        point_x=shape.lon,
                        point_y=shape.lat,
                        input_projection_epsg=shape.crs,
                        hrrr_srid=990099,
                    )
                    | common_params
                )
                query = point_query

            case CONUSState():
                logger.info("State query selected")
                query_params = (
                    dict(
                        export_epsg=export_epsg,
                        state=shape.value,
                    )
                    | common_params
                )
                query = state_query

        logging.info(f"{query_params=}")
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(query=query, params=query_params)
                    results: list[tuple[float]] | list[tuple[bytes]] = cur.fetchall()
                    logger.info(f"pulled {len(results)} postgis query results")
                    conn.commit()

                except psycopg.Error as e:
                    conn.rollback()
                    logger.error(f"SQL errror, transaction rolled back: {e}")
                    return None

        if len(results) == 0:
            raise ValueError("No data retrieved from database.")

        logger.info(f"got {len(timestamps)} timestamps")
        match shape:
            case CONUSPoint():
                da = floats_to_da(
                    results=results,
                    var=var,
                    point=shape,
                    timestamps=timestamps,
                    export_epsg=export_epsg,
                )
            case _:
                da = bytes_to_da(
                    results=results,
                    var=var,
                    timestamps=timestamps,
                    export_epsg=export_epsg,
                )
        return da


def postgis_output_data_filter(da: xr.DataArray) -> xr.DataArray:
    """
    remove almost zero values, and invalid fill values from postGIS data returns, per hrrr_var
    """
    result_da = da.copy()
    if result_da.name in ["TMP", "PRES", "DPT", "TSOIL", "SOILW"]:
        result_da = xr.where(result_da >= 0, result_da, np.nan)

    if result_da.name == "RH":
        result_da = xr.where((result_da >= 0) & (result_da <= 100), result_da, np.nan)

    if result_da.name == "WDIR":
        result_da = xr.where((result_da >= 0) & (result_da <= 360), result_da, np.nan)

    if result_da.name in ["UGRD", "VGRD", "WSPD"]:
        result_da = xr.where(
            (result_da >= -300) & (result_da <= 300) & (result_da != 0), result_da, np.nan
        )  # filter above 2x highest ever recorded windspeed: 150 m/s, windspeed can't be zero.

    return result_da.assign_attrs(da.attrs)


def _utc_time_coord(timestamps: list[datetime]) -> list[np.datetime64]:
    """tz-naive datetime64[ns] time coordinate for xarray.

    xarray/netCDF cannot serialize tz-aware (object-dtype) datetimes. Request
    timestamps are always UTC (api/schema.py), so drop the tz after normalizing.
    """
    return [np.datetime64(ts.astimezone(UTC).replace(tzinfo=None), "ns") for ts in timestamps]


def floats_to_da(
    results: list[tuple[float]],
    var: HRRRVar,
    point: CONUSPoint,
    timestamps: list[datetime],
    export_epsg: int | str = "",
) -> xr.DataArray:
    """Convert DB point query results to DataArray"""
    logger.info(f"processing {len(results)} {var.value} floats to da")
    attrs = dict(
        hrrr_var=var.value,
        hrrr_level=var.level,
        long_name=var.long_name,
        units=var.units,
        crs=f"epsg:{export_epsg}",
        download_timestamp_utc=datetime.now(UTC).isoformat(),
    )
    return xr.DataArray(
        data=[x[0] for x in results],
        coords=dict(
            lat=point.lat,
            lon=point.lon,
            time=_utc_time_coord(timestamps),
        ),
        dims=["time"],
        attrs=attrs,
    ).rename(var.value)


def binary_stream_to_da(binary_stream: bytes, da_name: str) -> xr.DataArray:
    """Create DataArray object from DB-extracted geotiff binary stream"""
    with MemoryFile(binary_stream) as memfile:
        with memfile.open() as dataset:
            da = rioxarray.open_rasterio(dataset).rename(da_name)

    return da


def bytes_to_da(
    results: list[tuple[bytes]],
    var: HRRRVar,
    timestamps: list[datetime],
    export_epsg: int | str = "",
) -> xr.DataArray:
    """
    Turn set of database results into a data array object
    """
    attrs = dict(
        hrrr_var=var.value,
        hrrr_level=var.level,
        long_name=var.long_name,
        units=var.units,
        crs=f"epsg:{export_epsg}",
        download_timestamp_utc=datetime.now(UTC).isoformat(),
    )
    return postgis_output_data_filter(
        xr.concat(
            [binary_stream_to_da(x[0], da_name=var.value) for x in results],
            dim=_utc_time_coord(timestamps),
        )
        .rename({"concat_dim": "time"})
        .sel(band=1)
        .assign_attrs(attrs)
    )

import os
import shutil
import psycopg
import logging
import rioxarray
import subprocess
import numpy as np
import xarray as xr
from psycopg import sql
from pathlib import Path
from typing import Literal
from rasterio.io import MemoryFile
from datetime import datetime, timezone

from weather_api.hrrr.schema import HRRRVar, CONUSState
from weather_api.api.schema import CONUSBoundingBox, CONUSPoint


logger = logging.getLogger(__name__)


class ConnectionString:
    def __init__(self, 
        postgres_host: Literal['postgis', 'localhost'] = "postgis",
        postgres_port: str | int = 5432, 
        postgres_user: str | None = None, 
        postgres_password:str | None = None, 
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
        postgres_host: Literal['postgis', 'localhost'] = 'postgis',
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
    
    def _raster2pgsql_command(self, raster_path: Path | str, raster2pgql_flags: list[str] | None = None) -> str:
        """
        raster2pgsql command to create entry in raster table in postGIS pointing to geotif outside DB
        raster_path: url/path to geotiff to register as outdb geotiff. path must be reachable by the DB from the DB container.
        s3 urls should be formatted "/vsis/<s3_storage_url>/<bucket_name>/<key>"
        """
        if not raster2pgql_flags:
            raster2pgql_flags=[
                "Y 50", # copy not update
                "b 1", # extract band 1 of the raster
                "a", # append to existing table
                "R", # register raster as outdb
                # "I", # create spatial index (don't do this per registration - avoid deadlock)
                # "M",  #vacuum analyze after load
                # "C",  #use standard raster constraints
            ]
        flags_str = " -" +" -".join(raster2pgql_flags)
        return f'{self.raster2pgsql_path} -s {self.srid}{flags_str} -t {self.tile_size} -F -n "{self.filename_column_name}" "{raster_path}" {self.raster_table} | {self.psql_path} -d {self.postgres_connection_string}'
    
    def raster_data_exists(self, var: HRRRVar, timestamp: datetime) -> bool:
        check_exists_query = f"""
            SELECT COUNT(1)
            FROM public.conus_raster_catalog
            WHERE 
            data_var = '{var.value}'
            AND timepoint = '{timestamp.isoformat()}';
        """
        logger.info(f'{check_exists_query=}')
        
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(check_exists_query)
                    result = cur.fetchone()
                    conn.commit()

                except psycopg.Error as e:
                    conn.rollback()
                    logger.warning(f"db query error, rolled back. Error: {e}")
                    return False

        logger.info(f'check_exists_query {result=}')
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
        
    def register_raster(
        self, 
        geotiff_path: Path | str, 
        data_var: HRRRVar, 
        timepoint: datetime, 
        raster2pgql_flags: list[str] | None = None
    ) -> None:
        """
        upload outDB raster path to DB (i.e. from S3) and include data var and timing information about the data
        https://postgis.net/docs/using_raster_dataman.html
        """
        cmd = self._raster2pgsql_command(raster_path=geotiff_path, raster2pgql_flags=raster2pgql_flags)
        file_name = Path(geotiff_path).name
        custom_env = os.environ.copy()
        custom_env = dict(
            AWS_ACCESS_KEY_ID=os.environ.get("MYS3_ACCESS_KEY_ID"),
            AWS_SECRET_ACCESS_KEY=os.environ.get("MYS3_SECRET_ACCESS_KEY"),
            AWS_S3_ENDPOINT=os.environ.get("MYS3_S3_ENDPOINT"),
            AWS_DEFAULT_REGION=os.environ.get("MYS3_DEFAULT_REGION"),
            AWS_VIRTUAL_HOSTING=os.environ.get("MYS3_VIRTUAL_HOSTING"),
            AWS_BUCKET_NAME=os.environ.get("MYS3_BUCKET_NAME"),
            #GDAL_DISABLE_READDIR_ON_OPEN="YES"
        )
        logger.info(f"running raster2pgsql with command: {cmd.split('postgresql')[0]} <connection_string>")
        completed_process = subprocess.run(
            cmd, 
            env=custom_env,
            capture_output=True, 
            text=True, 
            shell=True
        )
        logger.info(f"raster2pgsql stdout: {completed_process.stdout.strip()}")
        logger.info(f"raster2pgsql stderr: {completed_process.stderr.strip()}")
        logger.info(f"raster2pgsql returncode: {completed_process.returncode}")
        if completed_process.returncode != 0 or 'ERROR' in completed_process.stderr:
            logger.error(f"S3 raster not registered in PostGIS DB!") 
            logger.error(f"raster2pgsql stdout: {completed_process.stdout.strip()}")
            logger.error(f"raster2pgsql stderr: {completed_process.stderr.strip()}")
            logger.error(f"raster2pgsql returncode: {completed_process.returncode}")
            return None
        
        else:
            logger.info(f"S3 raster successfully registered in postGIS for {geotiff_path}")

        # update raster register table row with timepoint and data_var
        update_raster_table_values_sql = f"""
        UPDATE {self.schema_name}.{self.table_name} 
        SET timepoint = '{timepoint.isoformat()}', 
            data_var = '{data_var.value}' 
        WHERE source_file = '{file_name}';"""
        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(update_raster_table_values_sql)
                    conn.commit()
                    logger.info(f"updated raster register table for: {geotiff_path}")
                except Exception as e:
                    logger.error("rolling back - raster register table update in postGIS failed: {e}")
                    conn.rollback()
    
    def run_maintenance(self) -> None:
        """
        Finalizes the batch registration of rasters.
        Safe to run even if constraints or indexes already exist.
        """
        logger.error(f"Running PostGIS maintenance on {self.schema_name}.{self.table_name}...")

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
                    logger.error(f"Ensuring GIST index {index_name} exists...")
                    cur.execute(
                        sql.SQL("""
                            CREATE INDEX IF NOT EXISTS {index} 
                            ON {schema}.{table} 
                            USING gist (st_convexhull(rast));
                        """).format(
                            index=sql.Identifier(index_name),
                            schema=sql.Identifier(self.schema_name),
                            table=sql.Identifier(self.table_name)
                        )
                    )
                    # Analyze for the query planner - maintain perf
                    # logger.error("Running ANALYZE...")
                    # cur.execute(
                    #     sql.SQL("ANALYZE {schema}.{table};").format(
                    #         schema=sql.Identifier(self.schema_name),
                    #         table=sql.Identifier(self.table_name)
                    #     )
                    # )

            logger.error("POSTGIS raster table maintenance complete.")

        except Exception as e:
            logger.error(f"Maintenance failed: {e}")
    
    def fetch(
        self,
        var: HRRRVar,
        timestamps: list[datetime], 
        shape: CONUSState | CONUSBoundingBox | CONUSPoint, 
        export_epsg: int,
    ) -> xr.DataArray | None:
        """query DB and return data array for given params"""
        
        query_params = dict(
            var=var,
            start_timestamp=timestamps[0], 
            end_timestamp=timestamps[-1], 
            shape=shape, 
            export_epsg=export_epsg,
        )

        logger.error(f"{query_params=}")
        match shape:
            case CONUSBoundingBox():
                logger.error("BBox query selected")
                sql = bbox_query(**query_params)
                
            case CONUSPoint():
                logger.error("Point query selected")
                sql = point_query(**query_params)
            
            case CONUSState():
                logger.error("State query selected")
                sql = state_query(**query_params)

        with psycopg.connect(self.postgres_connection_string) as conn:
            with conn.cursor() as cur:
                try:
                    cur.execute(sql)
                    results: list[tuple[float]] | list[tuple[bytes]] = cur.fetchall()
                    logger.error(f"pulled {len(results)} postgis query results")
                    conn.commit()
                
                except psycopg.Error as e:
                    conn.rollback()
                    logger.error(f"SQL errror, transaction rolled back: {e}")
                    return None

        if len(results) == 0:
            raise ValueError("No data retrieved from database.")
        
        logger.error(f"got {len(timestamps)} timestamps")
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


def point_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSPoint,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    Build PostGIS SQL query to fetch point data from public.conus_raster_catalog 
    The query will return a series of floats (in tuples)
    i.e. 
        cur.execute(sql)
        results: list[tuple[float]] = cur.fetchall()
    """
    point_x = shape.lon
    point_y = shape.lat
    input_projection_epsg = shape.crs
    sql = f"""    
    WITH transformed_point AS (
        SELECT ST_Transform(
            ST_SetSRID(ST_MakePoint({point_x}, {point_y}), {input_projection_epsg}),
            {hrrr_srid}
        ) AS geom
    )
    SELECT ST_Value(r.rast, tp.geom) AS pixel_value
    FROM public.conus_raster_catalog r
    JOIN transformed_point tp
        ON ST_Intersects(r.rast, tp.geom)
    WHERE r.timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
    AND r.data_var = '{var.value}';
    """
    return sql


def bbox_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSBoundingBox,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    build query to fetch bbox from public.conus_raster_catalog query will return geotiff bytes
    e.g.
        cur.execute(sql)
        geotiff_bytes = cur.fetchone()[0]
    """
    bbox_ll_x: float = shape.ll_lon
    bbox_ll_y: float = shape.ll_lat
    bbox_ur_x: float = shape.ur_lon
    bbox_ur_y: float = shape.ur_lat
    bbox_coords_epsg: int = shape.crs
    sql = f"""SELECT ST_AsGDALRaster(
        ST_Transform(
            ST_Clip(
                rast,
                ST_Transform(
                    ST_MakeEnvelope({bbox_ll_x}, {bbox_ll_y}, {bbox_ur_x}, {bbox_ur_y}, {bbox_coords_epsg}),
                    {hrrr_srid}
                )
            ),
            {export_epsg}
        ),
        'GTiff'
    ) AS loid
    FROM public.conus_raster_catalog
    WHERE 
    data_var = '{var.value}'
    AND timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
    AND ST_Intersects(
        rast,
        ST_Transform(
            ST_MakeEnvelope({bbox_ll_x}, {bbox_ll_y}, {bbox_ur_x}, {bbox_ur_y}, {bbox_coords_epsg}),
            {hrrr_srid}
        )
    );
    """
    return sql


def state_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSState,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    Build PostGIS SQL query to return state data from public.conus_raster_catalog 
    query will return geotiff bytes
    e.g.
        cur.execute(sql)
        geotiff_bytes = cur.fetchone()[0]
    """
    sql = f"""
        SELECT
            ST_AsGDALRaster(
                ST_Transform(
                    ST_Union(
                        ST_Clip(r.rast, g.geom, true)
                    ),
                    {export_epsg}
                ),
                'GTiff',
                ARRAY[
                    'COMPRESS=LZW',
                    'TILED=YES'
                ]
            ) AS geotiff
        FROM public.conus_raster_catalog r
        JOIN (
            SELECT geom
            FROM cb_2018_us_state_500k
            WHERE stusps = '{shape.value}'
        ) g
        ON ST_Intersects(r.rast, g.geom)
        WHERE
            r.timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
            AND r.data_var = '{var.value}'
        GROUP BY r.timepoint;
    """
    return sql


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
            (result_da >= -300) 
            & (result_da <= 300)
            & (result_da != 0)
            , result_da, np.nan
        ) # filter above 2x highest ever recorded windspeed: 150 m/s, windspeed can't be zero.

    return result_da.assign_attrs(da.attrs)


def floats_to_da(
    results: list[tuple[float]], 
    var: HRRRVar, 
    point: CONUSPoint, 
    timestamps: list[datetime],
    export_epsg: int | str = ""
) -> xr.DataArray:
    """Convert DB point query results to DataArray"""
    attrs=dict(
        hrrr_var=var.value,
        hrrr_level=var.level,
        long_name=var.long_name,
        units=var.units,
        crs=f"epsg:{export_epsg}",
        download_timestamp_utc=datetime.now(timezone.utc).isoformat(),
    )
    return xr.DataArray(
        data=[x[0] for x in results],
        coords=dict(
            lat=point.lat, 
            lon=point.lon, 
            time=timestamps,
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
    export_epsg: int | str = ""
) -> xr.DataArray:
    """
    Turn set of database results into a data array object
    """
    attrs=dict(
        hrrr_var=var.value,
        hrrr_level=var.level,
        long_name=var.long_name,
        units=var.units,
        crs=f"epsg:{export_epsg}",
        download_timestamp_utc=datetime.now(timezone.utc).isoformat(),
    )
    return postgis_output_data_filter(
        xr.concat(
            [binary_stream_to_da(x[0], da_name=var.value) for x in results],
            dim=timestamps
        )
        .rename({'concat_dim': 'time'})
        .sel(band=1)
        .assign_attrs(attrs)
    )

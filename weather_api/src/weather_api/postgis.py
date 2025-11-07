import os
import psycopg
import logging
import rioxarray
import subprocess
import numpy as np
import xarray as xr
from pathlib import Path
from datetime import datetime
from rasterio.io import MemoryFile

from weather_api.hrrr.schema import HRRRVar, CONUSState, BoundingBox, Point


logger = logging.getLogger(__name__)


class ConnectionString:
    def __init__(self, 
        postgres_host: str = "localhost", 
        postgres_port: str | int = 5432, 
        postgres_user: str | None = None, 
        postgres_password:str | None = None, 
        postgres_db: str | None = None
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


class PostGISInterface:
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
            connection_string = ConnectionString()
        self.postgres_connection_string = connection_string.string()
        self.conn = psycopg.connect(connection_string.string())
        self.tile = tile
        self.tile_size = f"{self.tile}x{self.tile}"
        self.srid = srid
        self.schema_name = schema_name
        self.table_name = table_name
        self.raster_table = f"{schema_name}.{table_name}"
        self.filename_column_name = filename_column_name
    
    def _command(self, raster_path: Path | str, raster2pgql_flags: list[str] | None = None) -> str:
        """raster2pgsql command to create entry in raster table in postGIS pointing to geotif outside DB"""
        if not raster2pgql_flags:
            raster2pgql_flags=[
                "Y",  # copy not update
                "b 1", # extract band 1 of the raster
                "a", # append to existing table
                "R", # register raster as outdb
                "I", # create spatial index
            ]
        flags_str = " -" +" -".join(raster2pgql_flags)
        return f'raster2pgsql -s {self.srid}{flags_str} -t {self.tile_size} -F -n "{self.filename_column_name}" "{raster_path}" {self.raster_table} | psql -d {self.postgres_connection_string}'
    
    def check_raster_data_exists(self, var=HRRRVar, timestamp=datetime) -> bool:
        check_exists_query = f"""
            SELECT COUNT(1)
            FROM public.conus_raster_catalog
            WHERE 
            data_var = '{var.value}'
            AND timepoint = '{timestamp.isoformat()}'
        """
        with self.conn.cursor() as cur:
            cur.execute(check_exists_query)
            result = cur.fetchone()
        
        try:
            data_exists = result[0]
            if data_exists:
                data_exists = True
            if not data_exists:
                data_exists = False

        except IndexError:
            data_exists = False
        
        return data_exists
        
    def upload(self, 
        geotiff_path: Path | str, 
        data_var: HRRRVar, 
        timepoint: datetime, 
        raster2pgql_flags: list[str] | None = None
    ) -> None:
        """
        upload outDB raster path to DB (i.e. from S3) and include data var and timing information about the data
        https://postgis.net/docs/using_raster_dataman.html
        """
        cmd = self._command(raster_path=geotiff_path, raster2pgql_flags=raster2pgql_flags)
        file_name = Path(geotiff_path).name
        logger.info(f"running raster2pgsql with: {cmd}")
        output = subprocess.run(cmd, capture_output=True, text=True, shell=True)
        logger.info(f"raster2pgsql output: {output}")
        if output.returncode != 0:
            logger.warning(f"file not uploaded to DB: {output.stderr}")
            return None

        update_raster_table_values = f"""
        UPDATE {self.schema_name}.{self.table_name} 
        SET timepoint = '{timepoint.isoformat()}', 
            data_var = '{data_var.value}' 
        WHERE source_file = '{file_name}';"""
        with self.conn.cursor() as cur:
            cur.execute(update_raster_table_values)
            self.conn.commit()


def bbox_query(
    var: HRRRVar,
    timepoint: datetime,
    bbox: BoundingBox,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    build query to fetch bbox from public.conus_raster_catalog query will return geotiff bytes
    e.g.
        cur.execute(sql)
        geotiff_bytes = cur.fetchone()[0]
    """
    extent = bbox.extent()
    bbox_ll_x: float = extent["xmin"]
    bbox_ll_y: float = extent["ymin"] 
    bbox_ur_x: float = extent["xmax"] 
    bbox_ur_y: float = extent["ymax"]
    bbox_coords_epsg: int = bbox.crs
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
    AND timepoint = '{timepoint.isoformat()}'
    AND ST_Intersects(
        rast,
        ST_Transform(
            ST_MakeEnvelope({bbox_ll_x}, {bbox_ll_y}, {bbox_ur_x}, {bbox_ur_y}, {bbox_coords_epsg}),
            {hrrr_srid}
        )
    );
    """
    return sql


def point_query(
    var: HRRRVar,
    timepoint: datetime,
    shape: Point,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    point_x = shape.lon.value
    point_y = shape.lat.value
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
    WHERE r.timepoint = '{timepoint.isoformat()}'
    AND r.data_var = '{var.value}'
    """
    # sql = f"""
    # SELECT ST_Value(
    #     r.rast,
    #     ST_Transform(
    #         ST_SetSRID(ST_MakePoint({point_x}, {point_y}), {input_projection_epsg}),
    #         {hrrr_srid}
    #     )
    # ) AS pixel_value
    # FROM public.conus_raster_catalog r
    # WHERE r.timepoint = '{timepoint.isoformat()}'
    # AND r.data_var = '{var.value}'
    # AND ST_Intersects(
    #     r.rast,
    #     ST_Transform(
    #         ST_SetSRID(ST_MakePoint({point_x}, {point_y}), {input_projection_epsg}),
    #         {hrrr_srid}
    #     )
    # );
    # """
    return sql


def state_query(
    var: HRRRVar,
    timepoint: datetime,
    shape: CONUSState,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    sql = f"""
    SELECT ST_AsGDALRaster(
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
    r.timepoint = '{timepoint.isoformat()}'
    and r.data_var = '{var.value}';
    """
    return sql


def point_value_to_da(point_value: float, var: HRRRVar, point: Point, timepoint: datetime):
    return xr.DataArray(
        data=[point_value],
        coords=dict(lat=point.lat.value, lon=point.lon.value, time=np.datetime64(timepoint.isoformat())),
        dims=["time"],
        attrs=dict(crs=4326, hrrrvar=var.value)
    ).rename(var.value)


def binary_stream_to_da(binary_stream: bytes, da_name: str) -> xr.DataArray:
    """Get DataArray object from db extracted geotiff binary stream"""
    with MemoryFile(binary_stream) as memfile:
        with memfile.open() as dataset:
            da = rioxarray.open_rasterio(dataset).rename(da_name)
    
    return da



def one_conus_var_from_db(
    var: HRRRVar, 
    timepoint: datetime, 
    shape: CONUSState| BoundingBox | Point, 
    conn: psycopg.connection,
    export_epsg: int = 4236
) -> xr.DataArray | None:
    """
    fetch specific data from the database
    params:
        var: HRRR variable to fetch
        timestamp: year, month, day and hour of data to fetch
        shape: state, boundingbox or point to fetch
        epsg: projection to return the data in 

    """
    match shape:
        case BoundingBox():
            sql = bbox_query(
                var=var, timepoint=timepoint, shape=shape, export_epsg=export_epsg 
            )
            
        case Point():
            sql = point_query(
                var=var, timepoint=timepoint, shape=shape, export_epsg=export_epsg 
            )
        
        case CONUSState():
            sql = state_query(
                var=var, timepoint=timepoint, shape=shape, export_epsg=export_epsg 
            )
    
    with conn.cursor() as cur:
        cur.execute(sql)
        match shape:
            case Point():
                point_value = cur.fetchone()[0]
                return point_value_to_da(
                    point_value=point_value, 
                    var=var,
                    point=shape,
                    timepoint=timepoint,
                )
            case _:
                geotiff_bytes = cur.fetchone()[0]
                return binary_stream_to_da(binary_stream=geotiff_bytes, da_name=var.value)

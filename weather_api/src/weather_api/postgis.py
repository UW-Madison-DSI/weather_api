import xarray as xr
import psycopg2
import subprocess
from datetime import datetime

from weather_api.hrrr.schema import HRRRVar, CONUSState, BoundingBox, Point


class ConnectionString:
    def __init__(self, postgres_user: str, postgres_password:str, postgres_db: str, postgres_host: str, postgres_port: str):
        self.postgres_user = postgres_user
        self.postgres_password = postgres_password
        self.postgres_db = postgres_db
        self.postgres_host = postgres_host
        self.postgres_port = postgres_port
    
    def string(self) -> str:
        return f"postgresql://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        
class RasterUpload:
    def __init__(
            self, 
            connection_string: ConnectionString, 
            tile: int = 128, 
            srid: int = 990099, 
            schema_name: str = "public", 
            table_name: str = "conus_raster_catalog"
        ) -> None:
        self.postgres_connection_string = connection_string.string()
        self.tile = tile
        self.tile_size = f"{self.tile}x{self.tile}"
        self.srid = srid
        self.schema_name = schema_name
        self.table_name = table_name
        self.raster_table = f"{schema_name}.{table_name}"
        self.formattable_command_string = f"raster2pgsql -s {self.srid} -a -R -I -C -t {self.tile_size} {raster_path} {self.raster_table} | psql -d {self.postgres_connection_string}"
    
    def command(self, raster_path) -> str:
        return self.formattable_command_string.format(raster_path=raster_path)


def write_conus_var_to_db(conn: ConnectionString, ds: xr.Dataset) -> None:
    """
    write conus_var dataset to postGIS database
    """
    var = list(ds.data_vars)[0]
    timestamp = ds.attrs["timestamp"]
    input_srid = 990099
        

    return None


def read_data_from_db(
    var: HRRRVar, 
    timestamp: datetime, 
    shape: CONUSState| BoundingBox | Point, 
    epsg: int = 4236
) -> xr.Dataset | None:
    """
    fetch specific data from the database
    params:
        var: HRRR variable to fetch
        timestamp: year, month, day and hour of data to fetch
        shape: state, boundingbox or point to fetch
        epsg: projection to return the data in 

    """
    return xr.Dataset()


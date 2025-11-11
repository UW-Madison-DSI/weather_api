from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import Response
import rioxarray  # required for GeoTIFF support
import logging
from typing import Annotated, Literal
from io import BytesIO

from weather_api.api.schema import Request
from weather_api.api.engine import get_data
from weather_api.hrrr.schema import Point, BoundingBox
from weather_api.config import load_config
from weather_api.s3 import s3_endpoint_client
from weather_api.postgis import PostGISRasterInterface


logger = logging.getLogger('uvicorn.error')
logger.setLevel(logging.DEBUG)

app = FastAPI(debug=True)
config = load_config()
postgis = PostGISRasterInterface()
s3_client = s3_endpoint_client()


@app.get("/")
async def read_root():
    return {"HRRR_API": "Welcome, this is the HRRR API. Use /docs for documentation."}


@app.get("/api/v1/hrrr/{request_type}/{output_format}/")
async def root(
    request: Annotated[Request, Query()],
    request_type: Literal["point", "boundingbox", "state"],
    output_format: Literal["netcdf", "geotiff", "json"],
) -> bytes | dict:
    """
    Fetch HRRR data for a given request type and output format.
    """
    if request_type == 'point' and output_format == 'geotiff':
        raise HTTPException(status_code=501, detail="GeoTIFF output format is not supported for point requests. Use netcdf or json instead.")
    
    match request_type: 
        case "point":
            if not (request.lat and request.lon):
                raise ValueError("Request point must have lat and lon defined.")
            
            shape = Point(lat=request.lat, lon=request.lon)
        
        case "boundingbox":
            if not (request.ll_lon and request.ll_lat and request.ur_lon and request.ur_lat):
                raise ValueError("Bounding box must have ll_lon, ll_lat, ur_lon, and ur_lat defined.")
            
            shape = BoundingBox.from_total_bounds((request.ll_lon, request.ll_lat, request.ur_lon, request.ur_lat))
            
        case "state":
            if not request.state:
                raise ValueError("State must be provided.")
            shape = request.state
        
        case _:
            raise ValueError("Either point, bbox, or state must be provided.")
    
    result_da = get_data(
        request=request, 
        shape=shape,
        postgis=postgis,
        s3_client=s3_client,
    )

    match output_format:
        case "netcdf":
            nc_bytes = result_da.to_netcdf()
            return Response(content=nc_bytes, media_type="application/octet-stream") #media_type="application/x-netcdf")
        
        case "geotiff":
            geotiff_bytes_buffer = BytesIO()
            result_da.rio.to_raster(    
                geotiff_bytes_buffer,
                driver="GTiff", 
                compression="lzw"
            )
            geotiff_bytes_buffer.seek(0)
            geotiff_bytes = geotiff_bytes_buffer.getvalue()
            return Response(content=geotiff_bytes, media_type="image/tiff")
    
        case "json":
            json_data = result_da.to_dict()
            return json_data

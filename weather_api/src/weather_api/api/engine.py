import json
import logging
import rioxarray  # required for .rio.to_raster GeoTIFF support
import xarray as xr
from io import BytesIO
from typing import Literal
from fastapi import HTTPException
from dask.distributed import Client
from fastapi.responses import Response

from weather_api.s3 import S3Interface
from weather_api.hrrr.schema import HRRRVar
from weather_api.hrrr.data import fetch_data
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.api.schema import BaseRequest, PointRequest, BBoxRequest, StateRequest


logger = logging.getLogger(__name__)


def get_data(
    request: PointRequest | BBoxRequest | StateRequest, 
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    output_format: Literal["json", "netcdf", "geotiff"],
    dask_client: Client,
) -> xr.DataArray:
    """
    Fetch and subset HRRR data based on the request and shape.
    :param request: Request object containing parameters.
    :param shape: Point, BoundingBox, or CONUSState object to subset.
    :return: Subsetted xarray DataArray.
    """
    if request.var.value == "ALL":
        logger.info(f"processing ALL request")
        all_vars = [v for v in HRRRVar if v != 'ALL']
        var_das = {} 
        for var in all_vars:
            var_das[var] = fetch_data(
                var=var,
                shape=request.shape(),
                export_epsg=request.epsg,
                start_timestamp=request.timestamp,
                end_timestamp=request.timestamp_end,
                postgis=postgis,
                s3=s3,
                dask_client=dask_client
            )
        attrs = {
            "hrrr_vars": json.dumps({k.value: v.attrs for k, v in var_das.items()})
        }
        result_da = xr.concat(var_das.values(), dim=[k.value for k in var_das.keys()]).rename({"concat_dim": "HRRRVar"}).rename("ALL")
        result_da.attrs = attrs
        return format_result_da(result_da=result_da, output_format=output_format)
    else:
        logger.info(f"processing {request.var.value} request")
        result_da = fetch_data(
            var=request.var,
            shape=request.shape(),
            export_epsg=request.epsg,
            start_timestamp=request.timestamp,
            end_timestamp=request.timestamp_end,
            postgis=postgis,
            s3=s3,
            dask_client=dask_client
        )
        return format_result_da(result_da=result_da, output_format=output_format)
    

def format_result_da(result_da, output_format: Literal["json", "netcdf", "geotiff"]) -> bytes | dict:
    """
    Convert results data array to API output format
    """
    if result_da is None:
        raise HTTPException(status_code=204, detail="Request processed successfully, but no data found.")
    
    match output_format:
        case "netcdf":
            nc_bytes = result_da.to_netcdf()
            return Response(content=nc_bytes, media_type="application/octet-stream")  # media_type="application/x-netcdf")
        
        case "geotiff":
            geotiff_bytes_buffer = BytesIO()
            result_da.rio.to_raster(    
                geotiff_bytes_buffer,
                driver="GTiff", 
                compression="lzw"
            )
            geotiff_bytes_buffer.seek(0)
            geotiff_bytes = geotiff_bytes_buffer.getvalue()
            return Response(content=geotiff_bytes, media_type="application/octet-stream")  # media_type="image/tiff")
    
        case "json":
            json_data = result_da.to_dict()
            return json_data

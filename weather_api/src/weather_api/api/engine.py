"""Request orchestration and output formatting (JSON / NetCDF / GeoTIFF) for data endpoints."""

import concurrent.futures
import json
import logging
from io import BytesIO
from typing import Any, Literal

import rioxarray  # noqa: F401 (required for .rio.to_raster GeoTIFF support)
import xarray as xr
from dask.distributed import Client
from fastapi import HTTPException
from fastapi.responses import Response

from weather_api.api.schema import BBoxRequest, PointRequest, StateRequest, shape_to_str
from weather_api.hrrr.data import fetch_data
from weather_api.hrrr.schema import HRRRVar
from weather_api.perf.monitor import RequestPerfCollector, timed_step
from weather_api.postgis.interface import PostGISRasterInterface
from weather_api.s3 import S3Interface

logger = logging.getLogger(__name__)


def download_filename(
    request: PointRequest | BBoxRequest | StateRequest,
    output_format: Literal["json", "netcdf", "geotiff"],
) -> str:
    """Create filename string"""
    start_str = request.timestamp.strftime("%Y%m%dT%H%M")
    end_str = request.timestamp_end.strftime("%Y%m%dT%H%M")
    shape_str = shape_to_str(shape=request.shape())
    if output_format == "json":
        output_extension = "json"
    elif output_format == "netcdf":
        output_extension = "nc"
    elif output_format == "geotiff":
        output_extension = "tif"

    return f"{request.var.value}_{shape_str}_{start_str}-{end_str}.{output_extension}"


def get_data(
    request: PointRequest | BBoxRequest | StateRequest,
    postgis: PostGISRasterInterface,
    s3: S3Interface,
    output_format: Literal["json", "netcdf", "geotiff"],
    dask_client: Client,
    perf_collector: RequestPerfCollector | None = None,
) -> tuple[dict | Response, int]:
    """
    Fetch and subset HRRR data based on the request and shape.
    :param request: Request object containing parameters.
    :param shape: Point, BoundingBox, or CONUSState object to subset.
    :return: Subsetted xarray DataArray.
    """
    if request.var.value == "ALL":
        logger.info("processing ALL request")
        all_vars = [v for v in HRRRVar if v != "ALL"]
        var_das = {}
        with timed_step(perf_collector, "fetch_data", var="ALL"):

            def _fetch_var(var):
                # Fresh S3Interface per thread — boto3 clients are not thread-safe
                thread_s3 = S3Interface()
                return fetch_data(
                    var=var,
                    shape=request.shape(),
                    export_epsg=request.epsg,
                    start_timestamp=request.timestamp,
                    end_timestamp=request.timestamp_end,
                    postgis=postgis,
                    s3=thread_s3,
                    dask_client=dask_client,
                    perf_collector=perf_collector,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=len(all_vars)) as executor:
                futures = {executor.submit(_fetch_var, var): var for var in all_vars}
                for future in concurrent.futures.as_completed(futures):
                    var = futures[future]
                    var_das[var] = future.result()
        attrs = {"hrrr_vars": json.dumps({k.value: v.attrs for k, v in var_das.items()})}
        result_da = (
            xr.concat(var_das.values(), dim=[k.value for k in var_das.keys()])
            .rename({"concat_dim": "HRRRVar"})
            .rename("ALL")
        )
        result_da.attrs = attrs

    else:
        logger.info(f"processing {request.var.value} request")
        with timed_step(perf_collector, "fetch_data", var=request.var.value):
            result_da = fetch_data(
                var=request.var,
                shape=request.shape(),
                export_epsg=request.epsg,
                start_timestamp=request.timestamp,
                end_timestamp=request.timestamp_end,
                postgis=postgis,
                s3=s3,
                dask_client=dask_client,
                perf_collector=perf_collector,
            )

    api_download_filename = download_filename(request=request, output_format=output_format)
    headers = {"Content-Disposition": f'attachment; filename="{api_download_filename}"'}
    with timed_step(perf_collector, "format_result_da", output_format=output_format):
        result = format_result_da(result_da=result_da, output_format=output_format, headers=headers)
    return result


def format_result_da(
    result_da,
    output_format: Literal["json", "netcdf", "geotiff"],
    headers: dict[str, Any] | None = None,
) -> tuple[dict | Response, int]:
    """
    Convert results data array to API output format. Returns (response, byte_count).
    """
    if result_da is None:
        raise HTTPException(
            status_code=204, detail="Request processed successfully, but no data found."
        )

    match output_format:
        case "netcdf":
            nc_bytes = result_da.to_netcdf()
            return Response(
                content=nc_bytes,
                media_type="application/octet-stream",
                headers=headers,
            ), len(nc_bytes)

        case "geotiff":
            geotiff_bytes_buffer = BytesIO()
            result_da.rio.to_raster(geotiff_bytes_buffer, driver="GTiff", compression="lzw")
            geotiff_bytes_buffer.seek(0)
            geotiff_bytes = geotiff_bytes_buffer.getvalue()
            return Response(
                content=geotiff_bytes,
                media_type="application/octet-stream",
                headers=headers,
            ), len(geotiff_bytes)

        case "json":
            json_data = result_da.to_dict()
            return json_data, len(json.dumps(json_data, default=str).encode())

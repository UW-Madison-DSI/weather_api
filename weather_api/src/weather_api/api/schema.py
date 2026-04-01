from __future__ import annotations

import os
import logging
import pandas as pd
from pathlib import Path
from fastapi import Query
from dotenv import load_dotenv
from typing import Annotated, Optional
from datetime import datetime, timezone, timedelta
from pydantic import BaseModel, Field, model_validator

from weather_api.hrrr.schema import HRRRVar, CONUSState


load_dotenv()
logger = logging.getLogger(__name__)


class EPSGBounds:
    def __init__(self, csv_path: Path | None = None, delimiter: str = "|") -> None:
        if not csv_path:
            csv_path = os.environ.get("EPSG_DEFINITIONS_CSV_PATH")
        self.df = pd.read_csv(csv_path, delimiter=delimiter)

    def lookup_epsg_code(self, epsg_code: int) -> dict[str, float]:
        """return dict of epsg_code/CONUS intersection bounding box extremes"""
        if epsg_code not in self.df["auth_srid"].tolist():
            raise ValueError(f"{epsg_code} is an unsupported projection")

        bounds_cols = ["min_lon", "min_lat", "max_lon", "max_lat"]
        return self.df[self.df["auth_srid"]==epsg_code][bounds_cols].reset_index(drop=True).to_dict(orient='records')[0]
    
    def min_max_lon_lat(self, epsg_code: int) -> tuple[float, float, float, float]:
        """return min_lon, max_lon, min_lat, max_lat"""
        bounds = self.lookup_epsg_code(epsg_code=epsg_code)
        return bounds["min_lon"], bounds["max_lon"], bounds["min_lat"], bounds["max_lat"], 


EPSG_BOUNDS = EPSGBounds(Path(os.environ.get("EPSG_DEFINITIONS_CSV_PATH")))


class CONUSPoint(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 point values
    """
    lat: float
    lon: float
    crs: int


class CONUSBoundingBox(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 bounding box values
    """
    ll_lon: float
    ll_lat: float
    ur_lon: float
    ur_lat: float
    crs: int


def shape_to_str(shape: CONUSPoint | CONUSBoundingBox | CONUSState) -> str:
    match shape:
        case CONUSPoint():
            str = f"{shape.lat}_{shape.lon}"
        case CONUSBoundingBox():
            str = f"{shape.ll_lat}_{shape.ll_lon}_{shape.ur_lat}_{shape.ur_lon}"
        case CONUSState():
            str = f"{shape.value}"
    return str


def min_hrrr_zarr_data_date() -> datetime:
    return datetime(2016,8,23,14, tzinfo=timezone.utc)


def max_hrrr_zarr_data_date() -> datetime:
    return datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


MAX_TIME_RANGE_DAYS = int(os.environ.get("MAX_TIME_RANGE_DAYS", "31"))

DATETIME_FIELD_KWARGS = dict(
    gt=min_hrrr_zarr_data_date(),
    lt=max_hrrr_zarr_data_date(),
    description=(
        f"Datetime in UTC. Must be between {min_hrrr_zarr_data_date()} and {max_hrrr_zarr_data_date()}. "
        f"The maximum allowed time range per request is {MAX_TIME_RANGE_DAYS} days "
    )
)

class BaseRequest(BaseModel):
    var: HRRRVar
    timestamp: Annotated[datetime, Field(..., **DATETIME_FIELD_KWARGS)]
    timestamp_end: Annotated[Optional[datetime], Field(default=None, **DATETIME_FIELD_KWARGS)]
    epsg: Annotated[int, Field(default=4326, description=f"EPSG code for input coordinate(s) spatial reference system, results will be returned in the same.")]

    @model_validator(mode='after')
    def ensure_datetime_end_is_last(self) -> BaseRequest:
        if not self.timestamp_end:
            self.timestamp_end = self.timestamp

        if self.timestamp > self.timestamp_end:
            self.timestamp_end, self.timestamp = self.timestamp, self.timestamp_end

        delta_days = (self.timestamp_end - self.timestamp).total_seconds() / 86400
        if delta_days > MAX_TIME_RANGE_DAYS:
            raise ValueError(
                f"Time range of {delta_days:.1f} days exceeds the maximum of {MAX_TIME_RANGE_DAYS} days. "
            )

        return self


class PointRequest(BaseRequest):
    lat: Annotated[float, Query(description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4")]
    lon: Annotated[float, Query(description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9")]

    def shape(self) -> CONUSPoint:
        """get shape object"""
        return CONUSPoint(
            lat=self.lat, 
            lon=self.lon, 
            crs=self.epsg
        )

    @model_validator(mode='after')
    def validate_projection_conus_bounds(self) -> PointRequest:
        min_lon, max_lon, min_lat, max_lat = EPSG_BOUNDS.min_max_lon_lat(self.epsg)
        if not min_lon < self.lon < max_lon:
            raise ValueError(f"{self.lon} is outside EPSG {self.epsg} bounds {min_lon}, {max_lon}")
        if not min_lat < self.lat < max_lat:
            raise ValueError(f"{self.lat} is outside EPSG {self.epsg} bounds {min_lat}, {max_lat}")
        return self    


class BBoxRequest(BaseRequest):
    ll_lon: Annotated[float, Query(description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9")]
    ll_lat: Annotated[float, Query(description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4")]
    ur_lon: Annotated[float, Query(description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9")]
    ur_lat: Annotated[float, Query(description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4")]

    def shape(self) -> CONUSBoundingBox:
        """get shape object"""
        return CONUSBoundingBox(
            ll_lon=self.ll_lon,
            ll_lat=self.ll_lat,
            ur_lon=self.ur_lon,
            ur_lat=self.ur_lat,
            crs=self.epsg
        )
    
    @model_validator(mode='after')
    def validate_projection_conus_bounds(self) -> PointRequest:
        min_lon, max_lon, min_lat, max_lat = EPSG_BOUNDS.min_max_lon_lat(self.epsg)
        for this_lon in [self.ll_lon, self.ur_lon]:
            if not min_lon < this_lon < max_lon:
                raise ValueError(f"{this_lon} is outside EPSG {self.epsg} bounds {min_lon}, {max_lon}")
        for this_lat in [self.ll_lat, self.ur_lat]:
            if not min_lat < this_lat < max_lat:
                raise ValueError(f"{this_lat} is outside EPSG {self.epsg} bounds {min_lat}, {max_lat}")
        return self    


class StateRequest(BaseRequest):
    state: CONUSState

    def shape(self) -> CONUSState:
        """get shape object"""
        return CONUSState(self.state)

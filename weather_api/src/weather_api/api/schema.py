from __future__ import annotations
from typing import Annotated
from fastapi import Query
import pydantic
from pydantic import BaseModel
from datetime import datetime

from weather_api.hrrr.schema import HRRRVar, CONUSState, Latitude, Longitude, Point


CONUS_EXTENT = {
    "lon_min": -125,
    "lon_max": -67,
    "lat_min": 24,
    "lat_max": 50,
}


class CONUSLatitude(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 latitude values
    """
    value: float
    
    @pydantic.field_validator("value")
    @classmethod
    def lat_range(cls, v: float) -> float:
        if not CONUS_EXTENT["lat_min"] <= v <= CONUS_EXTENT["lat_max"]:
            raise ValueError(f"latitude must be within the range of {CONUS_EXTENT['lat_min']} to {CONUS_EXTENT['lat_max']}")
        return v


class CONUSLongitude(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 longitude values
    """
    value: float
    
    @pydantic.field_validator("value")
    @classmethod
    def lon_range(cls, v: float) -> float:
        if not CONUS_EXTENT["lon_min"] <= v <= CONUS_EXTENT["lon_max"]:
            raise ValueError(f"longitude must be within the range of {CONUS_EXTENT['lon_min']} to {CONUS_EXTENT['lon_max']}")
        return v


class CONUSPoint(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 point values
    """
    lat: CONUSLatitude
    lon: CONUSLongitude


class CONUSBoundingBox(BaseModel):
    """
    represent CONUS EPSG:4326/WGS84 bounding box values
    """
    ll_lon: CONUSLongitude
    ll_lat: CONUSLatitude
    ur_lon: CONUSLongitude
    ur_lat: CONUSLatitude


class Request(BaseModel):
    var: HRRRVar
    year: Annotated[int, Query(ge=2014, le=datetime.now().year)]
    month: Annotated[int, Query(ge=1, le=12)]
    day: Annotated[int, Query(ge=1, le=31)]
    hour: Annotated[int, Query(ge=0, le=23)]
    year_end: Annotated[int | None, Query(ge=2014, le=datetime.now().year)] = None
    month_end: Annotated[int | None, Query(ge=1, le=12)] = None
    day_end: Annotated[int | None, Query(ge=1, le=31)] = None
    hour_end: Annotated[int | None, Query(ge=0, le=23)] = None
    lat: Annotated[float | None, Query(ge=24, le=50)] = None
    lon: Annotated[float | None, Query(ge=-125, le=-67)] = None
    ll_lon: Annotated[float | None, Query(ge=-125, le=-67)] = None
    ll_lat: Annotated[float | None, Query(ge=24, le=50)] = None
    ur_lon: Annotated[float | None, Query(ge=-125, le=-67)] = None
    ur_lat: Annotated[float | None, Query(ge=24, le=50)] = None
    state: CONUSState | None = None

    # def shape(self) -> CONUSPoint | CONUSBoundingBox | CONUSState:
    #     """
    #     Create a shape based on the request parameters.
    #     :return: Point, BoundingBox, or CONUSState object.
    #     """
    #     if self.lat is not None and self.lon is not None:
    #         return Point(lat=Latitude(value=self.lat), lon=Longitude(value=self.lon))
    #     elif self.ll_lon is not None and self.ll_lat is not None and self.ur_lon is not None and self.ur_lat is not None:
    #         return CONUSBoundingBox(
    #             ll_lon=Longitude(value=self.ll_lon),
    #             ll_lat=Latitude(value=self.ll_lat),
    #             ur_lon=Longitude(value=self.ur_lon),
    #             ur_lat=Latitude(value=self.ur_lat)
    #         )
    #     elif self.state is not None:
    #         return self.state
    #     else:
    #         raise ValueError("Either lat/lon or bounding box coordinates must be provided.")


from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import pandas as pd
from dotenv import load_dotenv
from fastapi import Query
from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema, model_validator

from weather_api.hrrr.schema import CONUSState, HRRRVar


class JobResponse(BaseModel):
    """Returned with HTTP 202 when data must be fetched from the archive."""

    job_id: str
    status: str
    created_at: str
    estimated_seconds: int | None = None
    estimated_ready_at: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    status_url: str
    download_url: str
    error_message: str | None = None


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
        return (
            self.df[self.df["auth_srid"] == epsg_code][bounds_cols]
            .reset_index(drop=True)
            .to_dict(orient="records")[0]
        )

    def min_max_lon_lat(self, epsg_code: int) -> tuple[float, float, float, float]:
        """return min_lon, max_lon, min_lat, max_lat"""
        bounds = self.lookup_epsg_code(epsg_code=epsg_code)
        return (
            bounds["min_lon"],
            bounds["max_lon"],
            bounds["min_lat"],
            bounds["max_lat"],
        )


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


def _parse_flexible_datetime(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        for fmt in (
            "%Y%m%dT%H",  # 20231215T10
            "%Y%m%dT%H%M",  # 20231215T1000
            "%Y%m%dT%H%M%SZ",  # 20231215T100000Z
            "%Y%m%dT%H%M%S",  # 20231215T100000
            "%Y-%m-%dT%H:%M:%S",  # 2026-02-01T00:00:00  (no tz)
            "%Y-%m-%dT%H:%M",  # 2026-02-01T00:00     (no tz)
            "%Y-%m-%dT%H",  # 2026-02-01T00        (no tz)
            "%Y-%m-%d %H:%M:%S",  # 2026-02-01 00:00:00  (no tz)
            "%Y-%m-%d %H:%M",  # 2026-02-01 00:00     (no tz)
            "%Y-%m-%d %H",  # 2026-02-01 00     (no tz)
        ):
            try:
                return datetime.strptime(value, fmt).replace(tzinfo=UTC)
            except ValueError:
                pass
    return value  # let Pydantic's standard parser handle tz-aware strings


FlexibleDatetime = Annotated[
    datetime,
    BeforeValidator(_parse_flexible_datetime),
    WithJsonSchema(
        {
            "type": "string",
            "description": "ISO 8601 datetime in UTC — standard (2023-12-15T10:30:45Z) or compact (20231215T10[30[45[Z]]])",
        }
    ),
]


def min_hrrr_zarr_data_date() -> datetime:
    """
    returns datetime at one hour before first hrrr zarr entry
    https://hrrrzarr.s3.amazonaws.com/index.html#sfc/20160823/
    """
    return datetime(2016, 8, 23, 13, tzinfo=UTC)


def max_hrrr_zarr_data_date() -> datetime:
    """
    returns datetime for previous hour, assumes that two hours ago data is available on HRRR archive.
    """
    return datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(hours=1)


MAX_TIME_RANGE_DAYS = int(os.environ.get("MAX_TIME_RANGE_DAYS", "7"))

DATETIME_FIELD_KWARGS = dict(
    gt=min_hrrr_zarr_data_date(),
    lt=max_hrrr_zarr_data_date(),
    description=(
        f"Datetime in UTC. Must be greater than {min_hrrr_zarr_data_date()} and less than {max_hrrr_zarr_data_date()}. "
        f"The maximum allowed time range per request is {MAX_TIME_RANGE_DAYS} days.\n"
        f"Expected datetime format is ISO 8601 '%Y-%m-%d[T| ]%H[:%M:%S+00:00]' or compact ISO 8601 ('%Y%m%dT%H[%M%SZ]') - minutes, seconds, tz optional"
    ),
)


class BaseRequest(BaseModel):
    var: HRRRVar
    timestamp: Annotated[FlexibleDatetime, Field(..., **DATETIME_FIELD_KWARGS)]
    timestamp_end: Annotated[FlexibleDatetime | None, Field(default=None, **DATETIME_FIELD_KWARGS)]
    epsg: Annotated[
        int,
        Field(
            default=4326,
            description="EPSG code for input coordinate(s) spatial reference system, results will be returned in the same.",
        ),
    ]

    @model_validator(mode="after")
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
    lat: Annotated[
        float,
        Query(
            description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4"
        ),
    ]
    lon: Annotated[
        float,
        Query(
            description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9"
        ),
    ]

    def shape(self) -> CONUSPoint:
        """get shape object"""
        return CONUSPoint(lat=self.lat, lon=self.lon, crs=self.epsg)

    @model_validator(mode="after")
    def validate_projection_conus_bounds(self) -> PointRequest:
        min_lon, max_lon, min_lat, max_lat = EPSG_BOUNDS.min_max_lon_lat(self.epsg)
        if not min_lon < self.lon < max_lon:
            raise ValueError(f"{self.lon} is outside EPSG {self.epsg} bounds {min_lon}, {max_lon}")
        if not min_lat < self.lat < max_lat:
            raise ValueError(f"{self.lat} is outside EPSG {self.epsg} bounds {min_lat}, {max_lat}")
        return self


class BBoxRequest(BaseRequest):
    ll_lon: Annotated[
        float,
        Query(
            description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9"
        ),
    ]
    ll_lat: Annotated[
        float,
        Query(
            description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4"
        ),
    ]
    ur_lon: Annotated[
        float,
        Query(
            description="Longitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > -124.8, < -66.9"
        ),
    ]
    ur_lat: Annotated[
        float,
        Query(
            description="Latitude value between the extremes of CONUS in your specified coordinate sytem e.g. EPSG 4326: > 24.4, < 49.4"
        ),
    ]

    def shape(self) -> CONUSBoundingBox:
        """get shape object"""
        return CONUSBoundingBox(
            ll_lon=self.ll_lon,
            ll_lat=self.ll_lat,
            ur_lon=self.ur_lon,
            ur_lat=self.ur_lat,
            crs=self.epsg,
        )

    @model_validator(mode="after")
    def validate_projection_conus_bounds(self) -> PointRequest:
        min_lon, max_lon, min_lat, max_lat = EPSG_BOUNDS.min_max_lon_lat(self.epsg)
        for this_lon in [self.ll_lon, self.ur_lon]:
            if not min_lon < this_lon < max_lon:
                raise ValueError(
                    f"{this_lon} is outside EPSG {self.epsg} bounds {min_lon}, {max_lon}"
                )
        for this_lat in [self.ll_lat, self.ur_lat]:
            if not min_lat < this_lat < max_lat:
                raise ValueError(
                    f"{this_lat} is outside EPSG {self.epsg} bounds {min_lat}, {max_lat}"
                )
        return self


class StateRequest(BaseRequest):
    state: CONUSState

    def shape(self) -> CONUSState:
        """get shape object"""
        return CONUSState(self.state)

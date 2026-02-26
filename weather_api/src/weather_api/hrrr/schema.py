from __future__ import annotations

from enum import StrEnum
from typing import Literal


class CONUSState(StrEnum):
    AL = "AL"
    AZ = "AZ"
    AR = "AR"
    CA = "CA"
    CO = "CO"
    CT = "CT"
    DE = "DE"
    FL = "FL"
    GA = "GA"
    ID = "ID"
    IL = "IL"
    IN = "IN"
    IA = "IA"
    KS = "KS"
    KY = "KY"
    LA = "LA"
    ME = "ME"
    MD = "MD"
    MA = "MA"
    MI = "MI"
    MN = "MN"
    MS = "MS"
    MO = "MO"
    MT = "MT"
    NE = "NE"
    NV = "NV"
    NH = "NH"
    NJ = "NJ"
    NM = "NM"
    NY = "NY"
    NC = "NC"
    ND = "ND"
    OH = "OH"
    OK = "OK"
    OR = "OR"
    PA = "PA"
    RI = "RI"
    SC = "SC"
    SD = "SD"
    TN = "TN"
    TX = "TX"
    UT = "UT"
    VT = "VT"
    VA = "VA"
    WA = "WA"
    WV = "WV"
    WI = "WI"
    WY = "WY"


VALID_HRRR_LEVELS = {
    "PRES": "surface",
    "TMP": "2m_above_ground",
    "DPT": "2m_above_ground",
    "RH": "2m_above_ground",
    "UGRD": "10m_above_ground",
    "VGRD": "10m_above_ground",
    "TSOIL": "0.04_0.04m_below_ground",
    "SOILW": "0.04_0.04m_below_ground",
    "WSPD": "10m_above_ground",
    "WDIR": "10m_above_ground",
}

VALID_HRRR_UNITS = {
    "PRES": "Pa",
    "TMP": "K",
    "DPT": "K",
    "RH": "%",
    "UGRD": "m/s",
    "VGRD": "m/s",
    "TSOIL": "K",
    "SOILW": "fraction",
    "WSPD": "m/s",
    "WDIR": "degrees",
}

HRRR_LONG_NAMES = {
    "PRES": "Pressure",
    "TMP": "Temperature",
    "DPT": "Dew Point",
    "RH": "Relative Humidity",
    "UGRD": "U (Eastward) wind component",
    "VGRD": "V (Northward) wind component",
    "TSOIL": "Soil Temperature",
    "SOILW": "Soil Wetness",
    "WSPD": "Wind Speed",
    "WDIR": "Wind Direction",
}

CALCULATED_VAR_DEPENDENT_VARS = {
    "WSPD": ["UGRD", "VGRD"],
    "WDIR": ["UGRD", "VGRD"],
}


type HRRRLevel = Literal["surface", "2m_above_ground", "10m_above_ground", "0_04-0_04m_below_surface"]


class HRRRVar(StrEnum):
    TMP = "TMP"
    PRES = "PRES"
    DPT = "DPT"
    RH = "RH"
    UGRD = "UGRD"
    VGRD = "VGRD"
    TSOIL = "TSOIL"
    SOILW = "SOILW"
    WSPD = "WSPD"
    WDIR = "WDIR"
    ALL = "ALL"

    @property
    def level(self) -> HRRRLevel:
        """
        Get the level of the variable.
        :return: level of the variable
        """
        return VALID_HRRR_LEVELS.get(self.value, None)
    
    @property
    def units(self) -> str:
        return VALID_HRRR_UNITS.get(self.value, None)
    
    @property
    def long_name(self) -> str:
        return HRRR_LONG_NAMES.get(self.value, None)

    @property
    def calculated(self) -> bool:
        """
        Check if the variable is calculated from other variables.
        :return: True if the variable is calculated, False otherwise
        """
        return self.value in CALCULATED_VAR_DEPENDENT_VARS
    
    @property
    def dependent_vars(self) -> list[HRRRVar]:
        """
        Get the dependent variables if the variable is calculated.
        :return: list of dependent HRRRVar
        """
        if self.calculated:
            return [HRRRVar(var) for var in CALCULATED_VAR_DEPENDENT_VARS[self.value]]
        return [self.value]
        
    @property
    def s3_root(self) -> str:
        """
        Get the S3 root for the variable.
        :return: S3 root path
        """
        if self.value in ["TSOIL", "SOILW"]:
            return f"s3://hrrrzarr/prs/"
        
        else:
            return f"s3://hrrrzarr/sfc/"


class Latitude:
    """
    represent latitude values
    """
    def __init__(self, value: float, crs: str | None = None):
        self.value = value
        self.crs = crs

    def __repr__(self):
        return f"Latitude(value={self.value}, crs='{self.crs}')"
    
    def __eq__(self, other):
        if not isinstance(other, Latitude):
            return False
        if self.value == other.value:
            return True
        return False
    
    @property
    def crs(self) -> str | None:
        return self._crs
    
    @crs.setter
    def crs(self, crs: str) -> None:
        self._crs = crs
    
    def with_precision(self, precision: int) -> Latitude:
        lat = round(self.value, precision)
        return Latitude(lat, crs=self.crs)


class Longitude:
    """
    represent longitude values
    """
    def __init__(self, value: float, crs: str | None = None):
        self.value = value
        self.crs = crs

    def __repr__(self):
        return f"Longitude(value={self.value}, crs='{self.crs}')"
    
    def __eq__(self, other):
        if not isinstance(other, Longitude):
            return False
        if self.value == other.value:
            return True
        return False

    
    @property
    def crs(self) -> str | None:
        return self._crs
    
    @crs.setter
    def crs(self, crs: str) -> None:
        self._crs = crs

    def with_precision(self, precision: int) -> Longitude:
        lon = round(self.value, precision)
        return Longitude(lon, crs=self.crs)


class Point:
    def __init__(self, lat: Latitude | float, lon: Longitude | float, crs: str | None = None):
        self.lat = lat if isinstance(lat, Latitude) else Latitude(lat)
        self.lon = lon if isinstance(lon, Longitude) else Longitude(lon)
        self.crs = crs

    @classmethod
    def from_tuple(cls, coords: tuple[float, float], crs: str | None = None) -> Point:
        """
        Create a Point from a tuple of (latitude, longitude).
        :param coords: tuple of (latitude, longitude)
        :param crs: Coordinate reference system
        """
        if len(coords) != 2:
            raise ValueError("coords must be a tuple of two floats (latitude, longitude).")
        
        return cls(lat=coords[0], lon=coords[1], crs=crs)
    
    def __repr__(self):
        return f"Point(lat={self.lat}, lon={self.lon}, crs='{self.crs}')"
    
    def __eq__(self, other):
        if not isinstance(other, Point):
            return False
        if self.lat.value == other.lat.value and self.lon.value == other.lon.value:
            return True
        return False
    
    @property
    def crs(self) -> str | None:
        return self._crs
    
    @crs.setter
    def crs(self, crs: str) -> None:
        self._crs = crs
        self.lat.crs = crs
        self.lon.crs = crs
    
    def with_precision(self, precision: int) -> Point:
        lat = self.lat.with_precision(precision)
        lon = self.lon.with_precision(precision)
        return Point(lat=lat, lon=lon, crs=self.crs)
    
    def xr_sel(self, coord_names: tuple[str, str] | None = None) -> dict[str, float]:
        if not coord_names:
            coord_names = ("projection_x_coordinate", "projection_y_coordinate")
        if len(coord_names) != 2:
            raise ValueError("coord_names must be a tuple of two strings.")
        
        return {
            coord_names[0]: self.lon.value,
            coord_names[1]: self.lat.value,
        }
    

class BoundingBox:
    def __init__(self, bottom_left: Point, top_right: Point, crs: str | None = None):
        self.bottom_left = bottom_left
        self.top_right = top_right
        self.crs = crs
    
    @property
    def crs(self) -> str | None:
        return self._crs
    
    @crs.setter 
    def crs(self, crs: str) -> None:
        self._crs = crs
        self.bottom_left.crs = crs
        self.top_right.crs = crs
        
    @property
    def extent(self) -> dict[str, float]:
        return {
        "xmin": self.bottom_left.lon.value,
        "xmax": self.top_right.lon.value,
        "ymin": self.bottom_left.lat.value,
        "ymax": self.top_right.lat.value,
    }

    @classmethod
    def from_point_and_pad(cls, point: Point, pad: float | tuple[float], crs: str | None = None) -> BoundingBox:
        if isinstance(pad, tuple):
            pad_lat, pad_lon = pad
        else:
            pad_lat = pad_lon = pad
        
        bl = Point(
            lat=point.lat.value - pad_lat, 
            lon=point.lon.value - pad_lon
        )
        tr = Point(
            lat=point.lat.value + pad_lat, 
            lon=point.lon.value + pad_lon
        )
        return cls(bottom_left=bl, top_right=tr, crs=crs)
    
    @classmethod
    def from_total_bounds(cls, total_bounds: tuple[float, float, float, float], crs: str | None = None) -> BoundingBox:
        """
        Create a BoundingBox from geopandas GeoDataFrame entry's .total_bounds()
        :param total_bounds: tuple of  xmin=xmin, ymin=ymin, xmax=xmax, ymax=ymax, 
        :param crs: Coordinate reference system
        """
        bl = Point(
            lat=total_bounds[1], 
            lon=total_bounds[0]
        )
        tr = Point(
            lat=total_bounds[3], 
            lon=total_bounds[2]
        )
        return cls(bottom_left=bl, top_right=tr, crs=crs)
    
    def xr_sel(self) -> dict[str, slice]:
        return dict(
            projection_x_coordinate=slice(self.bottom_left.lon.value, self.top_right.lon.value),
            projection_y_coordinate=slice(self.bottom_left.lat.value, self.top_right.lat.value)
        )
    
    def __repr__(self):
        return f"BoundingBox(bottom_left={self.bottom_left}, top_right={self.top_right}, crs='{self.crs}')"
    
    def __eq__(self, other):
        if not isinstance(other, BoundingBox):
            return False
        if self.bottom_left == other.bottom_left and self.top_right == other.top_right:
            return True
        return False
    
    def with_precision(self, precision: int) -> BoundingBox:
        bl = self.bottom_left.with_precision(precision)
        tr = self.top_right.with_precision(precision)
        return BoundingBox(bl, tr, crs=self.crs)

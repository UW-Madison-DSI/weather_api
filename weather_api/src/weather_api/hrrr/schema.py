"""HRRR variable and CONUS-state enums plus per-variable metadata (units, level, S3 root, dependencies)."""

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


type HRRRLevel = Literal[
    "surface", "2m_above_ground", "10m_above_ground", "0_04-0_04m_below_surface"
]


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
            return "s3://hrrrzarr/prs/"

        else:
            return "s3://hrrrzarr/sfc/"

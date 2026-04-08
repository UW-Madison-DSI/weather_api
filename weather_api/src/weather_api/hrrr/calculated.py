from datetime import datetime

import numpy as np
import xarray as xr

from weather_api.hrrr.schema import HRRRVar
from weather_api.s3 import sanitize_data_for_serialization


def wind_speed(
    u: xr.DataArray | np.ndarray | float, v: xr.DataArray | np.ndarray | float
) -> xr.DataArray | np.ndarray | float:
    """Calculate wind speed (m/s) from u and v components."""
    return (u**2 + v**2) ** 0.5


def wind_direction(
    u: xr.DataArray | np.ndarray | float, v: xr.DataArray | np.ndarray | float
) -> xr.DataArray | np.ndarray | float:
    """Calculate direction wind is coming FROM in degrees (0-360), from u and v components."""

    data_array_inputs = False
    if isinstance(u, xr.DataArray) and isinstance(v, xr.DataArray):
        # Handle xarray DataArray inputs
        data_array_inputs = True
        original_u = u.copy()
        u = u.values
        v = v.values

    unit_circle_rads = np.arctan2(v, u)
    unit_circle_degs = unit_circle_rads * (180 / np.pi)  # ± 180
    unit_circle_360_degs = (
        180 + unit_circle_degs
    ) % 360  # flip direction, and convert to 0-360 range

    # create boolean masks for quadrants
    first_quadrant = (0 <= unit_circle_360_degs) & (unit_circle_360_degs <= 90)
    remaining_quadrants = (90 < unit_circle_360_degs) & (unit_circle_360_degs <= 360)

    # calculate direction based on quadrant
    direction_degrees = np.zeros_like(unit_circle_360_degs, dtype=float)
    direction_degrees[first_quadrant] = 90 - unit_circle_360_degs[first_quadrant]
    direction_degrees[remaining_quadrants] = (450 - unit_circle_360_degs[remaining_quadrants]) % 360

    # Handle case where u and v are both zero
    direction_degrees[(u == 0) & (v == 0)] = np.nan  # No wind direction if both components are zero

    if data_array_inputs:
        # Convert back to xarray DataArray if inputs were xarray DataArrays
        direction_degrees = xr.DataArray(
            direction_degrees, coords=original_u.coords, dims=original_u.dims
        )
        direction_degrees.attrs = original_u.attrs.copy()
        direction_degrees.attrs["units"] = "degrees"
        direction_degrees.attrs["long_name"] = "Wind Direction"
    return direction_degrees


def wind_speed_from_ds(u: xr.Dataset, v: xr.Dataset) -> xr.Dataset:
    """Calculate wind speed (m/s) from u and v components."""
    hrrr_var = "WSPD"
    wind_speed_da = (
        wind_speed(u.UGRD, v.VGRD)
        .astype("float32")
        .rename(hrrr_var)
        .assign_attrs(
            {
                "units": "m/s",
                "long_name": "Wind Speed",
            }
        )
    )
    wind_speed_ds = wind_speed_da.to_dataset()
    wind_speed_ds = sanitize_data_for_serialization(wind_speed_ds)
    wind_speed_ds = wind_speed_ds.assign_attrs(wind_speed_ds.attrs | {"hrrr_var": hrrr_var})
    return wind_speed_ds


def wind_direction_from_ds(u: xr.Dataset, v: xr.Dataset) -> xr.Dataset:
    """Calculate wind direction (degrees) from u and v components."""
    hrrr_var = "WDIR"
    wind_direction_da = (
        wind_direction(u.UGRD, v.VGRD)
        .astype("float32")
        .rename(hrrr_var)
        .assign_attrs(
            {
                "units": "degrees",
                "long_name": "Wind Direction",
            }
        )
    )
    wind_direction_ds = wind_direction_da.to_dataset()
    wind_direction_ds = sanitize_data_for_serialization(wind_direction_ds)
    wind_direction_ds = wind_direction_ds.assign_attrs(
        wind_direction_ds.attrs | {"hrrr_var": hrrr_var}
    )
    return wind_direction_ds


def calculate(
    var: HRRRVar, dependent_var_dses: list[xr.Dataset], timestamp: datetime
) -> xr.Dataset:
    """
    Calculate the variable from its dependent variables.
    :param dependent_var_dses: list of xarray Datasets for dependent variables
    :return: xarray Dataset with the calculated variable
    """
    if not var.calculated:
        raise ValueError(f"{var.value} is not a calculated variable.")

    hrrr_attrs = {
        "hrrr_var": var.name,
        "hrrr_var_level": var.level,
        "hrrr_year": timestamp.strftime("%Y"),
        "hrrr_month": timestamp.strftime("%m"),
        "hrrr_day": timestamp.strftime("%d"),
        "hrrr_hour": timestamp.strftime("%H"),
    }

    if var.value == "WSPD":
        u = [x for x in dependent_var_dses if "UGRD" in list(x.data_vars)][0]
        v = [x for x in dependent_var_dses if "VGRD" in list(x.data_vars)][0]
        da = wind_speed_from_ds(u=u, v=v)
        da.attrs = da.attrs | hrrr_attrs
        for dep_ds in dependent_var_dses:
            if "time" in dep_ds.coords:
                da = da.assign_coords(time=dep_ds.coords["time"])
                break
        return da

    elif var.value == "WDIR":
        u = [x for x in dependent_var_dses if "UGRD" in list(x.data_vars)][0]
        v = [x for x in dependent_var_dses if "VGRD" in list(x.data_vars)][0]
        da = wind_direction_from_ds(u=u, v=v)
        da.attrs = da.attrs | hrrr_attrs
        for dep_ds in dependent_var_dses:
            if "time" in dep_ds.coords:
                da = da.assign_coords(time=dep_ds.coords["time"])
                break
        return da

    else:
        raise NotImplementedError(f"Calculation for {var.value} is not implemented.")

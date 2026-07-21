"""
Unit tests for weather_api.postgis.interface

Tests cover pure / mockable components:
  - ConnectionString
  - PostGISRasterInterface._raster2pgsql_command
  - postgis_output_data_filter
  - floats_to_da

Database-dependent methods (get_missing_timestamps, register_raster, fetch)
are exercised at the integration level and are not covered here.
"""
import pytest
import numpy as np
import xarray as xr
from datetime import datetime, timezone

from weather_api.postgis.interface import (
    ConnectionString,
    PostGISRasterInterface,
    postgis_output_data_filter,
    floats_to_da,
)
from weather_api.api.schema import CONUSPoint
from weather_api.hrrr.schema import HRRRVar


# ---------------------------------------------------------------------------
# ConnectionString
# ---------------------------------------------------------------------------

class TestConnectionString:
    def _cs(self, **kwargs):
        defaults = dict(
            postgres_host="localhost",
            postgres_port=5432,
            postgres_user="testuser",
            postgres_password="testpass",
            postgres_db="testdb",
        )
        defaults.update(kwargs)
        return ConnectionString(**defaults)

    def test_string_format(self):
        cs = self._cs()
        assert cs.string() == "postgresql://testuser:testpass@localhost:5432/testdb"

    def test_host_embedded_in_string(self):
        cs = self._cs(postgres_host="postgis")
        assert "@postgis:" in cs.string()

    def test_port_embedded_in_string(self):
        cs = self._cs(postgres_port=5433)
        assert ":5433/" in cs.string()

    def test_db_name_at_end_of_string(self):
        cs = self._cs(postgres_db="weatherdb")
        assert cs.string().endswith("/weatherdb")

    def test_reads_user_from_env_when_not_provided(self, monkeypatch):
        monkeypatch.setenv("POSTGRES_USER", "envuser")
        monkeypatch.setenv("POSTGRES_PASSWORD", "envpass")
        monkeypatch.setenv("POSTGRES_DB", "envdb")
        cs = ConnectionString(postgres_host="localhost", postgres_port=5432)
        assert "envuser" in cs.string()
        assert "envdb" in cs.string()


# ---------------------------------------------------------------------------
# PostGISRasterInterface._raster2pgsql_command
# ---------------------------------------------------------------------------

class TestRaster2PgsqlCommand:
    def _interface(self):
        cs = ConnectionString(
            postgres_host="localhost",
            postgres_port=5432,
            postgres_user="u",
            postgres_password="p",
            postgres_db="db",
        )
        iface = PostGISRasterInterface(connection_string=cs)
        # Provide fake paths so the command can be built without binaries on PATH
        iface.raster2pgsql_path = "/usr/bin/raster2pgsql"
        iface.psql_path = "/usr/bin/psql"
        return iface

    def test_command_contains_raster2pgsql_path(self):
        cmd = self._interface()._raster2pgsql_command("/path/to/raster.tif")
        assert "/usr/bin/raster2pgsql" in cmd

    def test_command_contains_psql_path(self):
        cmd = self._interface()._raster2pgsql_command("/path/to/raster.tif")
        assert "/usr/bin/psql" in cmd

    def test_command_contains_raster_path(self):
        cmd = self._interface()._raster2pgsql_command("/vsis3/bucket/key.tif")
        assert "/vsis3/bucket/key.tif" in cmd

    def test_command_contains_target_table(self):
        iface = self._interface()
        cmd = iface._raster2pgsql_command("/path/to/raster.tif")
        assert iface.raster_table in cmd

    def test_command_contains_srid(self):
        iface = self._interface()
        cmd = iface._raster2pgsql_command("/path/to/raster.tif")
        assert str(iface.srid) in cmd

    def test_command_contains_tile_size(self):
        iface = self._interface()
        cmd = iface._raster2pgsql_command("/path/to/raster.tif")
        assert iface.tile_size in cmd

    def test_command_pipes_to_psql(self):
        cmd = self._interface()._raster2pgsql_command("/path/to/raster.tif")
        assert "|" in cmd


# ---------------------------------------------------------------------------
# postgis_output_data_filter
# ---------------------------------------------------------------------------

def _da(values, name):
    return xr.DataArray(values, dims=["x"], name=name, attrs={"units": "test"})


class TestPostgisOutputDataFilter:
    def test_tmp_negative_values_become_nan(self):
        da = _da([273.15, -1.0, 0.0], "TMP")
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])  # valid
        assert np.isnan(result.values[1])       # negative → nan
        assert not np.isnan(result.values[2])   # zero is valid for TMP

    @pytest.mark.parametrize("var", ["TMP", "PRES", "DPT", "TSOIL", "SOILW"])
    def test_negative_filtered_for_physical_vars(self, var):
        da = _da([100.0, -0.001], var)
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])
        assert np.isnan(result.values[1])

    def test_rh_above_100_becomes_nan(self):
        da = _da([50.0, 100.0, 100.1, -1.0], "RH")
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])   # 50 – valid
        assert not np.isnan(result.values[1])   # 100 – on boundary, valid
        assert np.isnan(result.values[2])        # 100.1 – out of range
        assert np.isnan(result.values[3])        # negative – invalid

    def test_wdir_outside_0_360_becomes_nan(self):
        da = _da([0.0, 360.0, 361.0, -1.0], "WDIR")
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])   # 0 – valid
        assert not np.isnan(result.values[1])   # 360 – valid
        assert np.isnan(result.values[2])        # 361 – out of range
        assert np.isnan(result.values[3])        # negative

    @pytest.mark.parametrize("var", ["UGRD", "VGRD", "WSPD"])
    def test_wind_components_zero_becomes_nan(self, var):
        da = _da([5.0, 0.0, -5.0], var)
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])   # non-zero positive
        assert np.isnan(result.values[1])        # zero → nan
        assert not np.isnan(result.values[2])   # non-zero negative

    @pytest.mark.parametrize("var", ["UGRD", "VGRD", "WSPD"])
    def test_wind_components_extreme_values_filtered(self, var):
        da = _da([5.0, 301.0, -301.0], var)
        result = postgis_output_data_filter(da)
        assert not np.isnan(result.values[0])
        assert np.isnan(result.values[1])
        assert np.isnan(result.values[2])

    def test_attrs_are_preserved_after_filter(self):
        original_attrs = {"units": "K", "long_name": "Temperature", "extra": "keep"}
        da = xr.DataArray([273.15], dims=["x"], name="TMP", attrs=original_attrs)
        result = postgis_output_data_filter(da)
        assert result.attrs == original_attrs

    def test_unknown_var_name_passes_through_unchanged(self):
        values = [100.0, -999.0, 0.0]
        da = _da(values, "UNKNOWN_VAR")
        result = postgis_output_data_filter(da)
        np.testing.assert_array_equal(result.values, values)


# ---------------------------------------------------------------------------
# floats_to_da
# ---------------------------------------------------------------------------

class TestFloatsToDa:
    TS = [
        datetime(2024, 6, 1, 12, tzinfo=timezone.utc),
        datetime(2024, 6, 1, 13, tzinfo=timezone.utc),
        datetime(2024, 6, 1, 14, tzinfo=timezone.utc),
    ]
    POINT = CONUSPoint(lat=43.07, lon=-89.40, crs=4326)
    RESULTS = [(273.15,), (274.15,), (275.15,)]

    def test_returns_data_array(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert isinstance(da, xr.DataArray)

    def test_named_after_var(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert da.name == "TMP"

    def test_values_match_results(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        np.testing.assert_array_almost_equal(
            da.values, [r[0] for r in self.RESULTS]
        )

    def test_time_dimension(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert "time" in da.dims
        assert len(da.time) == len(self.TS)

    def test_lat_lon_coords_from_point(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert float(da.coords["lat"]) == pytest.approx(43.07)
        assert float(da.coords["lon"]) == pytest.approx(-89.40)

    def test_attrs_contain_var_metadata(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS, export_epsg=4326)
        assert da.attrs["hrrr_var"] == "TMP"
        assert da.attrs["hrrr_level"] == HRRRVar.TMP.level
        assert da.attrs["units"] == HRRRVar.TMP.units
        assert da.attrs["long_name"] == HRRRVar.TMP.long_name
        assert "epsg:4326" in da.attrs["crs"]

    def test_download_timestamp_attr_present(self):
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert "download_timestamp_utc" in da.attrs

    def test_single_value_result(self):
        da = floats_to_da([(273.0,)], HRRRVar.TMP, self.POINT, [self.TS[0]])
        assert da.shape == (1,)
        assert float(da.values[0]) == pytest.approx(273.0)

    def test_time_coord_is_tz_naive_datetime64(self):
        # tz-aware input must be normalized: xarray stores tz-aware datetimes as
        # object dtype, which cannot be serialized to netCDF.
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert da.time.dtype == np.dtype("datetime64[ns]")

    def test_to_netcdf_serializes(self):
        # Regression: netCDF export 500'd on tz-aware object-dtype time coords.
        da = floats_to_da(self.RESULTS, HRRRVar.TMP, self.POINT, self.TS)
        assert isinstance(da.to_netcdf(), (bytes, bytearray))

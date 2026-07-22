"""
Integration tests for the Weather API HTTP stack.

Exercises routing, auth middleware, request validation, and response formatting
with fetch_data mocked to avoid live PostGIS/S3/Dask services.
"""
import numpy as np
import pytest
import xarray as xr
from unittest.mock import patch, MagicMock

from tests.integration.conftest import (
    VALID_HEADERS,
    VALID_TIMESTAMP,
    VALID_TIMESTAMP_END,
    MADISON_LAT,
    MADISON_LON,
    make_point_da,
    make_spatial_da,
    make_geotiff_da,
    make_real_geotiff_da,
)

FETCH_DATA_PATH = "weather_api.api.engine.fetch_data"

# Shared base params for each endpoint type
POINT_PARAMS = dict(
    var="TMP",
    timestamp=VALID_TIMESTAMP,
    lat=MADISON_LAT,
    lon=MADISON_LON,
)

BBOX_PARAMS = dict(
    var="TMP",
    timestamp=VALID_TIMESTAMP,
    ll_lat=42.0,
    ll_lon=-91.0,
    ur_lat=44.0,
    ur_lon=-87.0,
)

STATE_PARAMS = dict(
    var="TMP",
    timestamp=VALID_TIMESTAMP,
    state="WI",
)


# ---------------------------------------------------------------------------
# TestHealthCheck
# ---------------------------------------------------------------------------

class TestHealthCheck:
    def test_root_returns_200(self, client):
        response = client.get("/")
        assert response.status_code == 200

    def test_root_no_auth_required(self, client):
        response = client.get("/")
        assert response.status_code == 200
        assert "status" in response.json()


# ---------------------------------------------------------------------------
# TestAuthentication
# ---------------------------------------------------------------------------

class TestAuthentication:
    url = "/api/v1/hrrr/point/json/"

    def test_missing_api_key_returns_403(self, client):
        response = client.get(self.url, params=POINT_PARAMS)
        assert response.status_code == 403

    def test_invalid_api_key_returns_403(self, client):
        response = client.get(self.url, params=POINT_PARAMS, headers={"X-API-Key": "wrongpassword"})
        assert response.status_code == 403

    def test_valid_api_key_passes_auth(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_wrong_header_name_returns_403(self, client):
        # Sending key under a completely different header name → no X-API-Key provided
        response = client.get(self.url, params=POINT_PARAMS, headers={"Authorization": VALID_HEADERS["X-API-Key"]})
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# TestPointEndpoint
# ---------------------------------------------------------------------------

class TestPointEndpoint:
    json_url = "/api/v1/hrrr/point/json/"
    netcdf_url = "/api/v1/hrrr/point/netcdf/"

    # -- Validation (no mock needed) --

    def test_missing_lat_returns_422(self, client):
        params = {k: v for k, v in POINT_PARAMS.items() if k != "lat"}
        response = client.get(self.json_url, params=params, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_invalid_var_returns_422(self, client):
        response = client.get(self.json_url, params={**POINT_PARAMS, "var": "NOTAVAR"}, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_lat_outside_conus_returns_422(self, client):
        response = client.get(self.json_url, params={**POINT_PARAMS, "lat": 60.0}, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_lon_outside_conus_returns_422(self, client):
        response = client.get(self.json_url, params={**POINT_PARAMS, "lon": -130.0}, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_timestamp_before_epoch_returns_422(self, client):
        response = client.get(
            self.json_url,
            params={**POINT_PARAMS, "timestamp": "2010-01-01T00:00:00+00:00"},
            headers=VALID_HEADERS,
        )
        assert response.status_code == 422

    def test_invalid_format_returns_422(self, client):
        response = client.get(
            "/api/v1/hrrr/point/csv/",
            params=POINT_PARAMS,
            headers=VALID_HEADERS,
        )
        assert response.status_code in (404, 422)

    # -- Success --

    def test_json_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.json_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_json_response_is_dict(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.json_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert isinstance(response.json(), dict)

    def test_netcdf_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.netcdf_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_netcdf_media_type_is_octet_stream(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.netcdf_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert "octet-stream" in response.headers["content-type"]

    def test_netcdf_has_content_disposition_attachment(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.netcdf_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert "attachment" in response.headers["content-disposition"]

    def test_netcdf_filename_contains_var(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(self.netcdf_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert "TMP" in response.headers["content-disposition"]

    def test_timestamp_range_accepted(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(
                self.json_url,
                params={**POINT_PARAMS, "timestamp_end": VALID_TIMESTAMP_END},
                headers=VALID_HEADERS,
            )
        assert response.status_code == 200

    @pytest.mark.parametrize("var", ["TMP", "PRES", "DPT", "RH", "UGRD", "VGRD", "TSOIL", "SOILW"])
    def test_all_direct_vars_accepted(self, client, var):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(
                self.json_url,
                params={**POINT_PARAMS, "var": var},
                headers=VALID_HEADERS,
            )
        assert response.status_code == 200

    @pytest.mark.parametrize("var", ["WSPD", "WDIR"])
    def test_calculated_vars_accepted(self, client, var):
        with patch(FETCH_DATA_PATH, return_value=make_point_da()):
            response = client.get(
                self.json_url,
                params={**POINT_PARAMS, "var": var},
                headers=VALID_HEADERS,
            )
        assert response.status_code == 200

    def test_all_var_calls_fetch_data_per_var(self, client):
        from weather_api.hrrr.schema import HRRRVar

        non_all_vars = [v for v in HRRRVar if v != HRRRVar.ALL]
        times = np.array(["2024-06-01T12:00", "2024-06-01T13:00", "2024-06-01T14:00"], dtype="datetime64[ns]")

        def make_var_da(v):
            return xr.DataArray(
                data=np.array([1.0, 2.0, 3.0]),
                coords={"time": times},
                dims=["time"],
                name=v.value,
                attrs={"units": "K"},
            )

        side_effects = [make_var_da(v) for v in non_all_vars]

        with patch(FETCH_DATA_PATH, side_effect=side_effects) as mock_fetch:
            response = client.get(
                self.json_url,
                params={**POINT_PARAMS, "var": "ALL"},
                headers=VALID_HEADERS,
            )

        assert mock_fetch.call_count == len(non_all_vars)

    def test_all_var_json_returns_200(self, client):
        from weather_api.hrrr.schema import HRRRVar

        non_all_vars = [v for v in HRRRVar if v != HRRRVar.ALL]
        times = np.array(["2024-06-01T12:00", "2024-06-01T13:00", "2024-06-01T14:00"], dtype="datetime64[ns]")

        side_effects = [
            xr.DataArray(
                data=np.array([1.0, 2.0, 3.0]),
                coords={"time": times},
                dims=["time"],
                name=v.value,
                attrs={"units": "K"},
            )
            for v in non_all_vars
        ]

        with patch(FETCH_DATA_PATH, side_effect=side_effects):
            response = client.get(
                self.json_url,
                params={**POINT_PARAMS, "var": "ALL"},
                headers=VALID_HEADERS,
            )

        assert response.status_code == 200

    def test_none_result_returns_204(self, client):
        with patch(FETCH_DATA_PATH, return_value=None):
            response = client.get(self.json_url, params=POINT_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 204


# ---------------------------------------------------------------------------
# TestBBoxEndpoint
# ---------------------------------------------------------------------------

class TestBBoxEndpoint:
    netcdf_url = "/api/v1/hrrr/boundingbox/netcdf/"
    geotiff_url = "/api/v1/hrrr/boundingbox/geotiff/"

    # -- Validation --

    def test_missing_ll_lat_returns_422(self, client):
        params = {k: v for k, v in BBOX_PARAMS.items() if k != "ll_lat"}
        response = client.get(self.netcdf_url, params=params, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_ll_lon_outside_conus_returns_422(self, client):
        response = client.get(
            self.netcdf_url,
            params={**BBOX_PARAMS, "ll_lon": -130.0},
            headers=VALID_HEADERS,
        )
        assert response.status_code == 422

    def test_json_format_is_invalid_returns_422(self, client):
        response = client.get(
            "/api/v1/hrrr/boundingbox/json/",
            params=BBOX_PARAMS,
            headers=VALID_HEADERS,
        )
        assert response.status_code in (404, 422)

    # -- Success --

    def test_netcdf_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_spatial_da()):
            response = client.get(self.netcdf_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_netcdf_has_content_disposition_attachment(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_spatial_da()):
            response = client.get(self.netcdf_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert "attachment" in response.headers["content-disposition"]

    def test_geotiff_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_geotiff_da()):
            response = client.get(self.geotiff_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_geotiff_media_type_is_octet_stream(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_geotiff_da()):
            response = client.get(self.geotiff_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert "octet-stream" in response.headers["content-type"]

    def test_geotiff_filename_ends_with_tif(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_geotiff_da()):
            response = client.get(self.geotiff_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert response.headers["content-disposition"].endswith('.tif"')

    def test_geotiff_is_real_tiff_end_to_end(self, client):
        # Full endpoint -> engine -> rioxarray path with a real CRS-bearing array.
        with patch(FETCH_DATA_PATH, return_value=make_real_geotiff_da()):
            response = client.get(self.geotiff_url, params=BBOX_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200
        assert response.content[:4] in (b"II*\x00", b"MM\x00*")


# ---------------------------------------------------------------------------
# TestStateEndpoint
# ---------------------------------------------------------------------------

class TestStateEndpoint:
    netcdf_url = "/api/v1/hrrr/state/netcdf/"
    geotiff_url = "/api/v1/hrrr/state/geotiff/"

    # -- Validation --

    def test_invalid_state_returns_422(self, client):
        response = client.get(
            self.netcdf_url,
            params={**STATE_PARAMS, "state": "XX"},
            headers=VALID_HEADERS,
        )
        assert response.status_code == 422

    def test_missing_state_returns_422(self, client):
        params = {k: v for k, v in STATE_PARAMS.items() if k != "state"}
        response = client.get(self.netcdf_url, params=params, headers=VALID_HEADERS)
        assert response.status_code == 422

    def test_alaska_not_accepted_returns_422(self, client):
        response = client.get(
            self.netcdf_url,
            params={**STATE_PARAMS, "state": "AK"},
            headers=VALID_HEADERS,
        )
        assert response.status_code == 422

    def test_hawaii_not_accepted_returns_422(self, client):
        response = client.get(
            self.netcdf_url,
            params={**STATE_PARAMS, "state": "HI"},
            headers=VALID_HEADERS,
        )
        assert response.status_code == 422

    # -- Success --

    def test_netcdf_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_spatial_da()):
            response = client.get(self.netcdf_url, params=STATE_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_geotiff_format_returns_200(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_geotiff_da()):
            response = client.get(self.geotiff_url, params=STATE_PARAMS, headers=VALID_HEADERS)
        assert response.status_code == 200

    def test_response_filename_contains_state(self, client):
        with patch(FETCH_DATA_PATH, return_value=make_geotiff_da()):
            response = client.get(self.geotiff_url, params=STATE_PARAMS, headers=VALID_HEADERS)
        assert "WI" in response.headers["content-disposition"]

    @pytest.mark.parametrize("state", ["CA", "TX", "FL", "NY", "WA"])
    def test_sample_states_accepted(self, client, state):
        with patch(FETCH_DATA_PATH, return_value=make_spatial_da()):
            response = client.get(
                self.netcdf_url,
                params={**STATE_PARAMS, "state": state},
                headers=VALID_HEADERS,
            )
        assert response.status_code == 200

"""Unit tests for weather_api.hrrr.schema — HRRRVar and CONUSState."""
import pytest
from weather_api.hrrr.schema import HRRRVar, CONUSState


class TestHRRRVarLevel:
    @pytest.mark.parametrize("var, expected_level", [
        (HRRRVar.TMP,   "2m_above_ground"),
        (HRRRVar.DPT,   "2m_above_ground"),
        (HRRRVar.RH,    "2m_above_ground"),
        (HRRRVar.PRES,  "surface"),
        (HRRRVar.UGRD,  "10m_above_ground"),
        (HRRRVar.VGRD,  "10m_above_ground"),
        (HRRRVar.WSPD,  "10m_above_ground"),
        (HRRRVar.WDIR,  "10m_above_ground"),
        (HRRRVar.TSOIL, "0.04_0.04m_below_ground"),
        (HRRRVar.SOILW, "0.04_0.04m_below_ground"),
    ])
    def test_level(self, var, expected_level):
        assert var.level == expected_level


class TestHRRRVarUnits:
    @pytest.mark.parametrize("var, expected_units", [
        (HRRRVar.TMP,   "K"),
        (HRRRVar.DPT,   "K"),
        (HRRRVar.TSOIL, "K"),
        (HRRRVar.PRES,  "Pa"),
        (HRRRVar.RH,    "%"),
        (HRRRVar.UGRD,  "m/s"),
        (HRRRVar.VGRD,  "m/s"),
        (HRRRVar.WSPD,  "m/s"),
        (HRRRVar.WDIR,  "degrees"),
        (HRRRVar.SOILW, "fraction"),
    ])
    def test_units(self, var, expected_units):
        assert var.units == expected_units


class TestHRRRVarLongName:
    def test_all_non_all_vars_have_long_name(self):
        for var in HRRRVar:
            if var == HRRRVar.ALL:
                continue
            assert var.long_name is not None
            assert len(var.long_name) > 0


class TestHRRRVarCalculated:
    @pytest.mark.parametrize("var", [HRRRVar.WSPD, HRRRVar.WDIR])
    def test_calculated_vars_are_marked_calculated(self, var):
        assert var.calculated is True

    @pytest.mark.parametrize("var", [
        HRRRVar.TMP, HRRRVar.PRES, HRRRVar.DPT, HRRRVar.RH,
        HRRRVar.UGRD, HRRRVar.VGRD, HRRRVar.TSOIL, HRRRVar.SOILW,
    ])
    def test_direct_vars_are_not_calculated(self, var):
        assert var.calculated is False

    def test_wspd_depends_on_ugrd_and_vgrd(self):
        deps = HRRRVar.WSPD.dependent_vars
        assert HRRRVar.UGRD in deps
        assert HRRRVar.VGRD in deps

    def test_wdir_depends_on_ugrd_and_vgrd(self):
        deps = HRRRVar.WDIR.dependent_vars
        assert HRRRVar.UGRD in deps
        assert HRRRVar.VGRD in deps

    def test_direct_var_dependent_vars_returns_self(self):
        # Non-calculated vars return [self.value], not empty
        deps = HRRRVar.TMP.dependent_vars
        assert len(deps) == 1


class TestHRRRVarS3Root:
    @pytest.mark.parametrize("var", [HRRRVar.TSOIL, HRRRVar.SOILW])
    def test_soil_vars_use_prs_bucket(self, var):
        assert "prs" in var.s3_root
        assert "sfc" not in var.s3_root

    @pytest.mark.parametrize("var", [
        HRRRVar.TMP, HRRRVar.PRES, HRRRVar.DPT, HRRRVar.RH,
        HRRRVar.UGRD, HRRRVar.VGRD,
    ])
    def test_surface_vars_use_sfc_bucket(self, var):
        assert "sfc" in var.s3_root
        assert "prs" not in var.s3_root

    def test_s3_root_starts_with_s3_scheme(self):
        for var in HRRRVar:
            if var == HRRRVar.ALL:
                continue
            assert var.s3_root.startswith("s3://")


class TestHRRRVarEnum:
    def test_all_members_are_str_enum(self):
        for var in HRRRVar:
            assert isinstance(var, str)

    def test_construction_from_string(self):
        assert HRRRVar("TMP") == HRRRVar.TMP
        assert HRRRVar("ALL") == HRRRVar.ALL

    def test_invalid_var_raises(self):
        with pytest.raises(ValueError):
            HRRRVar("INVALID")


class TestCONUSState:
    def test_valid_state_construction(self):
        assert CONUSState("WI") == CONUSState.WI

    def test_invalid_state_raises(self):
        with pytest.raises(ValueError):
            CONUSState("XX")

    def test_all_states_are_two_letter_codes(self):
        for state in CONUSState:
            assert len(state.value) == 2

    def test_conus_excludes_non_contiguous(self):
        """Alaska and Hawaii should not be present."""
        state_values = {s.value for s in CONUSState}
        assert "AK" not in state_values
        assert "HI" not in state_values

    def test_expected_state_count(self):
        assert len(CONUSState) == 48

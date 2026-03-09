import pytest
from weather_api.hrrr.schema import CONUSState, HRRRVar


def test_CONUSState_error_on_invalid_state():
    with pytest.raises(ValueError):
        CONUSState("XX")


def test_hrrr_variable_correct_level():
    hv = HRRRVar("TMP")
    assert hv.level == "2m_above_ground"

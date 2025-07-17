import pytest
import numpy as np

from weather_api.hrrr.calculated import (
    wind_direction,
    wind_speed,
    wind_direction_from_ds,
    wind_speed_from_ds, 
)

@pytest.mark.parametrize("u, v, expected_direction",
    [
        (0.0, 1.0, 180.0),   # Pure vertical
        (0.0, -1.0, 0.0),    # Pure vertical, negative
        (1.0, 0.0, 270.0),   # Pure horizontal
        (-1.0, 0.0, 90.0),   # Pure horizontal, negative
        
        (1.0, 1.0, 225.0),   # Diagonal
        (-1.0, 1.0, 135.0),  # vectors pointing to the left and up, wind from SE
        (-1.0, -1.0, 45.0),  # Diagonal, negative
        (1.0, -1.0, 315.0),  # vectors pointing to the right and down, wind from NW
        
        (10.0, 10.0, 225.0), # Diagonal scale invariant
        (-10.0, -10.0, 45.0), # Diagonal, negative scale invariant
    ]
)
def test_wind_direction(u, v, expected_direction):
    result = wind_direction(u=u, v=v)
    assert result == expected_direction, f"Expected {expected_direction}, got {result}"


@pytest.mark.parametrize("u, v, expected_direction",
    [
        (0.0, 0.0, np.nan),     # No wind
    ]
)
def test_wind_direction_nan(u, v, expected_direction):
    result = wind_direction(u=u, v=v)
    assert np.isnan(result), "Expected NaN for no wind condition"



@pytest.mark.parametrize("u, v, expected_speed",
    [
        (3.0, 4.0, 5.0),  # Pythagorean triple
        (0.0, 5.0, 5.0),  # Pure vertical
        (5.0, 0.0, 5.0),  # Pure horizontal
        (0.0, 0.0, 0.0),  # No wind
        (1.0, 1.0, pytest.approx(1.41421356237)),  # Diagonal
    ]
)
def test_wind_speed(u, v, expected_speed):
    result = wind_speed(u, v)
    assert result == expected_speed, f"Expected {expected_speed}, got {result}"

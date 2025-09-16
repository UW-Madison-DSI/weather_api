import pytest
import cartopy.crs as ccrs
from weather_api.hrrr.projection import Projector
from weather_api.hrrr.schema import Point, BoundingBox
from weather_api.config import load_config


@pytest.mark.parametrize(
    "shape", [
        Point(
            43.0731, -89.4012,
        ),
        Point(
            38.0, -104.0, 
            crs=ccrs.PlateCarree().proj4_init
        ),
        BoundingBox(
            Point(38.0, -104.0), 
            Point(39.0, -103.0), 
            crs=ccrs.PlateCarree().proj4_init
        ),
    ]
)
def test_projector_operations_reversible_for_points_and_bboxes(shape: Point | BoundingBox):
    """
    Test that the projector operations are reversible.
    instantiate two projectors with target and source CRS set to each other's
    """
    config = load_config()
    forward_projector = Projector(
        hrrr_proj_params_json_path=config.hrrr_proj_params_json_path,
        hrrr_proj_params_url=config.hrrr_proj_params_url
    )
    reverse_projector = Projector(
        source_crs=forward_projector.target_crs, 
        target_crs=forward_projector.source_crs,
    )
    projected = forward_projector.project(shape)
    reverted = reverse_projector.project(projected)

    assert reverted.with_precision(5) == shape.with_precision(5), f"Reverted shape {reverted.with_precision(5)} does not match original shape {shape.with_precision(5)}"

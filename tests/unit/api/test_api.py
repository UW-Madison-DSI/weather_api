import pytest
from weather_api.hrrr.projection import Projector
from weather_api.hrrr.schema import Point, BoundingBox


@pytest.mark.parametrize(
    "shape", [
        Point(38.0, -104.0), 
        BoundingBox(Point(38.0, -104.0), Point(39.0, -103.0))
    ]
)
def test_projector_operations_reversible_for_points_and_bboxes(shape: Point | BoundingBox):
    """
    Test that the projector operations are reversible.
    instantiate two projectors with target and source CRS set to each other's
    """
    forward_projector = Projector()
    reverse_projector = Projector(
        source_crs=forward_projector.target_crs, 
        target_crs=forward_projector.source_crs
    )
    projected = forward_projector.project(shape)
    reverted = reverse_projector.project(projected)

    assert reverted.with_precision(5) == shape.with_precision(5), f"Reverted shape {reverted.with_precision(5)} does not match original shape {shape.with_precision(5)}"

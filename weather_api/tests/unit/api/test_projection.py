import cartopy.crs as ccrs

from weather_api.hrrr.projection import Projector, HRRRProjection, BoundingBox, Point
from weather_api.config import load_config


def test_projector_point():
    config = load_config()
    p = Projector(
        source_crs=ccrs.PlateCarree(),
        target_crs=HRRRProjection(
            hrrr_proj_params_json_path=config.hrrr_proj_params_json_path,
            hrrr_proj_params_url=config.hrrr_proj_params_url
        ).cartopy_lcc(),
    )
    reverse_projector = Projector(
        source_crs=p.target_crs,
        target_crs=p.source_crs,
    )
    starting_point = Point(38.0, -104.0)
    starting_point_in_hrrr = p.project(starting_point)
    return_to_starting_point = reverse_projector.project(starting_point_in_hrrr)
    assert return_to_starting_point.with_precision(4) == starting_point.with_precision(4)


def test_projector_bounding_box():
    config = load_config()
    p = Projector(
        source_crs=ccrs.PlateCarree(),
        target_crs=HRRRProjection(
            hrrr_proj_params_json_path=config.hrrr_proj_params_json_path,
            hrrr_proj_params_url=config.hrrr_proj_params_url
        ).cartopy_lcc()
    )
    reverse_projector = Projector(
        source_crs=p.target_crs,
        target_crs=p.source_crs,
    )
    starting_bbox = BoundingBox(
        bottom_left=Point(38.0, -104.0),
        top_right=Point(39.0, -103.0)
    )
    starting_bbox_in_hrrr = p.project(starting_bbox)
    return_to_starting_bbox = reverse_projector.project(starting_bbox_in_hrrr)
    assert return_to_starting_bbox.with_precision(4) == starting_bbox.with_precision(4)

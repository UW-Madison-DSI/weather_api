import cartopy.crs as ccrs

from weather_api.api.projection import Projector, HRRRProjection, BoundingBox, Point


def test_projector_point():
    p = Projector(
        source_crs=ccrs.PlateCarree(),
        target_crs=HRRRProjection().cartopy_lcc()
    )
    reverse_projector = Projector(
        source_crs=HRRRProjection().cartopy_lcc(),
        target_crs=ccrs.PlateCarree()
    )
    starting_point = Point(38.0, -104.0)
    starting_point_in_hrrr = p.project(starting_point)
    return_to_starting_point = reverse_projector.project(starting_point_in_hrrr)
    assert return_to_starting_point.with_precision(4) == starting_point.with_precision(4)


def test_projector_bounding_box():
    p = Projector(
        source_crs=ccrs.PlateCarree(),
        target_crs=HRRRProjection().cartopy_lcc()
    )
    reverse_projector = Projector(
        source_crs=HRRRProjection().cartopy_lcc(),
        target_crs=ccrs.PlateCarree()
    )
    starting_bbox = BoundingBox(
        bottom_left=Point(38.0, -104.0),
        top_right=Point(39.0, -103.0)
    )
    starting_bbox_in_hrrr = p.project(starting_bbox)
    return_to_starting_bbox = reverse_projector.project(starting_bbox_in_hrrr)
    assert return_to_starting_bbox.with_precision(4) == starting_bbox.with_precision(4)

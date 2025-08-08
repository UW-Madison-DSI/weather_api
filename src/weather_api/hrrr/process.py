import salem
import numpy as np
import xarray as xr
from copy import copy
import cartopy.crs as ccrs
import geopandas as gpd
from pathlib import Path

from weather_api.hrrr.schema import Point, BoundingBox, HRRRVar, CONUSState
from weather_api.hrrr.data import get_state_shape
from weather_api.hrrr.projection import Projector


def epsg4326_grid_ds_from_bbox(bbox: BoundingBox, var: HRRRVar, grid_resolution: float = 0.05) -> xr.Dataset:
    if bbox.crs != ccrs.PlateCarree().proj4_init:
        raise ValueError("bbox must be in EPSG:4326 projection.")
    extent = bbox.extent
    y_dim = np.arange(
        extent["ymin"], 
        extent["ymax"], 
        grid_resolution
    )
    x_dim = np.arange(
        extent["xmin"], 
        extent["xmax"], 
        grid_resolution
    )
    empty_grid = np.zeros(
        [y_dim.shape[0], x_dim.shape[0]],
        dtype=np.float32
    )
    return xr.Dataset(
        data_vars={
            str(var): (("latitude", "longitude"), empty_grid)
        },
        coords={
            "latitude": (("latitude",), y_dim[::-1]),
            "longitude": (("longitude",), x_dim),
        },
        attrs={
            "pyproj_srs": "+proj=longlat +datum=WGS84 +no_defs",
        }
    )


class Subsetter:
    def __init__(
            self, ds: xr.Dataset, projector: Projector | None = None, 
            hrrr_proj_params_json_path: Path | None = None, 
            hrrr_proj_params_url: str | None = None,
        ):
        """
        Subset the dataset to the specified bounding box. NB projector target_crs must be set to
        the same projection as the dataset ds.
        :param ds: xarray Dataset to subset.
        :param projector: optional Projector object to project coordinates. If not supplied default options Projector is used.
        """
        self.ds = ds
        if not projector:
            projector = Projector(
                hrrr_proj_params_json_path=hrrr_proj_params_json_path, 
                hrrr_proj_params_url=hrrr_proj_params_url
            )
        self.projector = projector
        print(f"loaded crs: {self.ds.rio.crs=}")
        if not self.ds.rio.crs:
            self.ds.rio.write_crs(self.projector.target_crs.proj4_init, inplace=True)
            print(f"wrote crs: {self.ds.rio.crs=}")
        self.original_shape: Point | BoundingBox | gpd.GeoDataFrame = None
        self.projected_shape: Point | BoundingBox | gpd.GeoDataFrame = None

    def subset(self, var: HRRRVar | str, shape: Point | BoundingBox | CONUSState, 
               state_shapefile_path: Path | None = None, state_boundaries_url: str | None = None) -> xr.DataArray:
        """
        Subset the dataset to the specified bounding box. Return data reprojected.
        if bbox is not in the same projection as the dataset ds, it will be assumed to be in EPSG:3436 and projected to ds projection.
        :param bbox: BoundingBox object specifying the area to subset.
        :return: Subsetted xarray Dataset.
        """
        if isinstance(var, HRRRVar):
            var = var.value

        self.original_shape = copy(shape)
        match shape:
            case Point():
                da = self.point(point=shape, var=var)
            case BoundingBox():
                da = self.bbox(bbox=shape, var=var)
            case CONUSState():
                da = self.state(state=shape, var=var, 
                                state_shapefile_path=state_shapefile_path, 
                                state_boundaries_url=state_boundaries_url)
            case _:
                raise TypeError("shape is unsupported object type. Must be Point, BoundingBox, or GeoDataFrame.")
        
        return da
    
    def point(self, point: Point, var: str) -> xr.DataArray:
        """
        Subset the dataset to the specified point. Return data reprojected.
        :param point: Point object specifying the area to subset.
        :return: Subsetted xarray Dataset.
        """
        if point.crs != self.projector.target_crs.proj4_init:
            self.projected_shape = self.projector.project(point)
        
        da_subset = self.ds[var].sel(self.projected_shape.xr_sel(), method="nearest")
        da_subset["projection_x_coordinate"] = self.original_shape.lon.value
        da_subset["projection_y_coordinate"] = self.original_shape.lat.value
        return da_subset

    def bbox(self, bbox: BoundingBox, var: str) -> xr.DataArray:
        """
        Subset the dataset to the specified bounding box. Return data reprojected.
        :param bbox: BoundingBox object specifying the area to subset.
        :return: Subsetted xarray Dataset.
        """
        # if bbox is in the same projection as the target projection, use as is. default: HRRR projection
        # check if bbox is in source projection (default EPSG:4326) (or no crs - assume source projection (default: EPSG:4326)
        # if in source projection or not defined - project to target projection projection
        # if bbox.crs is defined, but not matching source or target, raise ValueError
        if bbox.crs != self.projector.target_crs.proj4_init:
            if not bbox.crs or bbox.crs == self.projector.source_crs.proj4_init:
                bbox = self.projector.project(bbox)
            else:
                raise ValueError(
                    f"bbox must be in the same projection as the dataset ds. Expected {self.projector.target_crs.proj4_init}, got {bbox.crs}."
                )
        
        # subset the data to the bounding box in target projection
        da_subset = self.ds[var].sel(bbox.xr_sel())
        
        # reproject selected data back to source projection
        da_subset = da_subset.rio.reproject(
            self.projector.source_crs.proj4_init
        ).rename(
            {
                'x': 'longitude',
                'y': 'latitude',
            }
        )
        da_subset.latitude.attrs["long_name"] = "latitude"
        da_subset.latitude.attrs["units"] = "degrees"
        da_subset.longitude.attrs["long_name"] = "longitude"
        da_subset.longitude.attrs["units"] = "degrees"
        return da_subset
    
    def state(self, state: CONUSState, var: str, 
              state_shapefile_path: Path | None = None, state_boundaries_url: str | None = None
        ) -> xr.DataArray:
        """
        Subset the dataset to the specified state shape. Return data reprojected.
        :param state: USState object specifying the area to subset.
        :return: Subsetted xarray Dataset.
        """
        self.ds.attrs["pyproj_srs"] = self.projector.target_crs.proj4_init
        self.ds = self.ds.rename(
            {
                'projection_x_coordinate': 'x',
                'projection_y_coordinate': 'y',
            }
        )
        ds_buffer = self.ds.to_netcdf()
        salem_ds = salem.open_xr_dataset(ds_buffer)
        state_shapefile_path = get_state_shape(
            state, 
            path_only=True, 
            shapefile_path=state_shapefile_path, 
            state_boundaries_url=state_boundaries_url,
        )
        shdf = salem.read_shapefile(state_shapefile_path)
        sub_ds = salem_ds.salem.subset(shape=shdf, margin=2)
        sub_roi_ds = sub_ds[var].salem.roi(shape=shdf) # just the shape file data in HRRR proj
        epsg4326_grid_ds_buffer = epsg4326_grid_ds_from_bbox(
            bbox=BoundingBox.from_total_bounds(
                shdf.total_bounds,
                crs=self.projector.source_crs.proj4_init
            ),
            var=var,
            grid_resolution=0.01
        ).to_netcdf()
        epsg4326_grid_ds = salem.open_xr_dataset(epsg4326_grid_ds_buffer)
        epsg4326_sub_roi_ds = epsg4326_grid_ds.salem.transform(sub_roi_ds)
        return epsg4326_sub_roi_ds
    
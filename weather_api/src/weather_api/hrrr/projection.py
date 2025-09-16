import pyproj
import pandas as pd
from pathlib import Path
import cartopy.crs as ccrs
import geopandas as gpd
from shapely.ops import transform
import logging

from weather_api.hrrr.schema import Latitude, Longitude, Point, BoundingBox, CONUSState
from weather_api.hrrr.data import get_state_shape


logger = logging.getLogger(__name__)


def get_hrrr_proj_params(
        hrrr_proj_params_json_path: Path | None = None, 
        hrrr_proj_params_url: str | None = None,
        clobber: bool = False,
    ) -> pd.DataFrame:
    """
    Load HRRR projection params from disk, unless param json file doesn't exist then Get HRRR 
    projection parameters from the specified URL, or default URL if no URL specified.
    
    Parameters
    ----------
    hrrr_proj_params_json : Path, optional
        Path to the HRRR projection parameters JSON file. If None, defaults to a predefined path.
    hrrr_proj_params_url : str, optional
        URL to the HRRR projection parameters JSON file. If None, defaults to a predefined URL.
    clobber : bool, optional
        If True, overwrite the existing JSON file. Defaults to False.
    
    Returns
    -------
    pd.DataFrame
        DataFrame containing the HRRR projection parameters.
    """
    
    hrrr_proj_params_json_path = (hrrr_proj_params_json_path if hrrr_proj_params_json_path else Path("./")) / "HRRR_projparams.json"
    hrrr_proj_params_url = hrrr_proj_params_url if hrrr_proj_params_url else "https://hrrrzarr.s3.amazonaws.com/grid/projparams.json"

    if not hrrr_proj_params_json_path.exists() or clobber:   
        hrrr_proj_params_df = pd.read_json(str(hrrr_proj_params_url),  orient='index')
        hrrr_proj_params_json_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            hrrr_proj_params_df.to_json(hrrr_proj_params_json_path)
        except Exception as e:
            logger.warning(f"Failed to save HRRR projection parameters to {hrrr_proj_params_json_path}: {e}")    
    else:
        hrrr_proj_params_df = pd.read_json(hrrr_proj_params_json_path, orient='index').T
    return hrrr_proj_params_df


class HRRRProjection:
    def __init__(self, hrrr_proj_params_json_path: Path | None = None, hrrr_proj_params_url: str | None = None):
        """
        Get HRRR Projection details
        :param hrrr_proj_params_url: str, optional
            URL to the HRRR projection parameters JSON file. If None, defaults to a predefined URL.
        """
        self.hrrr_proj: pd.DataFrame = get_hrrr_proj_params(
            hrrr_proj_params_json_path=hrrr_proj_params_json_path,
            hrrr_proj_params_url=hrrr_proj_params_url
        )
        self.lat_0 = self.hrrr_proj.loc['lat_0'].astype("float32").squeeze()
        self.lat_1 = self.hrrr_proj.loc['lat_1'].astype("float32").squeeze()
        self.lat_2 = self.hrrr_proj.loc['lat_2'].astype("float32").squeeze()
        self.lon_0 = self.hrrr_proj.loc['lon_0'].astype("float32").squeeze()
        self.a = self.hrrr_proj.loc['a'].astype("float32").squeeze()
        self.b = self.hrrr_proj.loc['b'].astype("float32").squeeze()
    
    def proj4_lcc(self) -> str:
        return (
            f"+proj=lcc +lat_1={self.lat_1} +lat_2={self.lat_2} "
            f"+lat_0={self.lat_0} +lon_0={self.lon_0} "
            f"+x_0=0 +y_0=0 +a={self.a} +b={self.b} "
            "+units=m +no_defs"
        )
    
    def cartopy_lcc(self) -> ccrs.LambertConformal:
        return ccrs.LambertConformal(
            central_longitude=self.lon_0,
            central_latitude=self.lat_0,
            standard_parallels=(self.lat_1, self.lat_2),
            globe=ccrs.Globe(
                semimajor_axis=self.a, 
                semiminor_axis=self.b
            ),
        )



class Projector:
    def __init__(self, 
            source_crs: ccrs.Projection | None = None, 
            target_crs: ccrs.Projection | None = None,
            hrrr_proj_params_json_path: Path | None = None,
            hrrr_proj_params_url: str | None = None,
        ):
        """
        Project coordinates from source projection to target projection for point, bounding box, and state shapes.
        :param source_crs: Source coordinate reference system (default is PlateCarree). EPSG:4326
        :param target_crs: Target coordinate reference system (default is HRRR projection).
        """
        if not source_crs:
            self.source_crs = ccrs.PlateCarree()  # default WGS84
        else:
            self.source_crs = source_crs
        if not target_crs:
            self.target_crs = HRRRProjection(
                hrrr_proj_params_json_path=hrrr_proj_params_json_path, 
                hrrr_proj_params_url=hrrr_proj_params_url
            ).cartopy_lcc()
        else: 
            self.target_crs = target_crs
    
    def project(self, object: Point | BoundingBox | CONUSState) -> Point | BoundingBox | gpd.GeoDataFrame:
        """
        Project coordinates from source projection to target projection.
        :param object: Point, BoundingBox, or USState object to project.
        :return: Projected coordinates or GeoDataFrame.
        """
        match object:
            case Point():
                return self.point(object)
            case BoundingBox():
                return self.bbox(object)
            case CONUSState():
                return self.state_bbox(object)
            case _:
                raise TypeError("Unsupported object type. Must be Point, BoundingBox, or USState.")
        
    def point(self, point: Point) -> Point:
        x, y = self.target_crs.transform_point(
            x=point.lon.value, 
            y=point.lat.value, 
            src_crs=self.source_crs
        )
        return Point(lat=Latitude(y), lon=Longitude(x), crs=self.target_crs.proj4_init)
    
    def bbox(self, bbox: BoundingBox) -> tuple[float, float, float, float]:
        bl = self.point(bbox.bottom_left)
        tr = self.point(bbox.top_right)
        return BoundingBox(bl, tr, crs=self.target_crs.proj4_init)
    
    def state(self, state: CONUSState) -> gpd.GeoDataFrame:
        """
        Get the state shape extent in target CRS (default HRRR) from the US states shapefile.
        """
        state_shape = get_state_shape(state)
        my_transformer = pyproj.Transformer.from_proj(
            proj_from=pyproj.Proj(projparams=ccrs.PlateCarree().proj4_init),  # shape files in EPSG:4326
            proj_to=pyproj.Proj(projparams=self.target_crs.proj4_init), 
        )
        state_shape["geometry"] = state_shape["geometry"].apply(
            lambda geom: transform(my_transformer.transform, geom)
        )
        return state_shape.reset_index(drop=True)
    
    def state_bbox(self, state: CONUSState) -> BoundingBox:
        """
        Get the state shape extent in target CRS (default HRRR) from the US states shapefile.
        """
        state_shape = self.state(state)
        minx, miny, maxx, maxy = state_shape.total_bounds
        return BoundingBox(
            bottom_left=Point(Latitude(miny), Longitude(minx)),
            top_right=Point(Latitude(maxy), Longitude(maxx)),
            crs=self.target_crs.proj4_init
        )

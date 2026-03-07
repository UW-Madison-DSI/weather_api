from datetime import datetime
from weather_api.hrrr.schema import HRRRVar
from weather_api.api.schema import CONUSPoint, CONUSBoundingBox, CONUSState


def point_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSPoint,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    Build PostGIS SQL query to fetch point data from public.conus_raster_catalog 
    The query will return a series of floats (in tuples)
    i.e. 
        cur.execute(sql)
        results: list[tuple[float]] = cur.fetchall()
    """
    point_x = shape.lon
    point_y = shape.lat
    input_projection_epsg = shape.crs


    # use SELECT DISTINCT ON (r.timepoint) to manage tiling - only use one tile if multiple returned.
    sql = f"""    
    WITH transformed_point AS (
        SELECT ST_Transform(
            ST_SetSRID(ST_MakePoint({point_x}, {point_y}), {input_projection_epsg}),
            {hrrr_srid}
        ) AS geom
    )
    SELECT DISTINCT ON (r.timepoint)
        ST_Value(r.rast, tp.geom) AS pixel_value
    FROM public.conus_raster_catalog r
    JOIN transformed_point tp
        ON ST_Intersects(r.rast, tp.geom)
    WHERE r.data_var = '{var.value}'
      AND r.timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
      AND ST_Value(r.rast, tp.geom) IS NOT NULL
    ORDER BY r.timepoint, r.created_at DESC;
    """
    return sql


def bbox_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSBoundingBox,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    build query to fetch bbox from public.conus_raster_catalog query will return geotiff bytes
    e.g.
        cur.execute(sql)
        geotiff_bytes = cur.fetchone()[0]
    """
    bbox_ll_x: float = shape.ll_lon
    bbox_ll_y: float = shape.ll_lat
    bbox_ur_x: float = shape.ur_lon
    bbox_ur_y: float = shape.ur_lat
    bbox_coords_epsg: int = shape.crs
    sql = f"""SELECT ST_AsGDALRaster(
        ST_Transform(
            ST_Clip(
                rast,
                ST_Transform(
                    ST_MakeEnvelope({bbox_ll_x}, {bbox_ll_y}, {bbox_ur_x}, {bbox_ur_y}, {bbox_coords_epsg}),
                    {hrrr_srid}
                )
            ),
            {export_epsg}
        ),
        'GTiff'
    ) AS loid
    FROM public.conus_raster_catalog
    WHERE 
    data_var = '{var.value}'
    AND timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
    AND ST_Intersects(
        rast,
        ST_Transform(
            ST_MakeEnvelope({bbox_ll_x}, {bbox_ll_y}, {bbox_ur_x}, {bbox_ur_y}, {bbox_coords_epsg}),
            {hrrr_srid}
        )
    );
    """
    return sql


def state_query(
    var: HRRRVar,
    start_timestamp: datetime,
    end_timestamp: datetime,
    shape: CONUSState,
    export_epsg: int = 4326, 
    hrrr_srid: int = 990099
) -> str:
    """
    Build PostGIS SQL query to return state data from public.conus_raster_catalog 
    query will return geotiff bytes
    e.g.
        cur.execute(sql)
        geotiff_bytes = cur.fetchone()[0]
    """
    sql = f"""
        SELECT
            ST_AsGDALRaster(
                ST_Transform(
                    ST_Union(
                        ST_Clip(r.rast, g.geom, true)
                    ),
                    {export_epsg}
                ),
                'GTiff',
                ARRAY[
                    'COMPRESS=LZW',
                    'TILED=YES'
                ]
            ) AS geotiff
        FROM public.conus_raster_catalog r
        JOIN (
            SELECT geom
            FROM cb_2018_us_state_500k
            WHERE stusps = '{shape.value}'
        ) g
        ON ST_Intersects(r.rast, g.geom)
        WHERE
            r.timepoint BETWEEN '{start_timestamp.isoformat()}' AND '{end_timestamp.isoformat()}'
            AND r.data_var = '{var.value}'
        GROUP BY r.timepoint;
    """
    return sql

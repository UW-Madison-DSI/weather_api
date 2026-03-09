from psycopg import sql


# use SELECT DISTINCT ON (r.timepoint) to manage tiling - only use one tile if multiple returned.
# query will return tuple of floats - one result per timepoint
point_query = sql.SQL("""    
    WITH transformed_point AS (
        SELECT ST_Transform(
            ST_SetSRID(ST_MakePoint(%(point_x)s, %(point_y)s), %(input_projection_epsg)s),
            %(hrrr_srid)s
        ) AS geom
    )
    SELECT DISTINCT ON (r.timepoint)
        ST_Value(r.rast, tp.geom) AS pixel_value
    FROM public.conus_raster_catalog r
    JOIN transformed_point tp
        ON ST_Intersects(r.rast, tp.geom)
    WHERE r.data_var = %(hrrr_var)s
        AND r.timepoint BETWEEN %(start_timestamp)s AND %(end_timestamp)s
        AND ST_Value(r.rast, tp.geom) IS NOT NULL
    ORDER BY r.timepoint, r.created_at DESC;
""")


# """
# build query to fetch bbox from public.conus_raster_catalog query will return geotiff bytes
# one result per timepoint
# e.g.
#     cur.execute(sql)
#     geotiff_bytes = cur.fetchone()[0]
# """
bbox_query = sql.SQL("""
    SELECT ST_AsGDALRaster(
        ST_Transform(
            ST_Union(
                ST_Clip(
                    rast,
                    ST_Transform(
                        ST_MakeEnvelope(%(bbox_ll_x)s, %(bbox_ll_y)s, %(bbox_ur_x)s, %(bbox_ur_y)s, %(bbox_coords_epsg)s),
                        %(hrrr_srid)s
                    )
                )
            ),
            %(export_epsg)s
        ),
        'GTiff'
    ) AS loid
    FROM public.conus_raster_catalog
    WHERE 
        data_var = %(hrrr_var)s
        AND timepoint BETWEEN %(start_timestamp)s AND %(end_timestamp)s
        AND ST_Intersects(
            rast,
            ST_Transform(
                ST_MakeEnvelope(%(bbox_ll_x)s, %(bbox_ll_y)s, %(bbox_ur_x)s, %(bbox_ur_y)s, %(bbox_coords_epsg)s),
                %(hrrr_srid)s
            )
        )
    GROUP BY timepoint;
""")


# """
# Build PostGIS SQL query to return state data from public.conus_raster_catalog 
# one result per timepoint
# query will return geotiff bytes
# e.g.
#     cur.execute(sql)
#     geotiff_bytes = cur.fetchone()[0]
# """
state_query = sql.SQL("""
    SELECT
        ST_AsGDALRaster(
            ST_Transform(
                ST_Union(
                    ST_Clip(r.rast, g.geom, true)
                ),
                %(export_epsg)s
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
        WHERE stusps = %(state)s
    ) g
    ON ST_Intersects(r.rast, g.geom)
    WHERE
        r.timepoint BETWEEN %(start_timestamp)s AND %(end_timestamp)s
        AND r.data_var = %(hrrr_var)s
    GROUP BY r.timepoint;
""")

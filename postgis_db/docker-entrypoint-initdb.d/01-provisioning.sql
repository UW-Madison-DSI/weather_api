\getenv postgres_db POSTGRES_DB

-- ensure postgis extension loaded
CREATE EXTENSION postgis;

-- enable rasters
CREATE EXTENSION postgis_raster;

-- enable out db rasters
ALTER DATABASE :postgres_db SET postgis.enable_outdb_rasters = true;
ALTER DATABASE :postgres_db SET postgis.gdal_enabled_drivers TO 'ENABLE_ALL';

-- config HRRR projection
INSERT INTO spatial_ref_sys (srid, auth_name, auth_srid, proj4text, srtext) 
VALUES (
    990099
    , 'NOAA'
    , 990099
    , '+proj=lcc +lat_1=38.5 +lat_2=38.5 +lat_0=38.5 +lon_0=262.5 +x_0=0 +y_0=0 +a=6371229.0 +b=6371229.0 +units=m +no_defs'
    , 'PROJCS["unknown",GEOGCS["unknown",DATUM["unknown",SPHEROID["unknown",6371229,0]],PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]]],PROJECTION["Lambert_Conformal_Conic_2SP"],PARAMETER["latitude_of_origin",38.5],PARAMETER["central_meridian",262.5],PARAMETER["standard_parallel_1",38.5],PARAMETER["standard_parallel_2",38.5],PARAMETER["false_easting",0],PARAMETER["false_northing",0],UNIT["metre",1,AUTHORITY["EPSG","9001"]],AXIS["Easting",EAST],AXIS["Northing",NORTH]]'
)
ON CONFLICT (srid) DO NOTHING;


-- define raster catalog table
CREATE TABLE conus_raster_catalog (
    id SERIAL PRIMARY KEY,
    rast raster,
    timepoint timestamptz,
    data_var TEXT, -- e.g., 'TMP', 'RH', 'WDIR'
    source_file TEXT,
    storage_type TEXT NOT NULL DEFAULT 'out_db', -- 'in_db' or 'out_db'
    created_at timestamptz DEFAULT now(), -- Automatically set on INSERT
    CONSTRAINT enforce_srid CHECK (ST_SRID(rast) = 990099)
);

CREATE INDEX idx_raster_geom ON conus_raster_catalog USING GIST (ST_ConvexHull(rast));
CREATE INDEX idx_raster_time ON conus_raster_catalog (timepoint);
CREATE INDEX idx_raster_type ON conus_raster_catalog (data_var);
CREATE INDEX idx_raster_var_time ON conus_raster_catalog (data_var, timepoint);
CREATE INDEX idx_raster_storage_time ON conus_raster_catalog (storage_type, timepoint);

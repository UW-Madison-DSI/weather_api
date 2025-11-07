ALTER TABLE cb_2018_us_state_500k
  ALTER COLUMN geom TYPE geometry(MultiPolygon, 990099) 
  USING ST_Transform(geom, 990099);

#!/bin/bash
set -e

# Wait for the database to be fully ready
until psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c '\q'; do
  >&2 echo "Postgres is unavailable - waiting for it..."
  sleep 1
done
>&2 echo "Postgres is up and running!"

SHAPEFILE_DIR="/tmp/cb_2018_us_state_500k/" 
SHAPEFILE_BASE="cb_2018_us_state_500k"
TABLE_NAME="cb_2018_us_state_500k"
echo "downloading shapefile $SHAPEFILE_URL"
mkdir -p "$SHAPEFILE_DIR"
curl -o "$SHAPEFILE_DIR/${SHAPEFILE_BASE}.zip" "$SHAPEFILE_URL"
unzip "$SHAPEFILE_DIR/${SHAPEFILE_BASE}.zip" -d "$SHAPEFILE_DIR"
echo "shapefile downloaded."

echo "Loading shapefile into the database..."
shp2pgsql -s 4269 -I -D "$SHAPEFILE_DIR/${SHAPEFILE_BASE}.zip" "$TABLE_NAME" | psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"
echo "Shapefile loaded successfully!"

echo "Removing downloaded files..."
rm -rf "$SHAPEFILE_DIR"
echo "Downloaded files removed."

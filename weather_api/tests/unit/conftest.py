import os
from pathlib import Path

# Set before any module is imported so the module-level EPSG_BOUNDS singleton in
# weather_api.api.schema (which is transitively imported by hrrr.data) initialises correctly.
os.environ.setdefault(
    "EPSG_DEFINITIONS_CSV_PATH",
    str(Path(__file__).parent.parent.parent / "data" / "conus_epsg_bounds_list.csv"),
)

import os
from pathlib import Path

# Must be set before weather_api.api.schema is imported, because EPSGBounds is
# constructed at module level using this env var.
os.environ["EPSG_DEFINITIONS_CSV_PATH"] = str(
    Path(__file__).parent.parent.parent.parent / "data" / "conus_epsg_bounds_list.csv"
)

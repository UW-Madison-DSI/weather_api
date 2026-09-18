"""Load application file-path/URL configuration from ``api_config.json``."""

import json
from pathlib import Path

from pydantic import AnyUrl, BaseModel


class Config(BaseModel):
    local_hrrrzarr_cache_path: Path
    hrrr_proj_params_json_path: Path
    hrrr_proj_params_url: AnyUrl
    state_shapefile_path: Path
    state_boundaries_url: AnyUrl
    epsg_definitions_csv_path: Path


def load_config(config_json_path: Path | None = None) -> Config:
    if not config_json_path:
        config_json_path = "./api_config.json"
    with open(config_json_path) as f:
        config_dict = json.load(f)
    return Config(**config_dict)

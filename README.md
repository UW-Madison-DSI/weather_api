# Weather API
API Wrapper for downloading met data based on lat/lon and datetime from [HRRRZarr](https://mesowest.utah.edu/html/hrrr/).

# Install
```bash
# install pixi see https://pixi.sh/latest/#installation
curl -fsSL https://pixi.sh/install.sh | bash
# pull repo and install locally
git clone git@github.com:UW-Madison-DSI/weather_api.git
cd weather_api
pixi install
```

# Basic Usage
1. Configure local zarr caching by editing example.env and saving as .env
2. run the following script

```bash
pixi run fastapi dev src/weather_api/main.py
```

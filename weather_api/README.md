# Weather API
API providing a latitude, longitude, and datetime interface to [HRRRZarr](https://mesowest.utah.edu/html/hrrr/) data. Provides support for derived/calculated variables such as WSPD (wind speed, m/s) and WDIR (wind direction, degrees).

# Install
```bash
# install pixi see https://pixi.sh/latest/#installation
curl -fsSL https://pixi.sh/install.sh | bash
# pull repo and install locally
git clone git@github.com:UW-Madison-DSI/weather_api.git
cd weather_api
pixi install
```

# Basic Usage / Run Locally
1. Configure local zarr caching by editing example.env and saving as .env
2. run the following script

```bash
pixi run fastapi dev src/weather_api/main.py
```

# Docker
## build
```bash
docker build -t weatherapi .
```

## launch container
edit and run `bash/weatherapi.sh` e.g.
```bash
    docker run -d --name weatherapi_test -p 80:80 -v <your_local_weather_data_path>:/app/weather_api_data weatherapi
```

## view running api docs
open [127.0.0.1/docs](127.0.0.1/docs) in your broswer. 

## requests
Make requests to the same url. e.g.

[http://127.0.0.1/api/v1/hrrr/point/json/?var=WDIR&year=2025&month=07&day=03&hour=12&lat=40.0731&lon=-89.4032](http://127.0.0.1/api/v1/hrrr/point/json/?var=WDIR&year=2025&month=07&day=03&hour=12&lat=40.0731&lon=-89.4032)

# Weather API
API providing a latitude, longitude, and datetime interface to [HRRRZarr](https://mesowest.utah.edu/html/hrrr/) data. Provides support for derived/calculated variables such as WSPD (wind speed, m/s) and WDIR (wind direction, degrees).


# Deploy Weather API
0. clone repo:
```bash
git clone git@github.com:UW-Madison-DSI/weather_api.git
cd weather_api
```
1. Configure app with environment variables by editing `example.env` and saving as `.env` in repo root.


|name|value|
|---|---|
|POSTGRES_USER| postGIS user name|
|POSTGRES_PASSWORD| postGIS password|
|POSTGRES_DB| postGIS database name|
|LOCAL_DATABASE_FOLDER| where to create postGIS DB default: ./pgdata/db|
|SHAPEFILE_URL| shapefile to use for CONUS states, default: https://www2.census.gov/geo/tiger/GENZ2018/shp/cb_2018_us_state_500k.zip|
|AWS_ACCESS_KEY_ID| s3 storage key id|
|AWS_SECRET_ACCESS_KEY| s3 storage secret|
|AWS_S3_ENDPOINT| s3 endpoint, don't incldue protocol like https://, it's assumed e.g. my.s3.storage.com|
|AWS_DEFAULT_REGION| should match first beginnging of endpoint url e.g. "my"|
|AWS_VIRTUAL_HOSTING| if using non AWS hosted S3 set to FALSE|
|S3_BUCKET_NAME| bucketname to use in s3, default: weatherapi|
|LOG_LEVEL| level of logging in api app i.e. python logging levels, int 0-50|
|

2. launch API with docker compose
```
docker compose up
```

## view running api docs
open [127.0.0.1/docs](127.0.0.1/docs) in your broswer. 

## requests
Make requests to the same url. e.g.

[http://127.0.0.1/api/v1/hrrr/point/json/?var=WDIR&year=2025&month=07&day=03&hour=12&lat=40.0731&lon=-89.4032](http://127.0.0.1/api/v1/hrrr/point/json/?var=WDIR&year=2025&month=07&day=03&hour=12&lat=40.0731&lon=-89.4032)


## Contribute
# 1. Install Pixi
```bash
curl -fsSL https://pixi.sh/install.sh | bash
```
see other [installation options](https://pixi.sh/latest/#installation)

# 2. checkout repo
```bash
git clone git@github.com:UW-Madison-DSI/weather_api.git
```

# 3. install dev environment
```bash
cd weather_api
pixi install
```

# 4. make a pull request!
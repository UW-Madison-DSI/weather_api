# Weather API
API providing a point, boundingbox, state and time-range interface to [HRRRZarr](https://mesowest.utah.edu/html/hrrr/) data. 

Main Features:
1. Get (time series) HRRR data for your area of interest with a single API call.
2. Automatically project into the coordinate reference system (CRS) you're using
3. Automatically calculate WSPD (wind speed, m/s) and WDIR (wind direction, degrees) derived variables.


# Deploy Weather API
1. clone repo:
    ```bash
    git clone git@github.com:UW-Madison-DSI/weather_api.git
    cd weather_api
    ```
2. Configure app with environment variables by editing `example.env` and saving as `.env` in repo root.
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

3. launch API with docker compose
    ```
    docker compose up
    ```
    NB: assumes you're on a server with traefik configured. If running locally use `docker compose -f docker-compose-local.yml up`

    confirm API is running by pointing a browser at [http://localhost/](http://localhost/)


4. Cache data
    1. Fire and forget inside the running API container
    ```bash 
    docker exec -d weather_api_interface pixi run python -m weather_api.cache_cli \
        --start 2025-07-01T00 \
        --end   2025-08-01T00
    ```

    2. Check progress (job is running detached)
    docker logs -f weather_api_interface

    3. With in-DB storage for the hot window
    ```bash 
    docker exec -d weather_api_interface pixi run python -m weather_api.cache_cli \
        --start 2025-07-01T00 \
        --end   2025-08-01T00
        --in-db
    ```

    4. Local dev via pixi (blocks, shows output)
    pixi run cache -- --start 2025-07-01T00 --end 2025-07-31T23

## View running API docs
open [http://localhost/docs](http://localhost/docs) in your broswer. 

## Make API requests
Try it out via docs (note Authorize button for providing api-key)

```python
import requests

url = "http://localhost/api/v1/hrrr/point/json/"

# The API Key goes in the headers
headers = {
    "X-API-Key": "your-valid-api-key-here"
}

# The PointRequest fields go in the params (query strings)
params = {
    "var": "TMP",
    "timestamp": "2026-01-20T12:00:00",
    "lat": 43.07,
    "lon": -89.4,
    "epsg": 4326
}

response = requests.get(url, headers=headers, params=params)

if response.status_code == 200:
    print(response.json())
else:
    print(f"Error {response.status_code}: {response.text}")
```

## Administer users and admin keys
use key_manager_ui web front end to web front end users and their api keys.


## Contribute

Contributions are welcome! Please follow the steps below to get set up.

1. Install Pixi
    ```bash
    curl -fsSL https://pixi.sh/install.sh | bash
    ```
    see other [installation options](https://pixi.sh/latest/#installation)

2. Checkout repo
    ```bash
    git clone git@github.com:UW-Madison-DSI/weather_api.git
    ```

3. Install dev environment
    ```bash
    cd weather_api/weather_api
    pixi install
    ```

4. Install the pre-commit hook
    ```bash
    pixi run pre-commit-install
    ```
    This installs a git hook that automatically runs ruff lint and format checks
    before each commit, keeping code style consistent without extra effort.

5. Make a pull request!

### Linting and formatting

The project uses [ruff](https://docs.astral.sh/ruff/) for linting and formatting.
All commands are run from `weather_api/weather_api/`:

```bash
pixi run lint          # check for lint errors
pixi run format        # auto-format code
pixi run format-check  # check formatting without modifying files (used in CI)
```

Pull requests are checked by a GitHub Actions lint workflow that runs `lint` and
`format-check`. Commits that fail either check will not be merged.
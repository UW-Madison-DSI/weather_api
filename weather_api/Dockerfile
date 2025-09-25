FROM ghcr.io/prefix-dev/pixi:0.51.0

WORKDIR /app
COPY pyproject.toml pixi.lock ./
COPY ./api_config.json api_config.json
COPY ./src src
RUN mkdir weather_api_data
RUN pixi install

CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]

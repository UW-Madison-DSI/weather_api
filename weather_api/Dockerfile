FROM ghcr.io/prefix-dev/pixi:latest
# FROM python:3.13-slim

# RUN apt-get update \
#     && apt-get install -y --no-install-recommends curl ca-certificates \
#     && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml pixi.lock ./
COPY ./api_config.json api_config.json
COPY ./src src

# RUN curl -fsSL https://pixi.sh/install.sh | sh
# ENV PATH="/root/.pixi/bin:$PATH"
RUN mkdir weather_api_data
RUN pixi install

CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]

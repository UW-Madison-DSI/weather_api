# Stage 1: Build pixi environment
FROM ghcr.io/prefix-dev/pixi:0.51.0 AS deps
WORKDIR /app

# only copy environment files
COPY pyproject.toml pixi.lock ./

# create package skeleton to satisfy "editable = true" requirement
RUN mkdir -p src/weather_api && touch src/weather_api/__init__.py

# 3. Install dependencies
RUN pixi install --frozen

# Stage 2: Application
FROM ghcr.io/prefix-dev/pixi:0.51.0 AS app

RUN apt-get update && apt-get install -y \
    ca-certificates \
    libssl-dev \
    tzdata \
 && update-ca-certificates && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy the environment from the deps stage
COPY --from=deps /app/.pixi /app/.pixi
COPY pyproject.toml pixi.lock ./

# set up misc app config data deps
RUN mkdir -p weather_api_data
COPY ./api_config.json ./
COPY ./data ./data

# copy the app source over the top of skeleton (see above)
COPY ./src ./src

ENV UVICORN_LOG_LEVEL=info
# CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]
CMD ["sh", "-c", "exec uvicorn src.weather_api.main:app --host 0.0.0.0 --port 80 --log-level $UVICORN_LOG_LEVEL"]
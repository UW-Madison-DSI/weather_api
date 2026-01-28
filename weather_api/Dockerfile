# Stage 1: Build pixi environment
FROM ghcr.io/prefix-dev/pixi:0.51.0 AS deps

WORKDIR /app

# Copy only dependency files
COPY pyproject.toml pixi.lock ./
COPY ./src src

# Install dependencies
RUN pixi install --frozen

# Stage 2: Application
FROM ghcr.io/prefix-dev/pixi:0.51.0 AS app


# Install CA certs and SSL libraries
RUN apt-get update && apt-get install -y \
    ca-certificates \
    libssl-dev \
    tzdata \
 && update-ca-certificates


WORKDIR /app

# Copy environment from deps stage
COPY --from=deps /app /app

# Copy non-dependency files (source code and configs)
COPY ./api_config.json api_config.json
COPY ./src src
COPY ./data data

# Create data directory
RUN mkdir weather_api_data

# Command to run the app
CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]

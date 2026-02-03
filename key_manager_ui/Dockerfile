# Stage 1: Build pixi environment
FROM ghcr.io/prefix-dev/pixi:0.51.0 AS deps
WORKDIR /app

# only copy environment files
COPY pyproject.toml pixi.lock ./

# create package skeleton to satisfy "editable = true" requirement
RUN mkdir -p src/key_manager_ui && touch src/key_manager_ui/__init__.py

# 3. Install dependencies
RUN pixi install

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

# copy the app source over the top of skeleton (see above)
COPY ./src ./src

CMD ["pixi", "run", "streamlit", "run", "/app/src/key_manager_ui/app.py", "--server.port=8080", "--server.address=0.0.0.0"]
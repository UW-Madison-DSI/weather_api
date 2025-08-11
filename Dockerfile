FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /code
RUN mkdir weather_api_data

COPY ./pyproject.toml /code/pyproject.toml
COPY ./pixi.lock /code/pixi.lock
COPY api_config.json /code/.api_config.json
COPY ./src /code/src/

RUN curl -fsSL https://pixi.sh/install.sh | sh
ENV PATH="/root/.pixi/bin:$PATH"
RUN pixi install

CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]

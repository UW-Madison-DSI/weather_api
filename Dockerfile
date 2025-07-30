FROM python:3.13

WORKDIR /code
RUN mkdir weather_api_data

COPY ./pyproject.toml /code/pyproject.toml
COPY ./pixi.lock /code/pixi.lock
COPY .env /code/.env
COPY ./src /code/src


RUN curl -fsSL https://pixi.sh/install.sh | sh
ENV PATH="/root/.pixi/bin:$PATH"
RUN pixi install
# RUN /root/.pixi/bin/pixi install

CMD ["pixi", "run", "fastapi", "run", "src/weather_api/main.py", "--port", "80"]

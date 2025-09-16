FROM postgis/postgis:17-3.5

RUN apt update
RUN apt install -y postgis

# install curl and unzip for provisioning scripts
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
    curl \
    unzip \
    && rm -rf /var/lib/apt/lists/*

# Copy initialization scripts - postgres will run these on start-up
COPY ./docker-entrypoint-initdb.d/ /docker-entrypoint-initdb.d

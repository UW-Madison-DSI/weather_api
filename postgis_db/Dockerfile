FROM postgis/postgis:17-3.5

RUN apt update
RUN apt install -y postgis

# install curl and unzip for provisioning scripts
# RUN apt-get update \
#     && apt-get install --no-install-recommends -y \
#     curl \
#     unzip \
#     && rm -rf /var/lib/apt/lists/*
RUN sed -i 's/deb.debian.org/archive.debian.org/g' /etc/apt/sources.list \
 && sed -i 's/security.debian.org\/debian-security/archive.debian.org\/debian-security/g' /etc/apt/sources.list \
 && sed -i '/debian-security bullseye-security/d' /etc/apt/sources.list \
 && apt-get update \
 && apt-get install --no-install-recommends -y curl unzip \
 && rm -rf /var/lib/apt/lists/*

# Copy initialization scripts - postgres will run these on start-up
COPY ./docker-entrypoint-initdb.d/ /docker-entrypoint-initdb.d

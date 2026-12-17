# The Supervisor passes BUILD_FROM; the default pins the base image for local builds.
ARG BUILD_FROM=ghcr.io/home-assistant/base-python:3.14-alpine3.24-2026.11.1
FROM ${BUILD_FROM}

# Standard library only: the package is copied, nothing is installed.
ENV PYTHONPATH=/opt/databroker_shield \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY src/databroker_shield /opt/databroker_shield/databroker_shield

# Source and licence labels follow once the repository is published and licensed.
LABEL \
    org.opencontainers.image.title="Home Assistant App: Databroker Shield" \
    org.opencontainers.image.description="Keeps the data broker list current, checks a work mailbox for broker mail and shows the results as Home Assistant sensors and notifications."

# with-contenv gives the process the image ENV; the options are read from /data, never passed here.
CMD ["/usr/bin/with-contenv", "/usr/local/bin/python3", "-m", "databroker_shield", "--db", "/data/databroker-shield.sqlite3", "serve", "--options", "/data/options.json"]

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libx11-6 libxext6 libfontconfig1 libgomp1 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY worker/pyproject.toml worker/pyproject.toml
COPY worker/cnc_team worker/cnc_team
RUN pip install --no-cache-dir './worker[sketch,telemetry]'
COPY worker/examples/np04-route worker/examples/np04-route

ENV CNC_DATA_DIR=/data CNC_FIXTURE_DIR=/app/worker/examples/np04-route
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
CMD ["python", "-m", "cnc_team.worker"]

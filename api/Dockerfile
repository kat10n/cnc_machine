FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY worker/pyproject.toml worker/pyproject.toml
COPY worker/cnc_team worker/cnc_team
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir ./worker -r api/requirements.txt
COPY api/__init__.py api/main.py api/views.py api/

ENV CNC_DATA_DIR=/data
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

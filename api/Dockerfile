# --- Сборка веб-интерфейса -------------------------------------------------
# Node нужен только на этапе сборки: страница выполняется в браузере,
# в итоговый образ попадает каталог dist.
FROM node:22-slim AS web

WORKDIR /web

# Зависимости отдельным слоем: пересборка при изменении исходников быстрее.
COPY frontend/package.json frontend/package-lock.json* ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

COPY frontend/ ./
RUN npm run build

# --- Приложение -------------------------------------------------------------
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY worker/pyproject.toml worker/pyproject.toml
COPY worker/cnc_team worker/cnc_team
COPY api/requirements.txt api/requirements.txt
RUN pip install --no-cache-dir ./worker -r api/requirements.txt
COPY api/__init__.py api/main.py api/views.py api/

# Собранная статика: FastAPI раздаёт её на / и /assets,
# оставляя /api/v1, /health, /openapi.json и /docs без изменений.
COPY --from=web /web/dist /app/static
ENV CNC_WEB_DIR=/app/static

ENV CNC_DATA_DIR=/data
RUN mkdir -p /data && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

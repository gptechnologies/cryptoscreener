FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_BASE_URL=""
RUN npm run build

FROM python:3.12-slim-bookworm
WORKDIR /app
COPY backend/requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
RUN python -m playwright install --with-deps chromium
RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata util-linux xvfb x11vnc novnc websockify openbox \
    && rm -rf /var/lib/apt/lists/*
COPY backend/app ./app
COPY deploy/start-interactive.sh /app/start-interactive.sh
RUN chmod 755 /app/start-interactive.sh
COPY --from=frontend /build/dist /app/frontend
ENV PYTHONUNBUFFERED=1 SCANNER_SOURCE=browser STREAMING_ENABLED=false \
    BROWSER_HEADLESS=true BROWSER_CHANNEL="" BROWSER_CDP_URL="" BROWSER_PROFILE_PATH=/data/browser-profile \
    DATABASE_PATH=/data/scanner.db FRONTEND_PATH=/app/frontend
RUN python -m pip check && python -c "import app.main"
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=45s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--timeout-graceful-shutdown", "5"]

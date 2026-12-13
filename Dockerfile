# One container: FastAPI serves the React build, the REST API and MCP at /mcp.
FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DEPLOY_MODE=hosted PORT=8000
WORKDIR /app
COPY pyproject.toml ./
COPY fincore/ fincore/
# libgl1/libglib2.0-0: OpenCV runtime libs needed by the local OCR fallback (extra "ocr")
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir ".[ocr]"
COPY --from=web /web/dist web/dist
RUN useradd -m app && mkdir -p data && chown app data
USER app
EXPOSE 8000
CMD ["python", "-m", "fincore.server.app"]

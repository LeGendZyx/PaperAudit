# PaperAudit web UI — deploys the FastAPI front-end + the full audit pipeline.
FROM python:3.11-slim

# System libs a couple of the wheels expect at runtime (OpenCV, fonts for PyMuPDF).
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install deps first for better layer caching.
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir -e ".[web]"

ENV PORT=8000 PYTHONUNBUFFERED=1
EXPOSE 8000

# Render/Railway inject $PORT; shell form expands it.
CMD uvicorn paperaudit.web.app:app --host 0.0.0.0 --port ${PORT}

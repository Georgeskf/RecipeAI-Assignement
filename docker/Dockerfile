# One image for the Python components. Each component still runs in its own container:
# docker-compose.yml starts the same image with a different command (API server or Celery worker).
# The worker gets its own image with a headless browser in Task 2 (JavaScript-rendered pages).

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so editing the code does not reinstall them (Docker layer cache).
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY scraper ./scraper

# Do not run as root inside the container.
RUN useradd --create-home --uid 1000 app && chown -R app /app
USER app

EXPOSE 8000
CMD ["uvicorn", "scraper.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

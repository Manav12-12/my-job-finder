FROM python:3.12-slim-bookworm

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN pip install --no-cache-dir pytest==8.3.5 playwright==1.50.0 \
    && playwright install --with-deps chromium \
    && chmod -R a+rX /opt/ms-playwright

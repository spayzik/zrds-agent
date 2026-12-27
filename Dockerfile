FROM python:3.12-slim
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr-rus tesseract-ocr-eng tesseract-ocr tzdata && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements.lock .
RUN --mount=type=secret,id=ca,target=/run/ca.pem if [ -f /run/ca.pem ]; then export PIP_CERT=/run/ca.pem; fi; pip install --no-cache-dir -r requirements.lock
COPY --chown=10001:10001 alembic.ini ./
COPY --chown=10001:10001 app app
COPY --chown=10001:10001 migrations migrations
COPY --chown=10001:10001 fixture fixture
USER 10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

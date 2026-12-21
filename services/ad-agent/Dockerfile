# Build context is the repo root (see infra/docker-compose.yml).
FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/app
COPY services/ad-agent/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared /srv/shared
RUN pip install --no-cache-dir --no-deps /srv/shared
COPY services/ad-agent/alembic.ini ./
COPY services/ad-agent/migrations ./migrations
COPY services/ad-agent/app ./app
COPY services/ad-agent/prompts ./prompts
RUN useradd --system --no-create-home cargoflow
# AI-made product pictures; a volume keeps them across rebuilds.
RUN mkdir /srv/photos && chown cargoflow /srv/photos
USER cargoflow
EXPOSE 8002
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8002 --no-access-log"]

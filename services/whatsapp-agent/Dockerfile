# Build context is the repo root (see infra/docker-compose.yml).
FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Default for this service; an environment variable from compose would override it.
ENV REDIS_URL=redis://redis:6379/0
WORKDIR /srv/app
COPY services/whatsapp-agent/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared /srv/shared
RUN pip install --no-cache-dir --no-deps /srv/shared
COPY services/whatsapp-agent/alembic.ini ./
COPY services/whatsapp-agent/migrations ./migrations
COPY services/whatsapp-agent/app ./app
COPY services/whatsapp-agent/prompts ./prompts
RUN useradd --system --no-create-home cargoflow
USER cargoflow
EXPOSE 8004
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8004 --no-access-log"]

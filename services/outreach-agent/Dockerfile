# Build context is the repo root (see infra/docker-compose.yml).
FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/app
COPY services/outreach-agent/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared /srv/shared
RUN pip install --no-cache-dir --no-deps /srv/shared
COPY services/outreach-agent/alembic.ini ./
COPY services/outreach-agent/migrations ./migrations
COPY services/outreach-agent/app ./app
COPY services/outreach-agent/prompts ./prompts
RUN useradd --system --no-create-home cargoflow
USER cargoflow
EXPOSE 8003
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8003 --no-access-log"]

# Build context is the repo root (see infra/docker-compose.yml).
FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/app
COPY services/research-agent/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared /srv/shared
RUN pip install --no-cache-dir --no-deps /srv/shared
COPY services/research-agent/alembic.ini ./
COPY services/research-agent/migrations ./migrations
COPY services/research-agent/app ./app
COPY services/research-agent/prompts ./prompts
RUN useradd --system --no-create-home cargoflow
USER cargoflow
EXPOSE 8001
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8001 --no-access-log"]

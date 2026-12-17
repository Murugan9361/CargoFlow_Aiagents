# Build context is the repo root (see infra/docker-compose.yml).
FROM python:3.12.9-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/app
COPY services/closing-agent/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shared /srv/shared
RUN pip install --no-cache-dir --no-deps /srv/shared
COPY services/closing-agent/alembic.ini ./
COPY services/closing-agent/migrations ./migrations
COPY services/closing-agent/app ./app
COPY services/closing-agent/prompts ./prompts
RUN useradd --system --no-create-home cargoflow
USER cargoflow
EXPOSE 8009
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8009 --no-access-log"]

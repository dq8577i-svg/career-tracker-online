FROM node:24.23.0-bookworm-slim@sha256:8e12e31d005d7c14673383bdc64449a483168ec397230792c493fce5c28013e8 AS frontend
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html tsconfig.json vite.config.ts ./
COPY src/app/web/ src/app/web/
RUN npm run build

FROM python:3.13.13-slim-bookworm@sha256:f576b530293e74140ea91d262232648d5c4f45640a95ec447757701bfcacf034
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TMPDIR=/tmp
WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock \
    && groupadd --gid 10001 career \
    && useradd --uid 10001 --gid 10001 --no-create-home career \
    && install -d -m 0700 -o career -g career /tmp/career-tracker /backup \
    && install -m 0600 -o career -g career /dev/null /tmp/career-tracker/.volume-layout \
    && install -m 0600 -o career -g career /dev/null /backup/.volume-layout
COPY alembic.ini ./
COPY src/ src/
COPY --from=frontend /build/dist/ dist/
USER 10001:10001
CMD ["python", "-m", "src.app", "serve", "--isolated", "--data-dir", "/tmp/career-tracker/data", "--port", "8765", "--published-port", "8877"]

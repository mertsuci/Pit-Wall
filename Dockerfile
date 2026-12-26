FROM node:22-alpine AS ui
WORKDIR /ui
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY f1tp ./f1tp
COPY --from=ui /ui/dist ./static
ENV PYTHONUNBUFFERED=1
RUN useradd --create-home app
USER app

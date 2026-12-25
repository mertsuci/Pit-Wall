FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY f1tp ./f1tp
ENV PYTHONUNBUFFERED=1
RUN useradd --create-home app
USER app

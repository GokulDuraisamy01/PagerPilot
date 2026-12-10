FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY common.py api.py worker.py ./
RUN useradd --create-home --uid 10001 app && mkdir -p /tmp/shop && chown app /tmp/shop
USER app

# One image for the Python control-plane services (Triage, approval UI; Gokul can reuse it for
# observer/poller/remediation). The command is chosen per service in compose.yaml.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pagerpilot ./pagerpilot
COPY fakes ./fakes
COPY runbooks ./runbooks
COPY evals ./evals

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app

# Every service exposes an unauthenticated GET /healthz on $PORT.
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'))"

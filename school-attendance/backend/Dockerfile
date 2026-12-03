FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
# Run as an unprivileged user.
RUN useradd --system --uid 10001 app
USER app

EXPOSE 8000
# Apply database migrations, then start the server. HTTPS is added in front of it by
# Caddy in docker-compose.yml (or any other reverse proxy).
# --proxy-headers: trust Caddy (in front) for the visitor's address and https.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2 --proxy-headers --forwarded-allow-ips='*'"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s   CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

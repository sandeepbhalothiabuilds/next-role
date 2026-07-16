FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 NEXTROLE_ENV=container NEXTROLE_DATABASE_URL=sqlite:////data/nextrole.db
WORKDIR /app
RUN addgroup --system nextrole && adduser --system --ingroup nextrole nextrole && mkdir /data && chown nextrole:nextrole /data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY apps ./apps
COPY packages ./packages
USER nextrole
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/v1/health/live')"
CMD ["python", "-m", "uvicorn", "apps.api.nextrole.main:app", "--host", "0.0.0.0", "--port", "8000"]

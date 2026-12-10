FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

COPY . .
RUN pip install --no-cache-dir --upgrade "pip>=26.2" \
    && pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 fleetvoice \
    && mkdir -p /app/data/recordings \
    && chown -R fleetvoice:fleetvoice /app

USER fleetvoice
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

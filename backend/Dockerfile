FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml .
RUN pip install --no-cache-dir fastapi "uvicorn[standard]" "sqlalchemy[asyncio]" asyncpg aiosqlite \
    alembic pydantic pydantic-settings redis httpx websockets google-genai boto3 python-multipart \
    pytest pytest-asyncio fakeredis pyjwt email-validator

COPY . .

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

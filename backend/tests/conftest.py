import os
import sys
import tempfile

# Must be set before any app module import: settings + engine bind at import time.
_TMP = tempfile.mkdtemp(prefix="fvtest_")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["LOCAL_STORAGE_DIR"] = os.path.join(_TMP, "recordings")
os.environ["PUBLIC_BASE_URL"] = "http://localhost:8000"
# Tests must be hermetic: a developer's local .env may contain real vendor
# credentials, but webhook/voice tests expect unsigned-development behavior unless
# they explicitly monkeypatch credentials.
for _key in (
    "PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "SARVAM_API_KEY", "GEMINI_API_KEY",
    "RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET",
    "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_APP_SECRET",
):
    os.environ[_key] = ""

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest_asyncio  # noqa: E402
import fakeredis.aioredis  # noqa: E402

from app import models  # noqa: F401,E402  # register all tables before create_all
from app.database import init_db  # noqa: E402
from app.redis_client import set_redis  # noqa: E402


@pytest_asyncio.fixture(autouse=True)
async def fresh_state():
    """Fresh DB schema and fresh fakeredis for every test."""
    from app.database import engine, Base
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    set_redis(fakeredis.aioredis.FakeRedis(decode_responses=True))
    yield

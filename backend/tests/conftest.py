import os
import sys
import tempfile

# Must be set before any app module import: settings + engine bind at import time.
_TMP = tempfile.mkdtemp(prefix="fvtest_")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"
os.environ["LOCAL_STORAGE_DIR"] = os.path.join(_TMP, "recordings")
os.environ["PUBLIC_BASE_URL"] = "http://localhost:8000"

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

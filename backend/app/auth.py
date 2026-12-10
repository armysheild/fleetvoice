"""Authentication: PBKDF2 password hashing (stdlib, zero-dep), JWT sessions,
and FastAPI dependencies enforcing tenant isolation."""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import settings
from .database import get_db
from .models import Operator, User, UserRole

# In production JWT_SECRET must come from env; the random fallback is dev-only
# (tokens simply invalidate on restart).
if settings.environment == "production" and not (settings.jwt_secret or os.environ.get("JWT_SECRET")):
    raise RuntimeError("JWT_SECRET must be configured when ENVIRONMENT=production")
JWT_SECRET = settings.jwt_secret or os.environ.get("JWT_SECRET") or secrets.token_hex(32)
JWT_ALGORITHM = "HS256"
JWT_TTL_HOURS = 72

_pbkdf2_iterations = 260_000
bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _pbkdf2_iterations)
    return f"pbkdf2${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _pbkdf2_iterations)
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, AttributeError):
        return False


def create_token(user: User) -> str:
    payload = {
        "sub": user.id,
        "email": user.email,
        "operator_id": user.operator_id,
        "role": user.role.value,
        "exp": datetime.now(timezone.utc) + timedelta(hours=JWT_TTL_HOURS),
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"invalid or expired token: {e.__class__.__name__}")


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    if creds is None:
        raise HTTPException(401, "missing authorization header")
    claims = decode_token(creds.credentials)
    user = await db.get(User, claims["sub"])
    if not user or not user.is_active:
        raise HTTPException(401, "user not found or deactivated")
    return user


def require_role(*roles: UserRole):
    async def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, f"requires role: {', '.join(r.value for r in roles)}")
        return user
    return checker


async def get_current_operator(user: User = Depends(get_current_user),
                               db: AsyncSession = Depends(get_db)) -> Operator:
    op = await db.get(Operator, user.operator_id)
    if not op:
        raise HTTPException(404, "operator account not found")
    return op


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or secrets.token_hex(4)

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import create_token, get_current_user, hash_password, slugify, verify_password
from ..database import get_db
from ..models import PLAN_QUOTAS, Operator, PlanTier, RoutingMode, User, UserRole
from ..redis_client import fixed_window_allow

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


class SignupRequest(BaseModel):
    operator_name: str = Field(min_length=2, max_length=100)
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: str
    email: str
    full_name: str
    role: str
    operator_id: str
    operator_name: str
    operator_slug: str


class TokenResponse(BaseModel):
    token: str
    user: UserOut


def _user_out(user: User, operator: Operator) -> UserOut:
    return UserOut(
        id=user.id, email=user.email, full_name=user.full_name, role=user.role.value,
        operator_id=operator.id, operator_name=operator.name, operator_slug=operator.slug,
    )


@router.post("/signup", response_model=TokenResponse)
async def signup(payload: SignupRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Create a new operator tenant + owner account (starts on the free TRIAL plan)."""
    ip = request.client.host if request.client else "unknown"
    if not await fixed_window_allow(f"signup:{ip}", limit=5, window_seconds=3600):
        raise HTTPException(429, "too many signup attempts")
    existing = (await db.execute(select(User).where(User.email == payload.email.lower()))).scalars().first()
    if existing:
        raise HTTPException(409, "an account with this email already exists")

    base_slug = slugify(payload.operator_name)
    slug = base_slug
    n = 1
    while (await db.execute(select(Operator).where(Operator.slug == slug))).scalars().first():
        n += 1
        slug = f"{base_slug}-{n}"

    operator = Operator(
        name=payload.operator_name.strip(),
        slug=slug,
        routing_mode=RoutingMode.ALL_VOICE,
        caller_id_pool=[],
        max_cps=3, max_concurrency=50,
        plan_tier=PlanTier.TRIAL,
        monthly_minute_quota=PLAN_QUOTAS[PlanTier.TRIAL],
        minute_credit_seconds=PLAN_QUOTAS[PlanTier.TRIAL] * 60,
    )
    db.add(operator)
    await db.flush()

    user = User(
        operator_id=operator.id,
        email=payload.email.lower(),
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        role=UserRole.OWNER,
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "account or operator already exists")
    await db.refresh(user)
    log.info("new tenant signup: %s (%s)", operator.name, slug)
    return TokenResponse(token=create_token(user), user=_user_out(user, operator))


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if not await fixed_window_allow(f"login:{payload.email.lower()}:{ip}", limit=10, window_seconds=300):
        raise HTTPException(429, "too many login attempts; try again later")
    user = (await db.execute(select(User).where(User.email == payload.email.lower()))).scalars().first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "invalid email or password")
    if not user.is_active:
        raise HTTPException(401, "account deactivated")
    operator = await db.get(Operator, user.operator_id)
    return TokenResponse(token=create_token(user), user=_user_out(user, operator))


@router.get("/me", response_model=UserOut)
async def me(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    operator = await db.get(Operator, user.operator_id)
    return _user_out(user, operator)


class InviteRequest(BaseModel):
    email: EmailStr
    full_name: str
    password: str = Field(min_length=8)
    role: str = "SUPERVISOR"


@router.post("/invite", response_model=UserOut)
async def invite_teammate(payload: InviteRequest, user: User = Depends(get_current_user),
                          db: AsyncSession = Depends(get_db)):
    """Owners invite supervisors/viewers into their tenant."""
    if user.role != UserRole.OWNER:
        raise HTTPException(403, "only owners can invite teammates")
    if (await db.execute(select(User).where(User.email == payload.email.lower()))).scalars().first():
        raise HTTPException(409, "email already registered")
    try:
        role = UserRole(payload.role)
    except ValueError:
        raise HTTPException(422, "role must be OWNER, SUPERVISOR or VIEWER")
    member = User(
        operator_id=user.operator_id, email=payload.email.lower(),
        full_name=payload.full_name.strip(), password_hash=hash_password(payload.password),
        role=role,
    )
    db.add(member)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "email already registered")
    operator = await db.get(Operator, user.operator_id)
    return _user_out(member, operator)

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..auth import get_current_user
from ..database import get_db
from ..models import Operator, RoutingMode, User, UserRole
from ..schemas import OperatorOut, OperatorUpdate
from ..workers.extractor import escalation_signing_secret

router = APIRouter(prefix="/api/v1/operators", tags=["operators"])


def _out(op: Operator, include_secret: bool = False) -> OperatorOut:
    return OperatorOut(
        id=op.id, name=op.name, slug=op.slug, routing_mode=op.routing_mode.value,
        caller_id_pool=op.caller_id_pool or [], max_cps=op.max_cps,
        max_concurrency=op.max_concurrency, monthly_minute_quota=op.monthly_minute_quota,
        escalation_webhook_url=op.escalation_webhook_url, escalation_phone=op.escalation_phone,
        escalation_webhook_secret=(escalation_signing_secret(op.id) if include_secret else None),
    )


@router.get("/me", response_model=OperatorOut)
async def get_my_operator(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The tenant of the currently authenticated user — all operators are isolated."""
    op = await db.get(Operator, user.operator_id)
    if not op:
        raise HTTPException(404, "operator not found")
    return _out(op, include_secret=user.role != UserRole.VIEWER)


@router.patch("/me", response_model=OperatorOut)
async def update_my_operator(payload: OperatorUpdate,
                             user: User = Depends(get_current_user),
                             db: AsyncSession = Depends(get_db)):
    if user.role == UserRole.VIEWER:
        raise HTTPException(403, "viewers cannot change operator settings")
    op = await db.get(Operator, user.operator_id)
    if not op:
        raise HTTPException(404, "operator not found")
    data = payload.model_dump(exclude_unset=True)
    if "routing_mode" in data:
        try:
            op.routing_mode = RoutingMode(data["routing_mode"])
        except ValueError:
            raise HTTPException(422, "routing_mode must be ALL_VOICE or HYBRID_WHATSAPP_FIRST")
    for field in ("caller_id_pool", "max_cps", "max_concurrency",
                  "escalation_webhook_url", "escalation_phone"):
        if field in data:
            setattr(op, field, data[field])
    # quota changes are billing-controlled, not self-serve
    await db.commit()
    await db.refresh(op)
    return _out(op, include_secret=user.role != UserRole.VIEWER)

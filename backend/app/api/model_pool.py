"""Owner-facing model pool listing and explicit policy preview."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..services.pool import PoolError, list_pool, match_policy
from .deps import get_db

router = APIRouter(prefix="/api", tags=["model-pool"])


class PoolPreviewIn(BaseModel):
    policy: dict


@router.get("/model-pool")
async def get_model_pool(db: AsyncSession = Depends(get_db)):
    return await list_pool(db)


@router.post("/model-pool/preview")
async def preview_model_pool(payload: PoolPreviewIn, db: AsyncSession = Depends(get_db)):
    pool = await list_pool(db)
    try:
        return match_policy(pool, payload.policy)
    except PoolError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

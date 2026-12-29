"""Shared FastAPI dependencies."""
from __future__ import annotations

from typing import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import SessionLocal
from ..services.engine import Engine


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


def get_engine(request: Request) -> Engine:
    return request.app.state.engine


def get_bus(request: Request):
    return request.app.state.bus

"""QuotaForge FastAPI application entry point (local-first, binds 127.0.0.1 by default)."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.datastructures import Headers

from .api import budgets, capability, devtools_ext, extensions, git_ext, harness, lifecycle, model_pool, projects, providers, quota, security, tasks, teams, terminal, usage, ws
from .config import get_settings
from .db import SessionLocal, dispose_engine
from .events import bus
from .services.engine import Engine, EngineError
from .services.seed import seed_defaults


def run_migrations() -> None:
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.attributes["sqlalchemy_url"] = get_settings().sync_database_url()
    command.upgrade(cfg, "head")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_dirs()
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await asyncio.to_thread(run_migrations)
    async with SessionLocal() as db:
        await seed_defaults(db)
    engine = Engine(SessionLocal, settings, bus)
    app.state.engine = engine
    app.state.bus = bus
    await engine.start()
    # startup quota sync: read official quota once (no high-frequency polling)
    app.state.quota_sync_task = None
    try:
        from .services import quota_service as _qs

        _qs.bootstrap(SessionLocal, bus)

        async def _startup_quota_sync() -> None:
            try:
                await _qs.sync_in_background(SessionLocal, bus)
            except Exception:
                logging.getLogger("quotaforge.quota").exception("startup quota sync failed")

        app.state.quota_sync_task = asyncio.create_task(_startup_quota_sync())
    except Exception:
        pass
    try:
        yield
    finally:
        task = getattr(app.state, "quota_sync_task", None)
        if task is not None and not task.done():
            task.cancel()
        try:
            from .providers import _codex_core

            await _codex_core.close_hosts()
        except Exception:
            pass
        await engine.stop()
        await dispose_engine()


class BrowserOriginGuard:
    def __init__(self, app, origins):
        self.app = app
        self.origins = origins

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            origin = Headers(scope=scope).get("origin")
            if origin is not None and origin not in self.origins:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await JSONResponse({"detail": "浏览器来源未授权"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="QuotaForge", version=settings.version,
                  description="本地优先的多账号、多模型 AI 团队协作与开发调度平台",
                  lifespan=lifespan)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    origins.extend(f"http://{host}:{settings.port}" for host in ("127.0.0.1", "localhost"))
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", settings.host])
    app.add_middleware(BrowserOriginGuard, origins=origins)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(EngineError)
    async def _engine_error_handler(_request: Request, exc: EngineError):
        return JSONResponse(status_code=exc.http_status, content={"detail": str(exc), "code": exc.code})

    app.include_router(providers.router)
    app.include_router(model_pool.router)
    app.include_router(budgets.router)
    app.include_router(teams.router)
    app.include_router(projects.router)
    app.include_router(tasks.router)
    app.include_router(usage.router)
    app.include_router(quota.router)
    app.include_router(git_ext.router)
    app.include_router(terminal.router)
    app.include_router(extensions.router)
    app.include_router(capability.router)
    app.include_router(security.router)
    app.include_router(devtools_ext.router)
    app.include_router(harness.router)
    app.include_router(lifecycle.router)
    app.include_router(ws.router)

    @app.get("/api/health")
    async def health():
        from sqlalchemy import func, select

        from .models import Provider

        async with SessionLocal() as db:
            total = await db.scalar(select(func.count(Provider.id)))
            mock = await db.scalar(select(func.count(Provider.id)).where(Provider.is_mock.is_(True)))
        return {"status": "ok", "name": "QuotaForge", "version": settings.version,
                "providers": int(total or 0), "mock_providers": int(mock or 0),
                "bind": f"{settings.host}:{settings.port}"}

    dist_dir = Path(settings.frontend_dist) if settings.frontend_dist else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist_dir.is_dir() and (dist_dir / "index.html").is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/") or full_path == "api":
                return JSONResponse(status_code=404, content={"detail": "接口不存在"})
            candidate = (dist_dir / full_path).resolve()
            try:
                if full_path and dist_dir.resolve() in candidate.parents and candidate.is_file():
                    return FileResponse(str(candidate))
            except OSError:
                pass
            return FileResponse(str(dist_dir / "index.html"))

    else:
        @app.get("/", include_in_schema=False)
        async def root_info():
            return {"name": "QuotaForge", "version": settings.version,
                    "message": "前端尚未构建。开发模式请访问 Vite 端口 5173，或在 frontend 目录运行 npm run build 后重启后端；API 文档位于 /docs。"}

    return app


app = create_app()


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False, log_level=settings.log_level.lower())


if __name__ == "__main__":
    main()

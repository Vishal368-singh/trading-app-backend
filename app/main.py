
from contextlib import asynccontextmanager
import logging
from time import perf_counter

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from fastapi.openapi.utils import get_openapi
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.orm import selectinload
import app.db.model_registry
from app.db.session import AsyncSessionLocal
from app.core.config import settings
from app.api.v1.router import api_router
from app.modules.ra.engine.logging_setup import setup_ra_logging
from app.db.session import engine as db_engine
from app.modules.users.models import User
from app.modules.ra.instruments.logos import bind_request_origin, reset_request_origin
from app.modules.charts.cache import close_chart_cache, initialize_chart_cache
from app.core.security import decode_token
from uuid import UUID

@asynccontextmanager
async def lifespan(app):
    setup_ra_logging()
    await initialize_chart_cache()
    try:
        yield
    finally:
        await close_chart_cache()
        await db_engine.dispose()


api_log = logging.getLogger("app.api")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    debug=settings.DEBUG,
    lifespan=lifespan,
)

app.mount(
    "/static",
    StaticFiles(directory=Path(__file__).resolve().parent / "static"),
    name="static",
)


@app.middleware("http")
async def expose_request_origin_for_absolute_assets(request: Request, call_next):
    token = bind_request_origin(str(request.base_url))
    try:
        return await call_next(request)
    finally:
        reset_request_origin(token)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.CORS_ALLOW_ORIGINS.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def log_api_requests(request: Request, call_next):
    started = perf_counter()
    method = request.method
    path = request.url.path  # Exclude query strings, which may contain sensitive values.
    prefix = settings.API_V1_PREFIX.rstrip("/")
    public_auth_paths = {
        f"{prefix}/auth/signup",
        f"{prefix}/auth/login",
        f"{prefix}/auth/refresh",
        f"{prefix}/auth/forgot-password",
        f"{prefix}/auth/verify-otp",
        f"{prefix}/auth/reset-password",
    }
    admin_key_paths = {
        f"{prefix}/ra/admin",
        f"{prefix}/instruments/admin/search",
    }
    uses_admin_key = path in admin_key_paths or any(
        path.startswith(f"{admin_path}/") for admin_path in admin_key_paths
    )

    try:
        if path.startswith(f"{prefix}/") and path not in public_auth_paths and not uses_admin_key and method != "OPTIONS":
            authorization = request.headers.get("Authorization", "")
            scheme, separator, token = authorization.partition(" ")
            if not separator or scheme.lower() != "bearer" or not token.strip():
                response = JSONResponse(
                    status_code=401,
                    content={"detail": "A valid bearer access token is required."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
            else:
                try:
                    payload = decode_token(token.strip())
                    if payload.get("type") != "access":
                        raise ValueError("Not an access token")
                    user_id = UUID(payload.get("sub", ""))
                except (JWTError, ValueError, TypeError):
                    response = JSONResponse(
                        status_code=401,
                        content={"detail": "Invalid or expired access token."},
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                else:
                    async with AsyncSessionLocal() as db:
                        result = await db.execute(
                            select(User)
                            .options(selectinload(User.preferences))
                            .where(User.id == user_id, User.is_active.is_(True))
                        )
                        user = result.scalar_one_or_none()
                    if user is None:
                        response = JSONResponse(
                            status_code=401,
                            content={"detail": "Invalid or inactive user account."},
                            headers={"WWW-Authenticate": "Bearer"},
                        )
                    else:
                        request.state.authenticated_user = user
                        response = await call_next(request)
        else:
            response = await call_next(request)
    except Exception:
        duration_ms = (perf_counter() - started) * 1000
        api_log.exception("%s %s failed duration_ms=%.2f", method, path, duration_ms)
        raise

    duration_ms = (perf_counter() - started) * 1000
    message = "%s %s status=%d duration_ms=%.2f"
    if response.status_code >= 500:
        api_log.error(message, method, path, response.status_code, duration_ms)
    elif response.status_code >= 400:
        api_log.warning(message, method, path, response.status_code, duration_ms)
    else:
        api_log.info(message, method, path, response.status_code, duration_ms)
    return response


def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(
        title=app.title,
        version=app.version,
        routes=app.routes,
    )
    components = schema.setdefault("components", {})
    schemes = components.setdefault("securitySchemes", {})
    schemes.setdefault("BearerAuth", {"type": "http", "scheme": "bearer"})
    schemes.setdefault("AdminKeyAuth", {"type": "apiKey", "in": "header", "name": "X-Admin-Key"})
    prefix = settings.API_V1_PREFIX.rstrip("/")
    public_auth_paths = {
        f"{prefix}/auth/signup",
        f"{prefix}/auth/login",
        f"{prefix}/auth/refresh",
        f"{prefix}/auth/forgot-password",
        f"{prefix}/auth/verify-otp",
        f"{prefix}/auth/reset-password",
    }
    for path, methods in schema.get("paths", {}).items():
        if path.startswith(f"{prefix}/") and path not in public_auth_paths:
            for operation in methods.values():
                if isinstance(operation, dict):
                    operation["security"] = (
                        [{"AdminKeyAuth": []}]
                        if path.startswith(f"{prefix}/ra/admin/") or path == f"{prefix}/instruments/admin/search"
                        else [{"BearerAuth": []}]
                    )
    app.openapi_schema = schema
    return schema


app.openapi = custom_openapi


@app.get("/health", tags=["Health"])
async def health_check():
    return {
        "status": "healthy",
        "application": settings.APP_NAME,
        "environment": settings.APP_ENV,
    }


app.include_router(
    api_router,
    prefix=settings.API_V1_PREFIX,
)

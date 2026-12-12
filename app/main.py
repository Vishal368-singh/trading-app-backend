
from contextlib import asynccontextmanager
import logging
from time import perf_counter

from fastapi import FastAPI, Request
import app.db.model_registry
from app.core.config import settings
from app.api.v1.router import api_router
from app.modules.ra.engine.logging_setup import setup_ra_logging
from app.modules.ra.engine.scheduler import get_engine

@asynccontextmanager
async def lifespan(app):
    setup_ra_logging()          # <-- first line
    engine = get_engine()
    await engine.start()
    yield
    await engine.stop()


api_log = logging.getLogger("app.api")


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    debug=settings.DEBUG,
    lifespan=lifespan,
)


@app.middleware("http")
async def log_api_requests(request: Request, call_next):
    started = perf_counter()
    method = request.method
    path = request.url.path  # Exclude query strings, which may contain sensitive values.
    try:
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

"""Production entry point for the HTTP API process only."""
import uvicorn

from app.core.config import settings


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=settings.SERVER_HOST,
        port=settings.PORT,
        workers=1,
        reload=False,
    )

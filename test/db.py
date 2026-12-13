"""Read-only database connectivity check using the project .env settings."""
import asyncio

from sqlalchemy import text

from app.db.session import engine


async def main():
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        print("Database connection OK")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

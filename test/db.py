import asyncio
import asyncpg

async def main():
    conn = await asyncpg.connect(
        host="189.72.179.174",
        port=5432,
        database="trading_db",
        user="trading_user",
        password="TradingDB@2026Bold"
    )
    print("SUCCESS")
    await conn.close()

asyncio.run(main())
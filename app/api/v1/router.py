
from fastapi import APIRouter
from app.modules.auth.router import router as auth_router
from app.modules.users.router import router as user_router
from app.modules.ra.instruments.router import router as instruments_router
from app.modules.ra.engine.admin_router import router as admin_router 
from app.modules.subscriptions.router import router as subscriptions_router
from app.modules.subscriptions.admin_router import router as subscription_admin_router
from app.modules.scanner.router import router as scanner_router
from app.modules.algo.router import router as algo_router
from app.modules.home.router import router as home_router
from app.modules.watchlists.router import router as watchlists_router
from app.modules.watchlists.admin_router import router as watchlists_admin_router
from app.modules.charts.router import router as charts_router
from app.modules.paper_trading.router import router as paper_trading_router
from app.modules.portfolio_journal.router import router as portfolio_journal_router
from app.modules.alerts.router import router as alerts_router
from app.modules.notifications.router import router as notifications_router

api_router = APIRouter()

# --- Core & Authentication ---
api_router.include_router(auth_router)
api_router.include_router(user_router)
api_router.include_router(home_router)

# --- Market Data & Analysis ---
api_router.include_router(instruments_router)
api_router.include_router(charts_router)
api_router.include_router(watchlists_router)
api_router.include_router(scanner_router)

# --- Trading & Execution ---
api_router.include_router(algo_router)
api_router.include_router(paper_trading_router)
api_router.include_router(portfolio_journal_router)

# --- Engagement & Billing ---
api_router.include_router(alerts_router)
api_router.include_router(notifications_router)
api_router.include_router(subscriptions_router)

# --- Administration ---
api_router.include_router(admin_router)
api_router.include_router(subscription_admin_router)
api_router.include_router(watchlists_admin_router)
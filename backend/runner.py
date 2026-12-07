"""Backend runner: Telegram Bot + FastAPI Mini App together."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api_routes import router as mini_api_router
from config.settings import get_settings

# Bot app import (teri root file)
try:
    from hellootp import build_application, start_bot_async, stop_bot_async
except ImportError:
    build_application = None
    start_bot_async = None
    stop_bot_async = None

logger = logging.getLogger("KohliRunner")
logging.basicConfig(level=logging.INFO)
SETTINGS = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    bot_app = None
    if build_application:
        try:
            bot_app = build_application()
            await start_bot_async(bot_app)
            logger.info("Telegram bot started inside FastAPI lifespan.")
        except Exception as e:
            logger.error(f"Bot start failed: {e}")
    yield
    if bot_app and stop_bot_async:
        await stop_bot_async(bot_app)
        logger.info("Telegram bot stopped.")


app = FastAPI(title="Kohli OTP Panel", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(mini_api_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "KohliOTPPanel"}


def run():
    uvicorn.run(
        "backend.runner:app",
        host="0.0.0.0",
        port=8080,
        reload=False,
    )


if __name__ == "__main__":
    run()

"""Single-service unified runner for KOHLI OTP Mini App backend + Telegram bot."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import os
import secrets
import signal
import socket
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from aiohttp import web

from backend.server import RUNTIME_STATUS_KEY, create_app
from backend.sms_watcher import sms_watcher_loop  # 🆕 NEW IMPORT
from config.settings import PROJECT_ROOT, Settings, get_settings

logger = logging.getLogger("KohliUnifiedRunner")

_BOT_MODULE_CACHE: Any = None


def load_bot_module() -> Any:
    """Import hellootp(1).py safely by file path while avoiding duplicate loads."""
    global _BOT_MODULE_CACHE
    if _BOT_MODULE_CACHE is not None:
        return _BOT_MODULE_CACHE
    bot_path = PROJECT_ROOT / "hellootp(1).py"
    if not bot_path.is_file():
        raise FileNotFoundError(f"Bot entrypoint not found: {bot_path}")
    spec = importlib.util.spec_from_file_location("kohli_bot_runtime", str(bot_path))
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not create module spec for {bot_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kohli_bot_runtime"] = mod
    spec.loader.exec_module(mod)
    _BOT_MODULE_CACHE = mod
    return mod


async def _supervise_bot(
    bot_mod: Any,
    settings: Settings,
    runtime_status: Dict[str, Any],
    stop_event: asyncio.Event,
    *,
    instance_id: str,
    lease_ttl_seconds: int = 35,
    lease_renew_interval: int = 12,
    start_fn: Any = None,
    stop_fn: Any = None,
    build_fn: Any = None,
) -> None:
    """Supervise Telegram bot polling with distributed lease lock and crash recovery."""
    db = bot_mod.shared_db
    build_app = build_fn or bot_mod.build_application
    start_bot = start_fn or bot_mod.start_bot_async
    stop_bot = stop_fn or bot_mod.stop_bot_async

    if not settings.bot_token:
        runtime_status["bot_running"] = False
        runtime_status["bot_status"] = "missing_bot_token"
        logger.warning("BOT_TOKEN is not set; web server stays online without Telegram bot polling.")
        await stop_event.wait()
        return

    while not stop_event.is_set():
        bot_app = None
        lease_held = False
        restart_requested = asyncio.Event()

        try:
            if not db.try_acquire_polling_lease(instance_id, ttl_seconds=lease_ttl_seconds):
                runtime_status["bot_running"] = False
                runtime_status["bot_status"] = "waiting_lease"
                logger.info("Polling lease held by another instance; waiting before starting bot...")
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    continue
                break

            lease_held = True
            runtime_status["bot_status"] = "starting"
            bot_app = build_app(token=settings.bot_token, close_db_on_shutdown=False)

            def _on_polling_error(exc: Exception) -> None:
                logger.error("Telegram polling error: %s", exc, exc_info=exc)
                if "conflict" in str(exc).lower() or type(exc).__name__ == "Conflict":
                    runtime_status["bot_status"] = "conflict_restarting"
                    restart_requested.set()

            await start_bot(bot_app, error_callback=_on_polling_error)
            runtime_status["bot_running"] = True
            runtime_status["bot_status"] = "polling"
            logger.info("Bot polling active under instance_id=%s", instance_id)

            while not stop_event.is_set() and not restart_requested.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=float(lease_renew_interval))
                    break
                except asyncio.TimeoutError:
                    if restart_requested.is_set():
                        break
                    renewed = db.try_acquire_polling_lease(
                        instance_id, ttl_seconds=lease_ttl_seconds
                    )
                    if not renewed:
                        logger.warning("Lost polling lease; pausing bot polling safely.")
                        runtime_status["bot_status"] = "lease_lost"
                        break
                    if getattr(bot_app, "updater", None) is not None and not bot_app.updater.running:
                        logger.warning("Bot updater stopped unexpectedly; restarting bot polling.")
                        runtime_status["bot_status"] = "restarting"
                        break

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Telegram bot supervisor caught error (web server stays online): %s", exc)
            runtime_status["bot_running"] = False
            runtime_status["bot_status"] = f"error: {type(exc).__name__}"
        finally:
            runtime_status["bot_running"] = False
            if bot_app is not None:
                await stop_bot(bot_app, close_db=False)
            if lease_held:
                try:
                    db.release_polling_lease(instance_id)
                except Exception as exc:
                    logger.warning("Could not release polling lease: %s", exc)

        if not stop_event.is_set():
            runtime_status["bot_status"] = "backoff_retry"
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                pass


async def run_combined_service(
    *,
    settings: Optional[Settings] = None,
    enable_signal_handlers: bool = True,
    external_stop_event: Optional[asyncio.Event] = None,
    port_override: Optional[int] = None,
    start_bot_fn: Any = None,
    stop_bot_fn: Any = None,
    build_bot_fn: Any = None,
) -> None:
    """Start aiohttp web server and supervised Telegram bot in one asyncio service."""
    cfg = settings or get_settings()
    bot_mod = load_bot_module()
    db = bot_mod.shared_db

    runtime_status: Dict[str, Any] = {
        "mode": "combined",
        "bot_running": False,
        "bot_status": "starting",
    }
    app = create_app(settings=cfg, db=db)
    app[RUNTIME_STATUS_KEY] = runtime_status

    runner = web.AppRunner(app, access_log=logger)
    await runner.setup()

    bind_port = port_override if port_override is not None else cfg.miniapp_port
    site = web.TCPSite(runner, cfg.miniapp_host, bind_port)
    await site.start()
    logger.info("Mini App web server listening on http://%s:%s", cfg.miniapp_host, bind_port)

    stop_event = external_stop_event or asyncio.Event()
    if enable_signal_handlers:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except NotImplementedError:
                pass

    instance_id = f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(4)}"
    bot_task = asyncio.create_task(
        _supervise_bot(
            bot_mod,
            cfg,
            runtime_status,
            stop_event,
            instance_id=instance_id,
            start_fn=start_bot_fn,
            stop_fn=stop_bot_fn,
            build_fn=build_bot_fn,
        )
    )

    # 🆕 SMS watcher task (har 2 min mein fresh messages pull karega)
    sms_task = asyncio.create_task(sms_watcher_loop(db, cfg, stop_event))

    try:
        await stop_event.wait()
    finally:
        logger.info("Graceful shutdown initiated for combined service...")
        stop_event.set()

        if not bot_task.done():
            try:
                await asyncio.wait_for(bot_task, timeout=15.0)
            except asyncio.TimeoutError:
                bot_task.cancel()
                await asyncio.gather(bot_task, return_exceptions=True)

        # 🆕 SMS watcher cancel (fixed indentation)
        if sms_task and not sms_task.done():
            sms_task.cancel()
            await asyncio.gather(sms_task, return_exceptions=True)

        await runner.cleanup()
        db.close()
        logger.info("Combined service shut down cleanly.")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        asyncio.run(run_combined_service())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

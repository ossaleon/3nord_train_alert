import asyncio
import logging
import signal
import sys
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from . import config
from .gtfs_static import get_gtfs_data
from .monitor import get_monitor
from .telegram_bot import get_bot

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger(__name__)


class S2BotApp:
    """Main application class for S2 train monitor bot."""

    def __init__(self):
        self.bot = get_bot()
        self.monitor = get_monitor()
        self.scheduler = AsyncIOScheduler()
        self._shutdown_event = asyncio.Event()

    async def startup(self) -> None:
        """Initialize and start all components."""
        logger.info("Starting S2 Train Monitor Bot...")

        # Load GTFS static data
        logger.info("Loading GTFS static data...")
        gtfs_data = get_gtfs_data()
        logger.info(
            f"Loaded {len(gtfs_data.s2_trips)} S2 trips "
            f"({len([t for t in gtfs_data.s2_trips.values() if t.direction == 'to_milano'])} to Milano, "
            f"{len([t for t in gtfs_data.s2_trips.values() if t.direction == 'to_varedo'])} to Varedo)"
        )

        # Set up Telegram bot
        await self.bot.setup()
        await self.bot.start()

        # Set up scheduler
        self._setup_scheduler()
        self.scheduler.start()

        logger.info("S2 Train Monitor Bot started successfully")

        # Send startup notification if configured
        if config.TELEGRAM_CHAT_ID:
            milano_start = f"{config.MILANO_MONITOR_START_HOUR:02d}:{config.MILANO_MONITOR_START_MIN:02d}"
            milano_end = f"{config.MILANO_MONITOR_END_HOUR:02d}:{config.MILANO_MONITOR_END_MIN:02d}"
            varedo_start = f"{config.VAREDO_MONITOR_START_HOUR:02d}:{config.VAREDO_MONITOR_START_MIN:02d}"
            varedo_end = f"{config.VAREDO_MONITOR_END_HOUR:02d}:{config.VAREDO_MONITOR_END_MIN:02d}"
            await self.bot.send_message(
                "🚆 S2 Train Monitor avviato!\n\n"
                f"Monitoraggio:\n"
                f"• → Milano: {milano_start} - {milano_end}\n"
                f"• → Varedo: {varedo_start} - {varedo_end}"
            )

    def _setup_scheduler(self) -> None:
        """Set up the polling scheduler."""
        # Main monitoring job
        self.scheduler.add_job(
            self._check_trains_job,
            IntervalTrigger(seconds=config.POLL_INTERVAL_SECONDS),
            id="check_trains",
            name="Check trains for delays/cancellations",
            replace_existing=True,
        )

        # Cleanup job (runs daily at 3 AM)
        self.scheduler.add_job(
            self._cleanup_job,
            "cron",
            hour=3,
            minute=0,
            id="cleanup",
            name="Clean up old notification states",
            replace_existing=True,
        )

        logger.info(
            f"Scheduler configured: polling every {config.POLL_INTERVAL_SECONDS}s"
        )

    async def _check_trains_job(self) -> None:
        """Scheduled job to check trains."""
        try:
            alerts = await self.monitor.check_trains()
            if alerts:
                logger.info(f"Generated {len(alerts)} alerts")
        except Exception as e:
            logger.error(f"Error in check_trains job: {e}", exc_info=True)

    async def _cleanup_job(self) -> None:
        """Scheduled job to clean up old states."""
        try:
            self.monitor.cleanup_old_states()
        except Exception as e:
            logger.error(f"Error in cleanup job: {e}", exc_info=True)

    async def shutdown(self) -> None:
        """Gracefully shut down all components."""
        logger.info("Shutting down S2 Train Monitor Bot...")

        # Stop scheduler
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

        # Stop bot
        await self.bot.stop()

        # Close ViaggiaTreno client
        from .viaggiatreno import get_viaggiatreno_client
        await get_viaggiatreno_client().close()

        logger.info("Shutdown complete")

    async def run(self) -> None:
        """Run the application until shutdown signal."""
        await self.startup()

        # Wait for shutdown signal
        await self._shutdown_event.wait()

        await self.shutdown()

    def request_shutdown(self) -> None:
        """Request application shutdown."""
        self._shutdown_event.set()


async def main() -> None:
    """Main entry point."""
    app = S2BotApp()

    # Set up signal handlers
    loop = asyncio.get_running_loop()

    def signal_handler():
        logger.info("Received shutdown signal")
        app.request_shutdown()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, signal_handler)

    await app.run()


if __name__ == "__main__":
    asyncio.run(main())

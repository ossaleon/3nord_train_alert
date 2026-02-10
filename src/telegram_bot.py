import logging
from functools import wraps
from typing import Optional, Callable

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from . import config
from .auth import get_auth
from .monitor import get_monitor, AlertInfo

logger = logging.getLogger(__name__)


def require_auth(func: Callable) -> Callable:
    """Decorator to require user authorization for a command."""
    @wraps(func)
    async def wrapper(self, update: Update, context: ContextTypes.DEFAULT_TYPE):
        user_id = update.effective_user.id
        auth = get_auth()

        if not auth.is_authorized(user_id):
            await update.message.reply_text(
                "Ao che cazzo voi, devi mette prima er codice giusto.\n"
                "Usa /activate <passcode> pe attiva er bot."
            )
            return

        return await func(self, update, context)
    return wrapper


class TelegramBot:
    """Telegram bot for S2 train notifications."""

    def __init__(self):
        self.app: Optional[Application] = None
        self.monitor = get_monitor()
        self.auth = get_auth()

    async def setup(self) -> None:
        """Set up the Telegram bot."""
        if not config.TELEGRAM_BOT_TOKEN:
            logger.warning("Telegram bot token not configured")
            return

        self.app = (
            Application.builder()
            .token(config.TELEGRAM_BOT_TOKEN)
            .build()
        )

        # Add handlers
        self.app.add_handler(CommandHandler("start", self.cmd_start))
        self.app.add_handler(CommandHandler("activate", self.cmd_activate))
        self.app.add_handler(CommandHandler("milano", self.cmd_milano))
        self.app.add_handler(CommandHandler("varedo", self.cmd_varedo))
        self.app.add_handler(CommandHandler("status", self.cmd_status))
        self.app.add_handler(CommandHandler("help", self.cmd_help))

        # Handle any text message
        self.app.add_handler(
            MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_message)
        )

        # Set up monitor callback
        self.monitor.set_notify_callback(self.send_alert)

        logger.info("Telegram bot set up successfully")

    async def start(self) -> None:
        """Start the bot (non-blocking, for use with scheduler)."""
        if self.app:
            await self.app.initialize()
            await self.app.start()
            await self.app.updater.start_polling()
            logger.info("Telegram bot started")

    async def stop(self) -> None:
        """Stop the bot."""
        if self.app:
            await self.app.updater.stop()
            await self.app.stop()
            await self.app.shutdown()
            logger.info("Telegram bot stopped")

    async def send_alert(self, alert: AlertInfo) -> None:
        """Send an alert notification to all authorized users."""
        if not self.app:
            logger.warning("Cannot send alert: bot not initialized")
            return

        # Add emoji based on alert type
        if alert.alert_type == "cancellation":
            emoji = "🚫"
        elif alert.alert_type == "delay_increase":
            emoji = "⏰"
        else:
            emoji = "⚠️"

        message = f"{emoji} {alert.message}"

        # Send to all authorized users
        for user_id in self.auth.get_authorized_users():
            try:
                await self.app.bot.send_message(
                    chat_id=user_id,
                    text=message,
                )
            except Exception as e:
                logger.error(f"Failed to send alert to {user_id}: {e}")

        logger.info(f"Sent alert: {alert.alert_type} for {alert.trip_name}")

    async def send_message(self, text: str, chat_id: str = None) -> None:
        """Send a message to a chat or all authorized users."""
        if not self.app:
            return

        if chat_id:
            try:
                await self.app.bot.send_message(chat_id=chat_id, text=text)
            except Exception as e:
                logger.error(f"Failed to send message: {e}")
        else:
            # Send to all authorized users
            for user_id in self.auth.get_authorized_users():
                try:
                    await self.app.bot.send_message(chat_id=user_id, text=text)
                except Exception as e:
                    logger.error(f"Failed to send message to {user_id}: {e}")

    # Command handlers

    async def cmd_start(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /start command."""
        user = update.effective_user
        user_id = user.id
        is_authorized = self.auth.is_authorized(user_id)

        if is_authorized:
            message = (
                f"Bellaaa {user.first_name}! 👋\n\n"
                f"sei gia apparecchiato per usa er bot\n\n"
                f"co sto coso poi fa:\n"
                f"/milano - Prossimi treni Varedo → Milano\n"
                f"/varedo - Prossimi treni Milano → Varedo\n"
                f"/status - Entrambe le direzioni\n"
                f"/help - Mostra aiuto"
            )
        else:
            message = (
                f"Bellaaaaa {user.first_name}! 👋\n\n"
                f"So er bot pe monitora qua merda de S2 Trenord.\n\n"
                f"Pe attiva er bot, usa:\n"
                f"/activate <passcode>\n\n"
                f"Chiedi er codice a Oss (magari offrije qualcosa).\n\n"
            )

        await update.message.reply_text(message)

    async def cmd_activate(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /activate command - authorize user with passcode."""
        user = update.effective_user
        user_id = user.id

        # Check if already authorized
        if self.auth.is_authorized(user_id):
            await update.message.reply_text(
                "Ao sei gia autorizzato non scassa la minchia\n"
                "se non ce capisci ncazzo usa /help."
            )
            return

        # Get passcode from command arguments
        if not context.args:
            await update.message.reply_text(
                "Uso: /activate <passcode>\n"
                "Esempio: /activate miopasscode123"
            )
            return

        passcode = context.args[0]

        # Verify passcode
        if self.auth.verify_passcode(passcode):
            self.auth.authorize(user_id)
            await update.message.reply_text(
                f"ennamoooooo! 🎉\n\n"
                f"tariveranno messaggi automatici pe ritardi e cancellazioni.\n\n"
                f"co sto coso poi fa:\n"
                f"/milano - Prossimi treni Varedo → Milano\n"
                f"/varedo - Prossimi treni Milano → Varedo\n"
                f"/status - Entrambe le direzioni\n"
                f"/help - Mostra aiuto"
            )
            logger.info(f"User {user_id} ({user.first_name}) activated the bot")
        else:
            await update.message.reply_text(
                "acazzaroooo.\n"
                "er codice e sbajato, sparisci prima che te vengo a pija."
            )
            logger.warning(f"User {user_id} tried invalid passcode")

    @require_auth
    async def cmd_help(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /help command."""
        # Format monitoring windows
        milano_start = f"{config.MILANO_MONITOR_START_HOUR:02d}:{config.MILANO_MONITOR_START_MIN:02d}"
        milano_end = f"{config.MILANO_MONITOR_END_HOUR:02d}:{config.MILANO_MONITOR_END_MIN:02d}"
        varedo_start = f"{config.VAREDO_MONITOR_START_HOUR:02d}:{config.VAREDO_MONITOR_START_MIN:02d}"
        varedo_end = f"{config.VAREDO_MONITOR_END_HOUR:02d}:{config.VAREDO_MONITOR_END_MIN:02d}"

        message = (
            "🚆 Bot S2 Trenord - er mejo bot pe sta merda de treni\n\n"
            "Sto coso monitora la S2 tra Varedo e Milano P.ta Garibaldi.\n\n"
            "Comandi che poi usa:\n"
            "/milano - Treni Varedo → Milano\n"
            "/varedo - Treni Milano → Varedo\n"
            "/status - Tutte e due le direzioni\n"
            "/activate <codice> - Pe attiva n'amico\n\n"
            "Te mando messaggi automatici pe:\n"
            f"• Ritardi de {config.DELAY_THRESHOLD_MINUTES}+ minuti\n"
            "• Cancellazioni (succede spesso co sti infami)\n"
            "• Quanno er ritardo aumenta de brutto\n\n"
            "Orari che sto a controlla:\n"
            f"• → Milano: {milano_start} - {milano_end}\n"
            f"• → Varedo: {varedo_start} - {varedo_end}"
        )

        await update.message.reply_text(message)

    @require_auth
    async def cmd_milano(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /milano command - trains to Milano."""
        await self._send_direction_status(update, "to_milano")

    @require_auth
    async def cmd_varedo(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /varedo command - trains to Varedo."""
        await self._send_direction_status(update, "to_varedo")

    @require_auth
    async def cmd_status(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle /status command - both directions."""
        # Milano direction
        message = "🚆 Varedo → Milano P.ta Garibaldi\n"
        message += await self._format_status("to_milano")
        message += "\n\n"

        # Varedo direction
        message += "🚆 Milano P.ta Garibaldi → Varedo\n"
        message += await self._format_status("to_varedo")

        await update.message.reply_text(message)

    async def _send_direction_status(
        self, update: Update, direction: str
    ) -> None:
        """Send status for a specific direction."""
        if direction == "to_milano":
            header = "🚆 Varedo → Milano P.ta Garibaldi"
        else:
            header = "🚆 Milano P.ta Garibaldi → Varedo"

        message = f"{header}\n"
        message += await self._format_status(direction)

        await update.message.reply_text(message)

    async def _format_status(self, direction: str) -> str:
        """Format train status for display."""
        try:
            statuses = await self.monitor.get_status(direction)

            if not statuses:
                return "Nessun treno programmato"

            lines = []
            for status in statuses:
                emoji = ""
                if status.is_cancelled:
                    emoji = "🚫 "
                elif status.delay_minutes >= config.DELAY_THRESHOLD_MINUTES:
                    emoji = "⚠️ "

                lines.append(f"{emoji}{status.format_status()}")

            return "\n".join(lines)

        except Exception as e:
            logger.error(f"Error getting status: {e}")
            return "Errore nel recupero dei dati"

    async def handle_message(
        self, update: Update, context: ContextTypes.DEFAULT_TYPE
    ) -> None:
        """Handle text messages."""
        user_id = update.effective_user.id

        if self.auth.is_authorized(user_id):
            await update.message.reply_text(
                "mica so na pischella che me scrivi i messaggini."
            )
        else:
            await update.message.reply_text(
                "ao devi da attiva er bot:\n"
                "usa /activate <passcode>"
            )


# Global instance
_bot: Optional[TelegramBot] = None


def get_bot() -> TelegramBot:
    """Get the global bot instance."""
    global _bot
    if _bot is None:
        _bot = TelegramBot()
    return _bot

import os
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Base paths
PROJECT_ROOT = Path(__file__).parent.parent
DATA_DIR = PROJECT_ROOT / "data"
GTFS_DIR = DATA_DIR / "gtfs"

# Telegram configuration
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# Bot authentication
BOT_PASSCODE = os.getenv("BOT_PASSCODE", "")  # Passcode to activate the bot
AUTHORIZED_USERS_FILE = DATA_DIR / "authorized_users.json"

# ViaggiaTreno API configuration
VIAGGIATRENO_BASE_URL = "http://www.viaggiatreno.it/infomobilita/resteasy/viaggiatreno"

# Monitoring configuration
DELAY_THRESHOLD_MINUTES = int(os.getenv("DELAY_THRESHOLD_MINUTES", "5"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "180"))

# Direction-specific monitoring windows (HH:MM format)
def _parse_time(time_str: str, default_hour: int, default_min: int) -> tuple[int, int]:
    """Parse time string HH:MM into (hour, minute) tuple."""
    try:
        parts = time_str.split(":")
        return int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        return default_hour, default_min

# To Milano monitoring window
_milano_start = os.getenv("MILANO_MONITOR_START", "07:00")
_milano_end = os.getenv("MILANO_MONITOR_END", "10:00")
MILANO_MONITOR_START_HOUR, MILANO_MONITOR_START_MIN = _parse_time(_milano_start, 7, 0)
MILANO_MONITOR_END_HOUR, MILANO_MONITOR_END_MIN = _parse_time(_milano_end, 10, 0)

# To Varedo monitoring window
_varedo_start = os.getenv("VAREDO_MONITOR_START", "16:30")
_varedo_end = os.getenv("VAREDO_MONITOR_END", "19:30")
VAREDO_MONITOR_START_HOUR, VAREDO_MONITOR_START_MIN = _parse_time(_varedo_start, 16, 30)
VAREDO_MONITOR_END_HOUR, VAREDO_MONITOR_END_MIN = _parse_time(_varedo_end, 19, 30)

# S2 Line configuration
S2_ROUTE_ID = "S2"
VAREDO_STOP_ID = "S01084"
GARIBALDI_STOP_ID = "S01647"  # Milano Porta Garibaldi Passante

# Station names for display
STATION_NAMES = {
    VAREDO_STOP_ID: "Varedo",
    GARIBALDI_STOP_ID: "Milano P.ta Garibaldi",
}

# Timezone
TIMEZONE = "Europe/Rome"

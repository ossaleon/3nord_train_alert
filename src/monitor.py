import logging
from dataclasses import dataclass
from datetime import datetime, date, time
from typing import Optional, Callable, Awaitable

import pytz

from . import config
from .gtfs_static import get_gtfs_data, S2Trip
from .viaggiatreno import get_viaggiatreno_client, TrainDeparture

logger = logging.getLogger(__name__)


@dataclass
class TrainStatus:
    """Status of a train."""
    trip_id: str
    trip_name: str
    direction: str
    scheduled_departure: time
    scheduled_arrival: time
    delay_minutes: int = 0
    is_cancelled: bool = False
    has_alert: bool = False
    alert_text: str = ""
    platform: str = ""

    @property
    def actual_departure(self) -> time:
        """Estimated actual departure time."""
        if self.is_cancelled:
            return self.scheduled_departure
        dt = datetime.combine(date.today(), self.scheduled_departure)
        from datetime import timedelta
        dt += timedelta(minutes=self.delay_minutes)
        return dt.time()

    def format_status(self) -> str:
        """Format status for display."""
        dep_str = self.scheduled_departure.strftime("%H:%M")
        arr_str = self.scheduled_arrival.strftime("%H:%M")

        if self.is_cancelled:
            return f"CANCELLATO {dep_str} -> {arr_str}"
        elif self.delay_minutes >= config.DELAY_THRESHOLD_MINUTES:
            return f"{dep_str} -> {arr_str} (+{self.delay_minutes} min)"
        else:
            return f"{dep_str} -> {arr_str}"


@dataclass
class AlertInfo:
    """Information about a delay or cancellation to notify."""
    trip_id: str
    trip_name: str
    direction: str
    alert_type: str  # "delay", "cancellation", "delay_increase"
    delay_minutes: int
    scheduled_time: time
    message: str


class TrainMonitor:
    """Monitors S2 trains for delays and cancellations."""

    def __init__(self):
        self.gtfs_data = get_gtfs_data()
        self.vt_client = get_viaggiatreno_client()
        self.tz = pytz.timezone(config.TIMEZONE)

        # Track notified alerts to avoid duplicates
        # Key: (train_number, date) -> last notified delay/cancellation state
        self._notified_states: dict[tuple[str, date], tuple[int, bool]] = {}

        # Callback for sending notifications
        self._notify_callback: Optional[Callable[[AlertInfo], Awaitable[None]]] = None

    def set_notify_callback(
        self, callback: Callable[[AlertInfo], Awaitable[None]]
    ) -> None:
        """Set the callback for sending notifications."""
        self._notify_callback = callback

    def _now(self) -> datetime:
        """Get current datetime in local timezone."""
        return datetime.now(self.tz)

    def is_milano_monitoring_active(self) -> bool:
        """Check if monitoring for Milano direction is active (7:00-10:00)."""
        now = self._now()
        current_minutes = now.hour * 60 + now.minute
        start_minutes = config.MILANO_MONITOR_START_HOUR * 60 + config.MILANO_MONITOR_START_MIN
        end_minutes = config.MILANO_MONITOR_END_HOUR * 60 + config.MILANO_MONITOR_END_MIN
        return start_minutes <= current_minutes < end_minutes

    def is_varedo_monitoring_active(self) -> bool:
        """Check if monitoring for Varedo direction is active (16:30-19:30)."""
        now = self._now()
        current_minutes = now.hour * 60 + now.minute
        start_minutes = config.VAREDO_MONITOR_START_HOUR * 60 + config.VAREDO_MONITOR_START_MIN
        end_minutes = config.VAREDO_MONITOR_END_HOUR * 60 + config.VAREDO_MONITOR_END_MIN
        return start_minutes <= current_minutes < end_minutes

    def is_any_monitoring_active(self) -> bool:
        """Check if any monitoring window is active."""
        return self.is_milano_monitoring_active() or self.is_varedo_monitoring_active()

    async def check_trains(self) -> list[AlertInfo]:
        """Check trains and return any alerts that should be sent."""
        alerts_to_send = []
        today = self._now().date()

        # Check Milano direction (7:00-10:00)
        if self.is_milano_monitoring_active():
            logger.debug("Checking trains to Milano...")
            milano_alerts = await self._check_direction("to_milano", today)
            alerts_to_send.extend(milano_alerts)

        # Check Varedo direction (16:30-19:30)
        if self.is_varedo_monitoring_active():
            logger.debug("Checking trains to Varedo...")
            varedo_alerts = await self._check_direction("to_varedo", today)
            alerts_to_send.extend(varedo_alerts)

        if not self.is_any_monitoring_active():
            logger.debug("Outside all monitoring windows, skipping check")

        # Send notifications if callback is set
        if self._notify_callback:
            for alert in alerts_to_send:
                try:
                    await self._notify_callback(alert)
                except Exception as e:
                    logger.error(f"Error sending notification: {e}")

        return alerts_to_send

    async def _check_direction(self, direction: str, today: date) -> list[AlertInfo]:
        """Check trains for a specific direction."""
        alerts = []

        # Determine station to check
        if direction == "to_milano":
            station_code = config.VAREDO_STOP_ID
            dest_filter = "ROGOREDO"  # S2 southbound goes to Milano Rogoredo
        else:
            station_code = config.GARIBALDI_STOP_ID
            dest_filter = "SEVESO"  # S2 northbound goes to Seveso/Mariano

        # Get real-time departures from ViaggiaTreno
        departures = await self.vt_client.get_s2_departures_with_delays(
            station_code, dest_filter
        )

        for dep in departures:
            alert = self._check_alert_needed(dep, direction, today)
            if alert:
                alerts.append(alert)

        return alerts

    def _check_alert_needed(
        self,
        departure: TrainDeparture,
        direction: str,
        today: date,
    ) -> Optional[AlertInfo]:
        """Check if an alert should be sent for this departure."""
        train_key = (departure.train_number, today)
        prev_state = self._notified_states.get(train_key)

        prev_delay = prev_state[0] if prev_state else 0
        prev_cancelled = prev_state[1] if prev_state else False

        dep_time = departure.scheduled_time.time()
        direction_text = "Milano" if direction == "to_milano" else "Varedo"

        alert = None

        # Check for new cancellation
        if departure.is_cancelled and not prev_cancelled:
            alert = AlertInfo(
                trip_id=departure.train_number,
                trip_name=f"S2 - {departure.train_number}",
                direction=direction,
                alert_type="cancellation",
                delay_minutes=0,
                scheduled_time=dep_time,
                message=(
                    f"CANCELLATO: Treno S2 {departure.train_number} "
                    f"delle {dep_time.strftime('%H:%M')} "
                    f"direzione {direction_text}"
                ),
            )

        # Check for new delay or significant increase
        elif departure.delay_minutes >= config.DELAY_THRESHOLD_MINUTES:
            if prev_delay < config.DELAY_THRESHOLD_MINUTES:
                # New delay above threshold
                alert = AlertInfo(
                    trip_id=departure.train_number,
                    trip_name=f"S2 - {departure.train_number}",
                    direction=direction,
                    alert_type="delay",
                    delay_minutes=departure.delay_minutes,
                    scheduled_time=dep_time,
                    message=(
                        f"RITARDO: Treno S2 {departure.train_number} "
                        f"delle {dep_time.strftime('%H:%M')} "
                        f"direzione {direction_text} "
                        f"ha {departure.delay_minutes} minuti di ritardo"
                    ),
                )
            elif departure.delay_minutes >= prev_delay + 5:
                # Significant delay increase (5+ min more)
                alert = AlertInfo(
                    trip_id=departure.train_number,
                    trip_name=f"S2 - {departure.train_number}",
                    direction=direction,
                    alert_type="delay_increase",
                    delay_minutes=departure.delay_minutes,
                    scheduled_time=dep_time,
                    message=(
                        f"RITARDO AUMENTATO: Treno S2 {departure.train_number} "
                        f"delle {dep_time.strftime('%H:%M')} "
                        f"direzione {direction_text} "
                        f"ora ha {departure.delay_minutes} minuti di ritardo "
                        f"(prima: {prev_delay} min)"
                    ),
                )

        # Update state
        if alert or departure.delay_minutes > 0 or departure.is_cancelled:
            self._notified_states[train_key] = (departure.delay_minutes, departure.is_cancelled)

        return alert

    async def get_status(self, direction: str) -> list[TrainStatus]:
        """Get current status of trains for a direction."""
        now = self._now()
        today = now.date()
        current_time = now.time()

        # Determine station to check
        if direction == "to_milano":
            station_code = config.VAREDO_STOP_ID
            dest_filter = "ROGOREDO"  # S2 southbound goes to Milano Rogoredo
        else:
            station_code = config.GARIBALDI_STOP_ID
            dest_filter = "SEVESO"  # S2 northbound goes to Seveso/Mariano

        # Get real-time departures from ViaggiaTreno
        departures = await self.vt_client.get_s2_departures_with_delays(
            station_code, dest_filter
        )

        # Also get static schedule for arrival times
        static_trips = self.gtfs_data.get_next_trips(direction, today, current_time, limit=10)

        # Build status list
        statuses = []
        for dep in departures[:5]:  # Limit to 5
            dep_time = dep.scheduled_time.time()

            # Try to find matching static trip for arrival time
            arr_time = None
            for trip in static_trips:
                trip_dep = trip.get_departure_time(direction)
                if trip_dep and abs(
                    (datetime.combine(today, trip_dep) - datetime.combine(today, dep_time)).total_seconds()
                ) < 300:  # Within 5 minutes
                    arr_time = trip.get_arrival_time(direction)
                    break

            if arr_time is None:
                # Estimate arrival (about 26 minutes journey)
                from datetime import timedelta
                arr_dt = datetime.combine(today, dep_time) + timedelta(minutes=26)
                arr_time = arr_dt.time()

            status = TrainStatus(
                trip_id=dep.train_number,
                trip_name=f"S2 - {dep.train_number}",
                direction=direction,
                scheduled_departure=dep_time,
                scheduled_arrival=arr_time,
                delay_minutes=dep.delay_minutes,
                is_cancelled=dep.is_cancelled,
                platform=dep.platform,
            )
            statuses.append(status)

        # If no real-time data, fall back to static schedule
        if not statuses:
            for trip in static_trips[:5]:
                dep_time = trip.get_departure_time(direction)
                arr_time = trip.get_arrival_time(direction)
                if dep_time and arr_time:
                    status = TrainStatus(
                        trip_id=trip.trip_id,
                        trip_name=trip.trip_short_name,
                        direction=direction,
                        scheduled_departure=dep_time,
                        scheduled_arrival=arr_time,
                        delay_minutes=0,
                        is_cancelled=False,
                    )
                    statuses.append(status)

        return statuses

    def cleanup_old_states(self, days_to_keep: int = 1) -> None:
        """Remove old notification states."""
        today = date.today()
        from datetime import timedelta
        cutoff = today - timedelta(days=days_to_keep)

        keys_to_remove = [
            key for key in self._notified_states.keys()
            if key[1] < cutoff
        ]
        for key in keys_to_remove:
            del self._notified_states[key]

        if keys_to_remove:
            logger.debug(f"Cleaned up {len(keys_to_remove)} old notification states")


# Global instance
_monitor: Optional[TrainMonitor] = None


def get_monitor() -> TrainMonitor:
    """Get the global monitor instance."""
    global _monitor
    if _monitor is None:
        _monitor = TrainMonitor()
    return _monitor

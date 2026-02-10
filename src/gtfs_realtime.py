import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import httpx
from google.transit import gtfs_realtime_pb2

from . import config

logger = logging.getLogger(__name__)


@dataclass
class TripUpdate:
    """Real-time update for a trip."""
    trip_id: str
    route_id: str
    delay_seconds: int  # Delay at a stop in seconds
    stop_id: str
    is_cancelled: bool = False
    timestamp: Optional[datetime] = None

    @property
    def delay_minutes(self) -> int:
        """Delay in minutes (rounded)."""
        return self.delay_seconds // 60


@dataclass
class ServiceAlert:
    """Service alert (cancellations, disruptions)."""
    alert_id: str
    header_text: str
    description_text: str
    affected_trip_ids: list[str]
    affected_route_ids: list[str]
    cause: str
    effect: str


class GTFSRealtimeClient:
    """Client for fetching GTFS-RT data from E015 API."""

    def __init__(
        self,
        gtfs_rt_url: str = None,
        api_key: str = None,
    ):
        self.gtfs_rt_url = gtfs_rt_url or config.E015_GTFS_RT_URL
        self.api_key = api_key or config.E015_API_KEY
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client."""
        if self._client is None:
            headers = {}
            if self.api_key:
                # Common API key header patterns - adjust based on E015 docs
                headers["Authorization"] = f"Bearer {self.api_key}"
                # Or: headers["X-API-Key"] = self.api_key
            self._client = httpx.AsyncClient(headers=headers, timeout=30.0)
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def fetch_trip_updates(self) -> list[TripUpdate]:
        """Fetch trip updates from GTFS-RT feed."""
        if not self.gtfs_rt_url:
            logger.warning("GTFS-RT URL not configured, skipping fetch")
            return []

        try:
            client = await self._get_client()
            response = await client.get(self.gtfs_rt_url)
            response.raise_for_status()

            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(response.content)

            updates = []
            for entity in feed.entity:
                if entity.HasField("trip_update"):
                    trip_update = entity.trip_update
                    trip = trip_update.trip

                    # Skip if not S2 route
                    if trip.route_id != config.S2_ROUTE_ID:
                        continue

                    # Check if cancelled
                    is_cancelled = (
                        trip.schedule_relationship
                        == gtfs_realtime_pb2.TripDescriptor.ScheduleRelationship.CANCELED
                    )

                    # Process stop time updates
                    for stop_update in trip_update.stop_time_update:
                        # Get delay from arrival or departure
                        delay = 0
                        if stop_update.HasField("arrival"):
                            delay = stop_update.arrival.delay
                        elif stop_update.HasField("departure"):
                            delay = stop_update.departure.delay

                        # Only include updates for our stations
                        stop_id = stop_update.stop_id
                        if stop_id in (config.VAREDO_STOP_ID, config.GARIBALDI_STOP_ID):
                            update = TripUpdate(
                                trip_id=trip.trip_id,
                                route_id=trip.route_id,
                                delay_seconds=delay,
                                stop_id=stop_id,
                                is_cancelled=is_cancelled,
                                timestamp=datetime.now(),
                            )
                            updates.append(update)

            logger.info(f"Fetched {len(updates)} trip updates for S2 line")
            return updates

        except httpx.HTTPError as e:
            logger.error(f"HTTP error fetching GTFS-RT: {e}")
            return []
        except Exception as e:
            logger.error(f"Error parsing GTFS-RT feed: {e}")
            return []

    async def fetch_service_alerts(self) -> list[ServiceAlert]:
        """Fetch service alerts from GTFS-RT feed."""
        if not self.gtfs_rt_url:
            logger.warning("GTFS-RT URL not configured, skipping fetch")
            return []

        # Note: The E015 API might have a separate URL for alerts
        # or they might be in the same feed. Adjust as needed.
        try:
            client = await self._get_client()
            response = await client.get(self.gtfs_rt_url)
            response.raise_for_status()

            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(response.content)

            alerts = []
            for entity in feed.entity:
                if entity.HasField("alert"):
                    alert = entity.alert

                    # Extract affected trips and routes
                    affected_trips = []
                    affected_routes = []
                    for selector in alert.informed_entity:
                        if selector.HasField("trip"):
                            affected_trips.append(selector.trip.trip_id)
                        if selector.HasField("route_id"):
                            affected_routes.append(selector.route_id)

                    # Skip if not affecting S2
                    if config.S2_ROUTE_ID not in affected_routes:
                        # Check if any affected trip is an S2 trip
                        # (would need to cross-reference with static data)
                        continue

                    # Extract text
                    header = ""
                    description = ""
                    if alert.HasField("header_text"):
                        for translation in alert.header_text.translation:
                            if translation.language in ("it", "en", ""):
                                header = translation.text
                                break
                    if alert.HasField("description_text"):
                        for translation in alert.description_text.translation:
                            if translation.language in ("it", "en", ""):
                                description = translation.text
                                break

                    service_alert = ServiceAlert(
                        alert_id=entity.id,
                        header_text=header,
                        description_text=description,
                        affected_trip_ids=affected_trips,
                        affected_route_ids=affected_routes,
                        cause=gtfs_realtime_pb2.Alert.Cause.Name(alert.cause),
                        effect=gtfs_realtime_pb2.Alert.Effect.Name(alert.effect),
                    )
                    alerts.append(service_alert)

            logger.info(f"Fetched {len(alerts)} service alerts for S2 line")
            return alerts

        except httpx.HTTPError as e:
            logger.error(f"HTTP error fetching service alerts: {e}")
            return []
        except Exception as e:
            logger.error(f"Error parsing service alerts: {e}")
            return []


# Global instance
_realtime_client: Optional[GTFSRealtimeClient] = None


def get_realtime_client() -> GTFSRealtimeClient:
    """Get the global GTFS-RT client instance."""
    global _realtime_client
    if _realtime_client is None:
        _realtime_client = GTFSRealtimeClient()
    return _realtime_client

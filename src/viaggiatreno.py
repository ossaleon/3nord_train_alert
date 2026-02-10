import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
import re
import urllib.parse

import httpx

from . import config

logger = logging.getLogger(__name__)


@dataclass
class TrainDeparture:
    """A train departure from a station."""
    train_number: str
    origin_station_code: str
    origin_station_name: str
    destination_name: str
    scheduled_time: datetime
    delay_minutes: int
    is_cancelled: bool
    platform: str


@dataclass
class TrainStatus:
    """Detailed status of a train."""
    train_number: str
    origin_station_code: str
    delay_minutes: int
    is_cancelled: bool
    last_update_station: str
    last_update_time: Optional[datetime]


class ViaggiaTrenoClient:
    """Client for fetching real-time train data from ViaggiaTreno API."""

    def __init__(self, base_url: str = None):
        self.base_url = base_url or config.VIAGGIATRENO_BASE_URL
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=30.0)
        return self._client

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def get_departures(self, station_code: str) -> list[TrainDeparture]:
        """Get departures from a station.

        Args:
            station_code: Station code (e.g., 'S01084' for Varedo)

        Returns:
            List of train departures
        """
        try:
            client = await self._get_client()

            # ViaggiaTreno expects date in format: "Mon Feb 03 2026 18:30:00 GMT+0100"
            now = datetime.now()
            timestamp = now.strftime('%a %b %d %Y %H:%M:%S GMT+0100')
            encoded_ts = urllib.parse.quote(timestamp)

            url = f"{self.base_url}/partenze/{station_code}/{encoded_ts}"
            response = await client.get(url)
            response.raise_for_status()

            data = response.json()
            departures = []

            for train in data:
                # Parse scheduled time
                orario = train.get("orarioPartenza") or train.get("compOrarioPartenza")
                if orario:
                    try:
                        scheduled = datetime.fromtimestamp(orario / 1000)
                    except (TypeError, ValueError):
                        scheduled = datetime.now()
                else:
                    continue

                # Get delay (ritardo can be None, 0, or positive)
                delay = train.get("ritardo", 0) or 0

                # Check if cancelled
                # provpienc.SOPPRESSO or compRitardoAndworte contains "Cancellato"
                is_cancelled = False
                if train.get("provpienc"):
                    is_cancelled = "SOPP" in str(train.get("provpienc", "")).upper()
                if train.get("compRitardoAndworte"):
                    is_cancelled = is_cancelled or "CANCELL" in str(train.get("compRitardoAndworte", "")).upper()

                departure = TrainDeparture(
                    train_number=str(train.get("numeroTreno", "")),
                    origin_station_code=train.get("codOrigine", ""),
                    origin_station_name=train.get("origine", ""),
                    destination_name=train.get("destinazione", ""),
                    scheduled_time=scheduled,
                    delay_minutes=delay,
                    is_cancelled=is_cancelled,
                    platform=train.get("binarioProgrammatoPartenzaDescrizione", "") or ""
                )
                departures.append(departure)

            logger.debug(f"Got {len(departures)} departures from {station_code}")
            return departures

        except httpx.HTTPError as e:
            logger.error(f"HTTP error fetching departures from {station_code}: {e}")
            return []
        except Exception as e:
            logger.error(f"Error fetching departures from {station_code}: {e}")
            return []

    async def get_train_status(
        self,
        train_number: str,
        origin_station_code: str,
        departure_date: datetime = None
    ) -> Optional[TrainStatus]:
        """Get detailed status of a specific train.

        Args:
            train_number: Train number
            origin_station_code: Station code where train originates
            departure_date: Departure date (defaults to today)

        Returns:
            Train status or None if not found
        """
        try:
            client = await self._get_client()

            # Use today if not specified
            if departure_date is None:
                departure_date = datetime.now()

            # ViaggiaTreno expects date as timestamp in milliseconds at midnight
            date_timestamp = int(departure_date.replace(
                hour=0, minute=0, second=0, microsecond=0
            ).timestamp() * 1000)

            url = f"{self.base_url}/andamentoTreno/{origin_station_code}/{train_number}/{date_timestamp}"
            response = await client.get(url)

            if response.status_code == 404:
                return None

            response.raise_for_status()
            data = response.json()

            if not data:
                return None

            # Get delay
            delay = data.get("ritardo", 0) or 0

            # Check cancellation
            is_cancelled = data.get("tipoTreno") == "ST" or data.get("provpienc") == "SOPPRESSO"
            if data.get("compRitardoAndworte"):
                is_cancelled = is_cancelled or "CANCELL" in str(data.get("compRitardoAndworte", "")).upper()

            # Get last detection info
            last_station = data.get("stazioneUltimoRilevamento", "")
            last_time = None
            if data.get("oraUltimoRilevamento"):
                try:
                    last_time = datetime.fromtimestamp(data["oraUltimoRilevamento"] / 1000)
                except (TypeError, ValueError):
                    pass

            return TrainStatus(
                train_number=str(data.get("numeroTreno", train_number)),
                origin_station_code=origin_station_code,
                delay_minutes=delay,
                is_cancelled=is_cancelled,
                last_update_station=last_station,
                last_update_time=last_time
            )

        except httpx.HTTPError as e:
            logger.error(f"HTTP error fetching train {train_number} status: {e}")
            return None
        except Exception as e:
            logger.error(f"Error fetching train {train_number} status: {e}")
            return None

    async def get_s2_departures_with_delays(
        self,
        station_code: str,
        direction_filter: str = None
    ) -> list[TrainDeparture]:
        """Get S2 line departures from a station with current delays.

        Args:
            station_code: Station code
            direction_filter: Optional destination filter:
                - 'MILANO' or 'ROGOREDO' for southbound (to Milano Rogoredo)
                - 'SEVESO' or 'MARIANO' for northbound (to Varedo direction)

        Returns:
            List of S2 departures with real-time delays
        """
        departures = await self.get_departures(station_code)

        # Filter for S2 trains
        # S2 line: Mariano Comense <-> Seveso <-> ... <-> Milano Rogoredo
        # Train numbers are 242xx pattern
        # - Even numbers (24262, 24264, ...) go north to Seveso/Mariano
        # - Odd numbers (24263, 24265, ...) go south to Milano Rogoredo
        s2_departures = []
        for dep in departures:
            dest_upper = (dep.destination_name or "").upper()

            # Check if S2 train by number pattern
            if not dep.train_number.startswith("242"):
                continue

            # Apply direction filter if specified
            if direction_filter:
                filter_upper = direction_filter.upper()
                # Southbound destinations
                if filter_upper in ("MILANO", "ROGOREDO"):
                    if "ROGOREDO" not in dest_upper:
                        continue
                # Northbound destinations
                elif filter_upper in ("SEVESO", "MARIANO", "VAREDO"):
                    if "SEVESO" not in dest_upper and "MARIANO" not in dest_upper:
                        continue

            s2_departures.append(dep)

        logger.info(f"Found {len(s2_departures)} S2 departures from {station_code}")
        return s2_departures


# Global instance
_client: Optional[ViaggiaTrenoClient] = None


def get_viaggiatreno_client() -> ViaggiaTrenoClient:
    """Get the global ViaggiaTreno client instance."""
    global _client
    if _client is None:
        _client = ViaggiaTrenoClient()
    return _client

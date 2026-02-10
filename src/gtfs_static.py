import csv
from dataclasses import dataclass
from datetime import datetime, date, time
from pathlib import Path
from typing import Optional
import logging

from . import config

logger = logging.getLogger(__name__)


@dataclass
class Stop:
    stop_id: str
    stop_name: str
    stop_lat: float
    stop_lon: float


@dataclass
class StopTime:
    trip_id: str
    arrival_time: time
    departure_time: time
    stop_id: str
    stop_sequence: int


@dataclass
class Trip:
    trip_id: str
    route_id: str
    trip_short_name: str
    service_id: str


@dataclass
class S2Trip:
    """An S2 trip with relevant stop times for user's stations."""
    trip_id: str
    trip_short_name: str
    service_id: str
    direction: str  # "to_milano" or "to_varedo"
    varedo_arrival: Optional[time]
    varedo_departure: Optional[time]
    garibaldi_arrival: Optional[time]
    garibaldi_departure: Optional[time]

    def get_departure_time(self, direction: str) -> Optional[time]:
        """Get departure time for the given direction."""
        if direction == "to_milano":
            return self.varedo_departure
        else:
            return self.garibaldi_departure

    def get_arrival_time(self, direction: str) -> Optional[time]:
        """Get arrival time for the given direction."""
        if direction == "to_milano":
            return self.garibaldi_arrival
        else:
            return self.varedo_arrival


class GTFSStaticData:
    """Loads and manages GTFS static data for the S2 line."""

    def __init__(self, gtfs_dir: Path = None):
        self.gtfs_dir = gtfs_dir or config.GTFS_DIR
        self.stops: dict[str, Stop] = {}
        self.trips: dict[str, Trip] = {}
        self.s2_trips: dict[str, S2Trip] = {}
        self.service_dates: dict[str, set[date]] = {}  # service_id -> set of dates
        self._loaded = False

    def load(self) -> None:
        """Load all GTFS data from files."""
        if self._loaded:
            return

        logger.info(f"Loading GTFS data from {self.gtfs_dir}")
        self._load_stops()
        self._load_trips()
        self._load_calendar_dates()
        self._load_s2_stop_times()
        self._loaded = True
        logger.info(f"Loaded {len(self.s2_trips)} S2 trips")

    def _load_stops(self) -> None:
        """Load stops.txt"""
        stops_file = self.gtfs_dir / "stops.txt"
        with open(stops_file, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                stop = Stop(
                    stop_id=row["stop_id"],
                    stop_name=row["stop_name"],
                    stop_lat=float(row["stop_lat"]),
                    stop_lon=float(row["stop_lon"]),
                )
                self.stops[stop.stop_id] = stop
        logger.debug(f"Loaded {len(self.stops)} stops")

    def _load_trips(self) -> None:
        """Load trips.txt and filter for S2 route."""
        trips_file = self.gtfs_dir / "trips.txt"
        with open(trips_file, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                if row["route_id"] == config.S2_ROUTE_ID:
                    trip = Trip(
                        trip_id=row["trip_id"],
                        route_id=row["route_id"],
                        trip_short_name=row["trip_short_name"],
                        service_id=row["service_id"],
                    )
                    self.trips[trip.trip_id] = trip
        logger.debug(f"Loaded {len(self.trips)} S2 trips")

    def _load_calendar_dates(self) -> None:
        """Load calendar_dates.txt for service validity."""
        calendar_file = self.gtfs_dir / "calendar_dates.txt"
        with open(calendar_file, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                service_id = row["service_id"]
                date_str = row["date"]
                exception_type = row["exception_type"]

                # Parse date (YYYYMMDD format)
                d = datetime.strptime(date_str, "%Y%m%d").date()

                if service_id not in self.service_dates:
                    self.service_dates[service_id] = set()

                if exception_type == "1":  # Service added
                    self.service_dates[service_id].add(d)
                elif exception_type == "2":  # Service removed
                    self.service_dates[service_id].discard(d)

        logger.debug(f"Loaded calendar dates for {len(self.service_dates)} services")

    def _load_s2_stop_times(self) -> None:
        """Load stop_times.txt and build S2Trip objects."""
        stop_times_file = self.gtfs_dir / "stop_times.txt"

        # First, collect all stop times for S2 trips
        trip_stop_times: dict[str, list[StopTime]] = {}

        with open(stop_times_file, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                trip_id = row["trip_id"]
                if trip_id not in self.trips:
                    continue

                stop_time = StopTime(
                    trip_id=trip_id,
                    arrival_time=self._parse_time(row["arrival_time"]),
                    departure_time=self._parse_time(row["departure_time"]),
                    stop_id=row["stop_id"],
                    stop_sequence=int(row["stop_sequence"]),
                )

                if trip_id not in trip_stop_times:
                    trip_stop_times[trip_id] = []
                trip_stop_times[trip_id].append(stop_time)

        # Build S2Trip objects
        for trip_id, stop_times in trip_stop_times.items():
            trip = self.trips[trip_id]

            # Sort by sequence
            stop_times.sort(key=lambda x: x.stop_sequence)

            # Find Varedo and Garibaldi stops
            varedo_st = None
            garibaldi_st = None
            varedo_seq = None
            garibaldi_seq = None

            for st in stop_times:
                if st.stop_id == config.VAREDO_STOP_ID:
                    varedo_st = st
                    varedo_seq = st.stop_sequence
                elif st.stop_id == config.GARIBALDI_STOP_ID:
                    garibaldi_st = st
                    garibaldi_seq = st.stop_sequence

            # Skip trips that don't stop at both stations
            if varedo_st is None or garibaldi_st is None:
                continue

            # Determine direction based on stop sequence
            # Lower sequence = earlier in trip
            if varedo_seq < garibaldi_seq:
                direction = "to_milano"  # Varedo -> Garibaldi
            else:
                direction = "to_varedo"  # Garibaldi -> Varedo

            s2_trip = S2Trip(
                trip_id=trip_id,
                trip_short_name=trip.trip_short_name,
                service_id=trip.service_id,
                direction=direction,
                varedo_arrival=varedo_st.arrival_time,
                varedo_departure=varedo_st.departure_time,
                garibaldi_arrival=garibaldi_st.arrival_time,
                garibaldi_departure=garibaldi_st.departure_time,
            )
            self.s2_trips[trip_id] = s2_trip

    def _parse_time(self, time_str: str) -> time:
        """Parse GTFS time string (HH:MM:SS, can be > 24:00)."""
        parts = time_str.split(":")
        hours = int(parts[0])
        minutes = int(parts[1])
        seconds = int(parts[2])

        # Handle times after midnight (e.g., 25:30:00)
        hours = hours % 24

        return time(hours, minutes, seconds)

    def is_service_active(self, service_id: str, check_date: date) -> bool:
        """Check if a service runs on a given date."""
        if service_id not in self.service_dates:
            return False
        return check_date in self.service_dates[service_id]

    def get_trips_for_direction(self, direction: str, check_date: date) -> list[S2Trip]:
        """Get all trips for a direction that run on the given date."""
        trips = []
        for trip in self.s2_trips.values():
            if trip.direction == direction:
                if self.is_service_active(trip.service_id, check_date):
                    trips.append(trip)

        # Sort by departure time
        trips.sort(key=lambda t: t.get_departure_time(direction) or time(0, 0))
        return trips

    def get_next_trips(
        self,
        direction: str,
        check_date: date,
        after_time: time,
        limit: int = 5
    ) -> list[S2Trip]:
        """Get the next trips after a given time."""
        all_trips = self.get_trips_for_direction(direction, check_date)

        next_trips = []
        for trip in all_trips:
            dep_time = trip.get_departure_time(direction)
            if dep_time and dep_time >= after_time:
                next_trips.append(trip)
                if len(next_trips) >= limit:
                    break

        return next_trips

    def get_stop_name(self, stop_id: str) -> str:
        """Get the name of a stop."""
        if stop_id in config.STATION_NAMES:
            return config.STATION_NAMES[stop_id]
        if stop_id in self.stops:
            return self.stops[stop_id].stop_name
        return stop_id


# Global instance
_gtfs_data: Optional[GTFSStaticData] = None


def get_gtfs_data() -> GTFSStaticData:
    """Get the global GTFS data instance, loading if necessary."""
    global _gtfs_data
    if _gtfs_data is None:
        _gtfs_data = GTFSStaticData()
        _gtfs_data.load()
    return _gtfs_data

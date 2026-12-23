"""
Cloud-Based City Bus Tracking and Alerts System
Single-file Python Flask Backend supporting:
  - Local Demo Mode (persistent JSON storage in instance/demo_data.json)
  - AWS Cloud Mode (Amazon DynamoDB + Amazon SNS via Boto3 & IAM Roles)
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

# Load optional .env configuration (never put AWS secret keys in .env)
BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

try:
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError
    BOTO3_AVAILABLE = True
except ImportError:
    boto3 = None
    BotoCoreError = ClientError = NoCredentialsError = Exception
    BOTO3_AVAILABLE = False

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "city-bus-demo-secret-change-in-prod")
app.config["JSON_SORT_KEYS"] = False

INSTANCE_DIR = BASE_DIR / "instance"
INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
DEMO_DATA_FILE = INSTANCE_DIR / "demo_data.json"

APP_MODE = os.getenv("APP_MODE", "demo").strip().lower()
if APP_MODE not in {"demo", "aws"}:
    APP_MODE = "demo"

AVG_BUS_SPEED_KMPH = max(5.0, float(os.getenv("AVG_BUS_SPEED_KMPH", "28")))
ALERT_DISTANCE_THRESHOLD_KM = max(0.1, float(os.getenv("ALERT_DISTANCE_THRESHOLD_KM", "1.5")))
ALERT_COOLDOWN_MINUTES = max(1, int(os.getenv("ALERT_COOLDOWN_MINUTES", "15")))

AWS_REGION = os.getenv("AWS_REGION", "ap-south-1")
DYNAMODB_BUSES_TABLE = os.getenv("DYNAMODB_BUSES_TABLE", "CityBus_Buses")
DYNAMODB_ROUTES_TABLE = os.getenv("DYNAMODB_ROUTES_TABLE", "CityBus_BusRoutes")
DYNAMODB_TRACKING_TABLE = os.getenv("DYNAMODB_TRACKING_TABLE", "CityBus_BusTracking")
DYNAMODB_ALERTS_TABLE = os.getenv("DYNAMODB_ALERTS_TABLE", "CityBus_AlertSubscriptions")
SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN", "").strip()

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("city_bus_tracker")

# Thread lock for safe concurrent JSON persistence
_file_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Helpers: Time, Math, Serialization
# ---------------------------------------------------------------------------
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two GPS coordinates in kilometers."""
    radius = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * radius * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def estimate_eta_minutes(distance_km: float, speed_kmph: float | None = None) -> int:
    """Calculate estimated arrival time in whole minutes."""
    effective_speed = speed_kmph if (speed_kmph and speed_kmph > 3.0) else AVG_BUS_SPEED_KMPH
    if distance_km <= 0.05:
        return 0
    minutes = (distance_km / effective_speed) * 60.0
    return max(1, int(round(minutes)))


def _decimal_to_native(obj: Any) -> Any:
    """Convert DynamoDB Decimal objects into JSON-serializable int/float values."""
    if isinstance(obj, list):
        return [_decimal_to_native(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _decimal_to_native(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    return obj


def _native_to_decimal(obj: Any) -> Any:
    """Convert Python floats into DynamoDB-safe Decimal objects."""
    if isinstance(obj, list):
        return [_native_to_decimal(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _native_to_decimal(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, float):
        return Decimal(str(round(obj, 6)))
    return obj


def validate_coordinates(lat: Any, lon: Any) -> tuple[float, float] | None:
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lon_f <= 180.0):
        return None
    return lat_f, lon_f


def is_valid_email(email: str) -> bool:
    return bool(email and len(email) <= 254 and EMAIL_REGEX.match(email))


# ---------------------------------------------------------------------------
# Local Persistent JSON Store (Demo Mode)
# ---------------------------------------------------------------------------
DEFAULT_SEED_DATA: dict[str, Any] = {
    "metadata": {
        "data_source": "DEMO DATA",
        "note": "Simulated city bus routes, GPS positions, and alert logs for local demonstration.",
        "last_updated": utc_now_iso(),
    },
    "buses": [
        {
            "bus_id": "BUS-101A",
            "bus_number": "101A",
            "source": "Majestic Bus Station",
            "destination": "Whitefield ITPL",
            "status": "On Time",
            "bus_type": "Express",
            "frequency": "Every 12 mins",
            "popular": True,
        },
        {
            "bus_id": "BUS-202B",
            "bus_number": "202B",
            "source": "Hebbal Flyover",
            "destination": "Electronic City Phase 1",
            "status": "Running",
            "bus_type": "AC Volvo",
            "frequency": "Every 15 mins",
            "popular": True,
        },
        {
            "bus_id": "BUS-305C",
            "bus_number": "305C",
            "source": "Yeshwanthpur TTMC",
            "destination": "Koramangala Sony Signal",
            "status": "On Time",
            "bus_type": "Ordinary",
            "frequency": "Every 10 mins",
            "popular": True,
        },
        {
            "bus_id": "BUS-401K",
            "bus_number": "401K",
            "source": "Jayanagar 4th Block",
            "destination": "KR Puram Railway Station",
            "status": "Delayed",
            "bus_type": "Rapid",
            "frequency": "Every 18 mins",
            "popular": True,
        },
        {
            "bus_id": "BUS-500D",
            "bus_number": "500D",
            "source": "Banashankari TTMC",
            "destination": "Silk Board Junction",
            "status": "On Time",
            "bus_type": "Express",
            "frequency": "Every 10 mins",
            "popular": False,
        },
        {
            "bus_id": "BUS-KIA7A",
            "bus_number": "KIA-7A",
            "source": "Majestic Bus Station",
            "destination": "Hebbal Flyover",
            "status": "Running",
            "bus_type": "AC Feeder",
            "frequency": "Every 20 mins",
            "popular": False,
        },
    ],
    "routes": [
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "Majestic Bus Station", "stop_order": 1, "latitude": 12.9776, "longitude": 77.5713},
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "MG Road Metro", "stop_order": 2, "latitude": 12.9756, "longitude": 77.6066},
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "Indiranagar 100ft Road", "stop_order": 3, "latitude": 12.9784, "longitude": 77.6408},
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "Marathahalli Bridge", "stop_order": 4, "latitude": 12.9569, "longitude": 77.7011},
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "Kundalahalli Gate", "stop_order": 5, "latitude": 12.9570, "longitude": 77.7160},
        {"route_id": "RT-101A", "bus_number": "101A", "stop_name": "Whitefield ITPL", "stop_order": 6, "latitude": 12.9854, "longitude": 77.7361},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Hebbal Flyover", "stop_order": 1, "latitude": 13.0358, "longitude": 77.5970},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Mekhri Circle", "stop_order": 2, "latitude": 13.0135, "longitude": 77.5852},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Corporation Circle", "stop_order": 3, "latitude": 12.9675, "longitude": 77.5867},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Koramangala Sony Signal", "stop_order": 4, "latitude": 12.9369, "longitude": 77.6245},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Silk Board Junction", "stop_order": 5, "latitude": 12.9177, "longitude": 77.6238},
        {"route_id": "RT-202B", "bus_number": "202B", "stop_name": "Electronic City Phase 1", "stop_order": 6, "latitude": 12.8452, "longitude": 77.6602},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Yeshwanthpur TTMC", "stop_order": 1, "latitude": 13.0285, "longitude": 77.5409},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Malleswaram 8th Cross", "stop_order": 2, "latitude": 13.0031, "longitude": 77.5698},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Majestic Bus Station", "stop_order": 3, "latitude": 12.9776, "longitude": 77.5713},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Shantinagar Bus Station", "stop_order": 4, "latitude": 12.9547, "longitude": 77.5931},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Forum Mall Koramangala", "stop_order": 5, "latitude": 12.9345, "longitude": 77.6113},
        {"route_id": "RT-305C", "bus_number": "305C", "stop_name": "Koramangala Sony Signal", "stop_order": 6, "latitude": 12.9369, "longitude": 77.6245},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "Jayanagar 4th Block", "stop_order": 1, "latitude": 12.9299, "longitude": 77.5824},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "Lalbagh East Gate", "stop_order": 2, "latitude": 12.9507, "longitude": 77.5917},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "MG Road Metro", "stop_order": 3, "latitude": 12.9756, "longitude": 77.6066},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "Ulsoor Lake", "stop_order": 4, "latitude": 12.9821, "longitude": 77.6194},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "Indiranagar 100ft Road", "stop_order": 5, "latitude": 12.9784, "longitude": 77.6408},
        {"route_id": "RT-401K", "bus_number": "401K", "stop_name": "KR Puram Railway Station", "stop_order": 6, "latitude": 13.0005, "longitude": 77.6766},
        {"route_id": "RT-500D", "bus_number": "500D", "stop_name": "Banashankari TTMC", "stop_order": 1, "latitude": 12.9255, "longitude": 77.5468},
        {"route_id": "RT-500D", "bus_number": "500D", "stop_name": "Jayanagar 4th Block", "stop_order": 2, "latitude": 12.9299, "longitude": 77.5824},
        {"route_id": "RT-500D", "bus_number": "500D", "stop_name": "Jayadeva Hospital", "stop_order": 3, "latitude": 12.9173, "longitude": 77.5993},
        {"route_id": "RT-500D", "bus_number": "500D", "stop_name": "BTM Layout 2nd Stage", "stop_order": 4, "latitude": 12.9166, "longitude": 77.6101},
        {"route_id": "RT-500D", "bus_number": "500D", "stop_name": "Silk Board Junction", "stop_order": 5, "latitude": 12.9177, "longitude": 77.6238},
        {"route_id": "RT-KIA7A", "bus_number": "KIA-7A", "stop_name": "Majestic Bus Station", "stop_order": 1, "latitude": 12.9776, "longitude": 77.5713},
        {"route_id": "RT-KIA7A", "bus_number": "KIA-7A", "stop_name": "Vidhana Soudha", "stop_order": 2, "latitude": 12.9797, "longitude": 77.5907},
        {"route_id": "RT-KIA7A", "bus_number": "KIA-7A", "stop_name": "Shivajinagar Bus Stand", "stop_order": 3, "latitude": 12.9857, "longitude": 77.6057},
        {"route_id": "RT-KIA7A", "bus_number": "KIA-7A", "stop_name": "Mekhri Circle", "stop_order": 4, "latitude": 13.0135, "longitude": 77.5852},
        {"route_id": "RT-KIA7A", "bus_number": "KIA-7A", "stop_name": "Hebbal Flyover", "stop_order": 5, "latitude": 13.0358, "longitude": 77.5970},
    ],
    "tracking": [],
    "alert_subscriptions": [],
    "notification_logs": [],
}


def _build_initial_tracking(routes: list[dict[str, Any]], buses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_bus: dict[str, list[dict[str, Any]]] = {}
    for stop in routes:
        by_bus.setdefault(stop["bus_number"], []).append(stop)
    records = []
    now = utc_now_iso()
    for bus in buses:
        stops = sorted(by_bus.get(bus["bus_number"], []), key=lambda s: int(s["stop_order"]))
        if len(stops) < 2:
            continue
        lat = (stops[0]["latitude"] + stops[1]["latitude"]) / 2.0
        lon = (stops[0]["longitude"] + stops[1]["longitude"]) / 2.0
        records.append(
            {
                "bus_id": bus["bus_id"],
                "bus_number": bus["bus_number"],
                "latitude": round(lat, 6),
                "longitude": round(lon, 6),
                "timestamp": now,
                "next_stop": stops[1]["stop_name"],
                "current_stop_order": 1,
                "segment_progress": 0.5,
                "speed_kmph": AVG_BUS_SPEED_KMPH,
                "status": bus.get("status", "On Time"),
                "data_source": "DEMO DATA",
            }
        )
    return records


def load_demo_db() -> dict[str, Any]:
    with _file_lock:
        if not DEMO_DATA_FILE.exists():
            seed = json.loads(json.dumps(DEFAULT_SEED_DATA))
            seed["tracking"] = _build_initial_tracking(seed["routes"], seed["buses"])
            _save_demo_db_unlocked(seed)
            return seed
        try:
            with DEMO_DATA_FILE.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (json.JSONDecodeError, OSError) as exc:
            logger.error("Failed reading demo_data.json (%s); re-initializing seed.", exc)
            seed = json.loads(json.dumps(DEFAULT_SEED_DATA))
            seed["tracking"] = _build_initial_tracking(seed["routes"], seed["buses"])
            _save_demo_db_unlocked(seed)
            return seed

        # Ensure expected keys exist
        for key in ("buses", "routes", "tracking", "alert_subscriptions", "notification_logs"):
            data.setdefault(key, [])
        data.setdefault("metadata", {"data_source": "DEMO DATA"})
        return data


def _save_demo_db_unlocked(data: dict[str, Any]) -> None:
    data.setdefault("metadata", {})
    data["metadata"]["last_updated"] = utc_now_iso()
    temp_path = DEMO_DATA_FILE.with_suffix(".tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
    os.replace(temp_path, DEMO_DATA_FILE)


def save_demo_db(data: dict[str, Any]) -> None:
    with _file_lock:
        _save_demo_db_unlocked(data)


# ---------------------------------------------------------------------------
# AWS DynamoDB & SNS Clients (AWS Mode)
# Uses Boto3 default credential provider chain (IAM Role / EC2 Instance Profile)
# ---------------------------------------------------------------------------
class AWSServiceManager:
    """Encapsulates DynamoDB and SNS operations without hardcoded credentials."""

    def __init__(self) -> None:
        self._dynamodb = None
        self._sns = None

    @property
    def dynamodb(self):
        if self._dynamodb is None:
            if not BOTO3_AVAILABLE:
                raise RuntimeError("boto3 is not installed.")
            self._dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
        return self._dynamodb

    @property
    def sns(self):
        if self._sns is None:
            if not BOTO3_AVAILABLE:
                raise RuntimeError("boto3 is not installed.")
            self._sns = boto3.client("sns", region_name=AWS_REGION)
        return self._sns

    def table(self, table_name: str):
        return self.dynamodb.Table(table_name)

    def scan_all(self, table_name: str) -> list[dict[str, Any]]:
        tbl = self.table(table_name)
        items: list[dict[str, Any]] = []
        response = tbl.scan()
        items.extend(response.get("Items", []))
        while "LastEvaluatedKey" in response:
            response = tbl.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
            items.extend(response.get("Items", []))
        return _decimal_to_native(items)


aws = AWSServiceManager()


# ---------------------------------------------------------------------------
# Unified Data Access Layer (Demo JSON vs AWS DynamoDB)
# ---------------------------------------------------------------------------
def get_all_buses() -> list[dict[str, Any]]:
    if APP_MODE == "aws":
        return sorted(aws.scan_all(DYNAMODB_BUSES_TABLE), key=lambda b: b.get("bus_number", ""))
    return load_demo_db()["buses"]


def get_bus_by_id_or_number(identifier: str) -> dict[str, Any] | None:
    needle = identifier.strip().lower()
    for bus in get_all_buses():
        if bus.get("bus_id", "").lower() == needle or bus.get("bus_number", "").lower() == needle:
            return bus
    return None


def upsert_bus(bus_record: dict[str, Any]) -> dict[str, Any]:
    if APP_MODE == "aws":
        aws.table(DYNAMODB_BUSES_TABLE).put_item(Item=_native_to_decimal(bus_record))
        return bus_record
    db = load_demo_db()
    updated = False
    for idx, existing in enumerate(db["buses"]):
        if existing["bus_id"] == bus_record["bus_id"]:
            db["buses"][idx] = bus_record
            updated = True
            break
    if not updated:
        db["buses"].append(bus_record)
    save_demo_db(db)
    return bus_record


def remove_bus(bus_id: str) -> bool:
    if APP_MODE == "aws":
        aws.table(DYNAMODB_BUSES_TABLE).delete_item(Key={"bus_id": bus_id})
        return True
    db = load_demo_db()
    before = len(db["buses"])
    db["buses"] = [b for b in db["buses"] if b["bus_id"] != bus_id]
    if len(db["buses"]) == before:
        return False
    db["tracking"] = [t for t in db["tracking"] if t["bus_id"] != bus_id]
    save_demo_db(db)
    return True


def get_all_routes() -> list[dict[str, Any]]:
    if APP_MODE == "aws":
        items = aws.scan_all(DYNAMODB_ROUTES_TABLE)
        return sorted(items, key=lambda r: (r.get("bus_number", ""), int(r.get("stop_order", 0))))
    return sorted(
        load_demo_db()["routes"],
        key=lambda r: (r.get("bus_number", ""), int(r.get("stop_order", 0))),
    )


def get_stops_for_bus(bus_number: str) -> list[dict[str, Any]]:
    needle = bus_number.strip().lower()
    stops = [r for r in get_all_routes() if r.get("bus_number", "").lower() == needle]
    return sorted(stops, key=lambda r: int(r.get("stop_order", 0)))


def get_unique_stops() -> list[str]:
    seen = set()
    ordered: list[str] = []
    for route in get_all_routes():
        name = route.get("stop_name", "").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            ordered.append(name)
    return sorted(ordered)


def get_all_tracking() -> list[dict[str, Any]]:
    if APP_MODE == "aws":
        return aws.scan_all(DYNAMODB_TRACKING_TABLE)
    return load_demo_db()["tracking"]


def get_tracking_for_bus(bus_id: str) -> dict[str, Any] | None:
    if APP_MODE == "aws":
        resp = aws.table(DYNAMODB_TRACKING_TABLE).get_item(Key={"bus_id": bus_id})
        item = resp.get("Item")
        return _decimal_to_native(item) if item else None
    for record in load_demo_db()["tracking"]:
        if record.get("bus_id") == bus_id:
            return record
    return None


def upsert_tracking(record: dict[str, Any]) -> dict[str, Any]:
    if APP_MODE == "aws":
        aws.table(DYNAMODB_TRACKING_TABLE).put_item(Item=_native_to_decimal(record))
        return record
    db = load_demo_db()
    replaced = False
    for idx, existing in enumerate(db["tracking"]):
        if existing["bus_id"] == record["bus_id"]:
            db["tracking"][idx] = record
            replaced = True
            break
    if not replaced:
        db["tracking"].append(record)
    save_demo_db(db)
    return record


def get_all_subscriptions() -> list[dict[str, Any]]:
    if APP_MODE == "aws":
        items = aws.scan_all(DYNAMODB_ALERTS_TABLE)
        return sorted(items, key=lambda a: a.get("created_at", ""), reverse=True)
    return sorted(
        load_demo_db()["alert_subscriptions"],
        key=lambda a: a.get("created_at", ""),
        reverse=True,
    )


def get_notification_logs() -> list[dict[str, Any]]:
    if APP_MODE == "aws":
        return []
    return sorted(
        load_demo_db().get("notification_logs", []),
        key=lambda n: n.get("timestamp", ""),
        reverse=True,
    )[:25]


def save_subscription(sub: dict[str, Any]) -> dict[str, Any]:
    if APP_MODE == "aws":
        aws.table(DYNAMODB_ALERTS_TABLE).put_item(Item=_native_to_decimal(sub))
        return sub
    db = load_demo_db()
    replaced = False
    for idx, existing in enumerate(db["alert_subscriptions"]):
        if existing["subscription_id"] == sub["subscription_id"]:
            db["alert_subscriptions"][idx] = sub
            replaced = True
            break
    if not replaced:
        db["alert_subscriptions"].append(sub)
    save_demo_db(db)
    return sub


def remove_subscription(subscription_id: str) -> dict[str, Any] | None:
    if APP_MODE == "aws":
        tbl = aws.table(DYNAMODB_ALERTS_TABLE)
        resp = tbl.get_item(Key={"subscription_id": subscription_id})
        existing = resp.get("Item")
        if not existing:
            return None
        tbl.delete_item(Key={"subscription_id": subscription_id})
        return _decimal_to_native(existing)

    db = load_demo_db()
    target = None
    remaining = []
    for sub in db["alert_subscriptions"]:
        if sub["subscription_id"] == subscription_id:
            target = sub
        else:
            remaining.append(sub)
    if target is None:
        return None
    db["alert_subscriptions"] = remaining
    save_demo_db(db)
    return target


def record_demo_notification(entry: dict[str, Any]) -> None:
    db = load_demo_db()
    logs = db.setdefault("notification_logs", [])
    logs.append(entry)
    # Keep the most recent 50 logs so JSON stays compact
    db["notification_logs"] = logs[-50:]
    save_demo_db(db)


# ---------------------------------------------------------------------------
# Tracking Enrichment, GPS Simulation, ETA & Notification Engine
# ---------------------------------------------------------------------------
def compute_stop_etas(
    stops: list[dict[str, Any]],
    tracking: dict[str, Any],
) -> tuple[list[dict[str, Any]], str, int, float]:
    """
    Calculate distance and estimated arrival time (ETA) from the bus's current
    GPS coordinates to every stop on its route.
    """
    if not stops:
        return [], tracking.get("next_stop", "Unknown"), 0, 0.0

    lat = float(tracking["latitude"])
    lon = float(tracking["longitude"])
    speed = float(tracking.get("speed_kmph") or AVG_BUS_SPEED_KMPH)
    current_order = int(tracking.get("current_stop_order") or 1)

    # Determine next stop order
    next_stop_order = min(current_order + 1, int(stops[-1]["stop_order"]))
    eta_rows: list[dict[str, Any]] = []
    cumulative_km = 0.0
    next_stop_name = stops[0]["stop_name"]
    next_stop_eta = 0
    next_stop_dist = 0.0

    for idx, stop in enumerate(stops):
        s_order = int(stop["stop_order"])
        s_lat = float(stop["latitude"])
        s_lon = float(stop["longitude"])
        direct_km = haversine_km(lat, lon, s_lat, s_lon)

        if s_order < next_stop_order and current_order < int(stops[-1]["stop_order"]):
            status = "Passed"
            dist_km = direct_km
            eta_min = None
        elif s_order == next_stop_order:
            status = "Next Stop"
            dist_km = direct_km
            cumulative_km = direct_km
            eta_min = estimate_eta_minutes(dist_km, speed)
            next_stop_name = stop["stop_name"]
            next_stop_eta = eta_min
            next_stop_dist = dist_km
        else:
            prev_stop = stops[idx - 1]
            leg_km = haversine_km(
                float(prev_stop["latitude"]),
                float(prev_stop["longitude"]),
                s_lat,
                s_lon,
            )
            cumulative_km += leg_km
            dist_km = cumulative_km
            eta_min = estimate_eta_minutes(dist_km, speed)
            status = "Upcoming"

        eta_rows.append(
            {
                "stop_name": stop["stop_name"],
                "stop_order": s_order,
                "latitude": s_lat,
                "longitude": s_lon,
                "distance_km": round(dist_km, 2),
                "eta_minutes": eta_min,
                "status": status,
            }
        )

    return eta_rows, next_stop_name, next_stop_eta, round(next_stop_dist, 2)


def infer_stop_progress_from_gps(
    stops: list[dict[str, Any]],
    lat: float,
    lon: float,
) -> tuple[int, str, float]:
    """
    Find the best route segment for an incoming real GPS coordinate using
    perpendicular projection onto each consecutive stop segment so a bus
    approaching stop K still reports K as its next stop (and triggers alerts).
    """
    if not stops:
        return 1, "Unknown", 0.0
    if len(stops) == 1:
        return int(stops[0]["stop_order"]), stops[0]["stop_name"], 0.0

    best_seg_idx = 0
    best_progress = 0.0
    best_dist = float("inf")

    for idx in range(len(stops) - 1):
        a = stops[idx]
        b = stops[idx + 1]
        ax, ay = float(a["longitude"]), float(a["latitude"])
        bx, by = float(b["longitude"]), float(b["latitude"])
        dx, dy = bx - ax, by - ay
        seg_len_sq = dx * dx + dy * dy
        if seg_len_sq <= 1e-12:
            t = 0.0
        else:
            t = max(0.0, min(1.0, ((lon - ax) * dx + (lat - ay) * dy) / seg_len_sq))
        proj_lon = ax + t * dx
        proj_lat = ay + t * dy
        d = haversine_km(lat, lon, proj_lat, proj_lon)
        if d < best_dist:
            best_dist = d
            best_seg_idx = idx
            best_progress = t

    return (
        int(stops[best_seg_idx]["stop_order"]),
        stops[best_seg_idx + 1]["stop_name"],
        round(best_progress, 3),
    )


def advance_demo_simulation(bus_id: str | None = None) -> list[dict[str, Any]]:
    """
    Advance simulated GPS positions along their route segments (DEMO MODE ONLY).
    Loops smoothly back to the starting stop after reaching the terminus.
    """
    if APP_MODE != "demo":
        return get_all_tracking()

    db = load_demo_db()
    routes_by_bus: dict[str, list[dict[str, Any]]] = {}
    for route in db["routes"]:
        routes_by_bus.setdefault(route["bus_number"], []).append(route)
    for key in routes_by_bus:
        routes_by_bus[key].sort(key=lambda r: int(r["stop_order"]))

    now = utc_now_iso()
    updated_records: list[dict[str, Any]] = []

    for rec in db["tracking"]:
        if bus_id and rec["bus_id"] != bus_id and rec["bus_number"].lower() != bus_id.lower():
            continue
        stops = routes_by_bus.get(rec["bus_number"], [])
        if len(stops) < 2:
            continue

        current_order = int(rec.get("current_stop_order", 1))
        progress = float(rec.get("segment_progress", 0.0)) + 0.14

        if current_order >= len(stops):
            current_order = 1
            progress = 0.0

        while progress >= 1.0:
            progress -= 1.0
            current_order += 1
            if current_order >= len(stops):
                # Loop smoothly back to the start of the route for continuous demo
                current_order = 1
                progress = 0.0
                break

        start_stop = stops[current_order - 1]
        end_stop = stops[min(current_order, len(stops) - 1)]

        new_lat = float(start_stop["latitude"]) + (
            float(end_stop["latitude"]) - float(start_stop["latitude"])
        ) * progress
        new_lon = float(start_stop["longitude"]) + (
            float(end_stop["longitude"]) - float(start_stop["longitude"])
        ) * progress

        # Slight realistic speed variation around configured average speed
        base_speed = float(rec.get("speed_kmph") or AVG_BUS_SPEED_KMPH)
        if rec.get("status") == "Delayed":
            speed = max(14.0, min(22.0, base_speed + (0.8 if progress > 0.5 else -0.8)))
        else:
            speed = max(20.0, min(36.0, base_speed + (1.0 if int(progress * 10) % 2 == 0 else -1.0)))

        rec["latitude"] = round(new_lat, 6)
        rec["longitude"] = round(new_lon, 6)
        rec["current_stop_order"] = current_order
        rec["segment_progress"] = round(progress, 3)
        rec["next_stop"] = end_stop["stop_name"]
        rec["speed_kmph"] = round(speed, 1)
        rec["timestamp"] = now
        rec["data_source"] = "DEMO DATA"
        updated_records.append(dict(rec))

    save_demo_db(db)

    # Check whether any simulated bus is approaching a subscribed stop
    for rec in updated_records:
        stops = routes_by_bus.get(rec["bus_number"], [])
        check_and_trigger_alerts(rec, stops)

    return updated_records


def check_and_trigger_alerts(tracking: dict[str, Any], stops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Trigger Amazon SNS (AWS mode) or simulated notification logs (Demo mode)
    when a tracked bus is within ALERT_DISTANCE_THRESHOLD_KM of a subscribed stop.
    Includes cooldown throttling to avoid duplicate spam notifications.
    """
    triggered: list[dict[str, Any]] = []
    if not stops:
        return triggered

    eta_rows, _, _, _ = compute_stop_etas(stops, tracking)
    stop_lookup = {row["stop_name"].lower(): row for row in eta_rows}
    bus_num = tracking["bus_number"]
    now_dt = datetime.now(timezone.utc)

    for sub in get_all_subscriptions():
        if sub.get("bus_number", "").lower() != bus_num.lower():
            continue
        dest_key = sub.get("destination_stop", "").lower()
        row = stop_lookup.get(dest_key)
        if not row or row["status"] == "Passed":
            continue
        if row["distance_km"] > ALERT_DISTANCE_THRESHOLD_KM:
            continue

        last_sent = parse_iso(sub.get("last_notified_at"))
        if last_sent and (now_dt - last_sent) < timedelta(minutes=ALERT_COOLDOWN_MINUTES):
            continue

        eta_min = row["eta_minutes"]
        subject = f"CityTrack Alert: Bus {bus_num} approaching {row['stop_name']}"
        body = (
            f"Hello commuter,\n\n"
            f"Bus {bus_num} is approximately {row['distance_km']:.2f} km away from "
            f"{row['stop_name']}.\n"
            f"Estimated arrival time: {eta_min} min(s).\n"
            f"Data Source: {tracking.get('data_source', 'DEMO DATA')}\n\n"
            f"— Cloud-Based City Bus Tracking & Alerts System"
        )

        if APP_MODE == "aws":
            if not SNS_TOPIC_ARN:
                logger.warning("SNS_TOPIC_ARN not set; skipping real SNS publish.")
                continue
            try:
                aws.sns.publish(
                    TopicArn=SNS_TOPIC_ARN,
                    Subject=subject[:100],
                    Message=body,
                    MessageAttributes={
                        "bus_number": {"DataType": "String", "StringValue": bus_num},
                        "destination_stop": {"DataType": "String", "StringValue": row["stop_name"]},
                    },
                )
                sub["last_notified_at"] = now_dt.isoformat()
                save_subscription(sub)
                triggered.append({"subscription_id": sub["subscription_id"], "channel": "AWS_SNS"})
            except (ClientError, BotoCoreError, NoCredentialsError) as exc:
                logger.error("Failed publishing SNS notification: %s", exc)
        else:
            log_entry = {
                "log_id": f"LOG-{uuid.uuid4().hex[:8].upper()}",
                "subscription_id": sub["subscription_id"],
                "bus_number": bus_num,
                "destination_stop": row["stop_name"],
                "email": sub["email"],
                "message": (
                    f"[DEMO SNS] Bus {bus_num} is {row['distance_km']:.2f} km from "
                    f"{row['stop_name']} (ETA ~{eta_min} min)."
                ),
                "channel": "SIMULATED_SNS",
                "timestamp": now_dt.isoformat(),
            }
            record_demo_notification(log_entry)
            sub["last_notified_at"] = now_dt.isoformat()
            save_subscription(sub)
            triggered.append(log_entry)

    return triggered


def enrich_tracking_payload(bus: dict[str, Any], tracking: dict[str, Any], selected_stop: str | None = None) -> dict[str, Any]:
    stops = get_stops_for_bus(bus["bus_number"])
    eta_rows, next_stop_name, next_stop_eta, next_stop_dist = compute_stop_etas(stops, tracking)

    selected_eta = None
    if selected_stop:
        for row in eta_rows:
            if row["stop_name"].lower() == selected_stop.strip().lower():
                selected_eta = row
                break

    return {
        "bus_id": bus["bus_id"],
        "bus_number": bus["bus_number"],
        "bus_type": bus.get("bus_type", "City Bus"),
        "frequency": bus.get("frequency", "Regular"),
        "source": bus["source"],
        "destination": bus["destination"],
        "status": tracking.get("status", bus.get("status", "Running")),
        "latitude": float(tracking["latitude"]),
        "longitude": float(tracking["longitude"]),
        "speed_kmph": float(tracking.get("speed_kmph") or AVG_BUS_SPEED_KMPH),
        "timestamp": tracking.get("timestamp", utc_now_iso()),
        "next_stop": next_stop_name,
        "next_stop_distance_km": next_stop_dist,
        "next_stop_eta_minutes": next_stop_eta,
        "current_stop_order": int(tracking.get("current_stop_order", 1)),
        "total_stops": len(stops),
        "stops": eta_rows,
        "selected_stop_eta": selected_eta,
        "avg_speed_config_kmph": AVG_BUS_SPEED_KMPH,
        "data_source": tracking.get("data_source", "DEMO DATA" if APP_MODE == "demo" else "LIVE GPS"),
        "eta_disclaimer": (
            "Demo arrival times are estimates based on simulated GPS coordinates and average speed."
            if APP_MODE == "demo"
            else "Arrival times are estimates based on reported GPS coordinates and average speed."
        ),
    }


def search_buses(
    query: str = "",
    bus_number: str = "",
    source: str = "",
    destination: str = "",
    status: str = "",
) -> list[dict[str, Any]]:
    buses = get_all_buses()
    routes = get_all_routes()
    stops_by_bus: dict[str, list[dict[str, Any]]] = {}
    for stop in routes:
        stops_by_bus.setdefault(stop["bus_number"], []).append(stop)
    for num in stops_by_bus:
        stops_by_bus[num].sort(key=lambda s: int(s["stop_order"]))

    q = query.strip().lower()
    bn = bus_number.strip().lower()
    src = source.strip().lower()
    dst = destination.strip().lower()
    st = status.strip().lower()

    results: list[dict[str, Any]] = []
    for bus in buses:
        bus_stops = stops_by_bus.get(bus["bus_number"], [])
        stop_names_lower = [s["stop_name"].lower() for s in bus_stops]

        if st and st != "all" and bus.get("status", "").lower() != st:
            continue

        if bn and bn not in bus.get("bus_number", "").lower():
            continue

        if src and dst:
            # Find ordered indices so source appears before destination along the route
            src_matches = [i for i, name in enumerate(stop_names_lower) if src in name]
            dst_matches = [i for i, name in enumerate(stop_names_lower) if dst in name]
            if not src_matches or not dst_matches:
                # Fallback check against bus header fields
                if not (src in bus["source"].lower() and dst in bus["destination"].lower()):
                    continue
            elif not any(si < di for si in src_matches for di in dst_matches):
                # Allow reverse lookup hint? Keep strict directional match first
                continue
        elif src:
            if not any(src in name for name in stop_names_lower) and src not in bus["source"].lower():
                continue
        elif dst:
            if not any(dst in name for name in stop_names_lower) and dst not in bus["destination"].lower():
                continue

        if q:
            haystack = " ".join(
                [
                    bus.get("bus_number", ""),
                    bus.get("source", ""),
                    bus.get("destination", ""),
                    bus.get("bus_type", ""),
                    " ".join(stop_names_lower),
                ]
            ).lower()
            if q not in haystack:
                continue

        enriched = dict(bus)
        enriched["total_stops"] = len(bus_stops)
        enriched["stops"] = [s["stop_name"] for s in bus_stops]
        results.append(enriched)

    return results


# ---------------------------------------------------------------------------
# Web Page Routes (No login / No authentication)
# ---------------------------------------------------------------------------
@app.route("/")
def home_page():
    buses = search_buses()
    popular_buses = [b for b in buses if b.get("popular")][:4] or buses[:4]
    stops = get_unique_stops()
    tracking_count = len(get_all_tracking())
    return render_template(
        "index.html",
        active_page="home",
        buses=buses,
        popular_buses=popular_buses,
        stops=stops,
        stats={
            "total_buses": len(buses),
            "total_stops": len(stops),
            "active_tracking": tracking_count,
            "avg_speed": int(AVG_BUS_SPEED_KMPH),
        },
        app_mode=APP_MODE,
    )


@app.route("/buses")
def buses_page():
    query = request.args.get("q", "")
    bus_number = request.args.get("bus_number", "")
    source = request.args.get("source", "")
    destination = request.args.get("destination", "")
    status = request.args.get("status", "")
    results = search_buses(query=query, bus_number=bus_number, source=source, destination=destination, status=status)
    return render_template(
        "buses.html",
        active_page="buses",
        buses=results,
        stops=get_unique_stops(),
        filters={
            "q": query,
            "bus_number": bus_number,
            "source": source,
            "destination": destination,
            "status": status,
        },
        app_mode=APP_MODE,
    )


@app.route("/routes")
def routes_page():
    all_buses = search_buses()
    selected = request.args.get("bus", "").strip()
    if not selected and all_buses:
        selected = all_buses[0]["bus_number"]
    selected_bus = next(
        (b for b in all_buses if b["bus_number"].lower() == selected.lower()),
        all_buses[0] if all_buses else None,
    )
    selected_stops = get_stops_for_bus(selected_bus["bus_number"]) if selected_bus else []
    return render_template(
        "routes.html",
        active_page="routes",
        buses=all_buses,
        selected_bus=selected_bus,
        selected_stops=selected_stops,
        app_mode=APP_MODE,
    )


@app.route("/tracking")
def tracking_page():
    all_buses = get_all_buses()
    selected = request.args.get("bus", "").strip()
    if not selected and all_buses:
        selected = all_buses[0]["bus_number"]
    return render_template(
        "tracking.html",
        active_page="tracking",
        buses=all_buses,
        selected_bus_number=selected,
        avg_speed=AVG_BUS_SPEED_KMPH,
        app_mode=APP_MODE,
    )


@app.route("/alerts")
def alerts_page():
    all_buses = search_buses()
    selected = request.args.get("bus", "").strip()
    return render_template(
        "alerts.html",
        active_page="alerts",
        buses=all_buses,
        selected_bus_number=selected,
        subscriptions=get_all_subscriptions(),
        notification_logs=get_notification_logs(),
        app_mode=APP_MODE,
        alert_distance_km=ALERT_DISTANCE_THRESHOLD_KM,
    )


@app.route("/about")
def about_page():
    return render_template(
        "about.html",
        active_page="about",
        app_mode=APP_MODE,
        aws_region=AWS_REGION,
        tables={
            "buses": DYNAMODB_BUSES_TABLE,
            "routes": DYNAMODB_ROUTES_TABLE,
            "tracking": DYNAMODB_TRACKING_TABLE,
            "alerts": DYNAMODB_ALERTS_TABLE,
        },
    )


# ---------------------------------------------------------------------------
# Health & System Status APIs
# ---------------------------------------------------------------------------
@app.route("/health")
def health_check():
    """Lightweight health check endpoint for EC2 / Load Balancer monitoring."""
    return jsonify({"status": "ok", "mode": APP_MODE, "timestamp": utc_now_iso()}), 200


@app.route("/api/status")
def api_status():
    try:
        bus_count = len(get_all_buses())
        stop_count = len(get_unique_stops())
        sub_count = len(get_all_subscriptions())
        storage_ok = True
        storage_error = None
    except (ClientError, BotoCoreError, NoCredentialsError, RuntimeError, OSError) as exc:
        bus_count = stop_count = sub_count = 0
        storage_ok = False
        storage_error = str(exc)

    return jsonify(
        {
            "app_mode": APP_MODE,
            "data_source": "DEMO DATA" if APP_MODE == "demo" else "AWS DYNAMODB + SNS",
            "storage_connected": storage_ok,
            "storage_error": storage_error,
            "avg_bus_speed_kmph": AVG_BUS_SPEED_KMPH,
            "alert_distance_threshold_km": ALERT_DISTANCE_THRESHOLD_KM,
            "aws_region": AWS_REGION,
            "sns_configured": bool(SNS_TOPIC_ARN) if APP_MODE == "aws" else False,
            "tables": {
                "buses": DYNAMODB_BUSES_TABLE,
                "routes": DYNAMODB_ROUTES_TABLE,
                "tracking": DYNAMODB_TRACKING_TABLE,
                "alerts": DYNAMODB_ALERTS_TABLE,
            },
            "counts": {
                "buses": bus_count,
                "unique_stops": stop_count,
                "alert_subscriptions": sub_count,
            },
        }
    )


# ---------------------------------------------------------------------------
# Bus Information & CRUD APIs
# ---------------------------------------------------------------------------
@app.route("/api/buses", methods=["GET"])
def api_get_buses():
    results = search_buses(
        query=request.args.get("q", ""),
        bus_number=request.args.get("bus_number", ""),
        source=request.args.get("source", ""),
        destination=request.args.get("destination", ""),
        status=request.args.get("status", ""),
    )
    return jsonify(
        {
            "count": len(results),
            "data_source": "DEMO DATA" if APP_MODE == "demo" else "AWS DYNAMODB",
            "buses": results,
        }
    )


@app.route("/api/buses", methods=["POST"])
def api_create_bus():
    payload = request.get_json(silent=True) or {}
    bus_number = str(payload.get("bus_number", "")).strip()
    source = str(payload.get("source", "")).strip()
    destination = str(payload.get("destination", "")).strip()
    status = str(payload.get("status", "On Time")).strip() or "On Time"

    if not bus_number or not source or not destination:
        return jsonify({"error": "bus_number, source, and destination are required."}), 400

    bus_id = str(payload.get("bus_id") or f"BUS-{bus_number.upper().replace(' ', '')}").strip()
    if get_bus_by_id_or_number(bus_id):
        return jsonify({"error": f"Bus '{bus_id}' already exists."}), 409

    record = {
        "bus_id": bus_id,
        "bus_number": bus_number,
        "source": source,
        "destination": destination,
        "status": status,
        "bus_type": str(payload.get("bus_type", "City Bus")).strip(),
        "frequency": str(payload.get("frequency", "Every 15 mins")).strip(),
        "popular": bool(payload.get("popular", False)),
    }
    upsert_bus(record)
    return jsonify({"message": "Bus created successfully.", "bus": record}), 201


@app.route("/api/buses/<identifier>", methods=["GET"])
def api_get_bus_detail(identifier: str):
    bus = get_bus_by_id_or_number(identifier)
    if not bus:
        return jsonify({"error": f"Bus '{identifier}' not found."}), 404
    stops = get_stops_for_bus(bus["bus_number"])
    tracking = get_tracking_for_bus(bus["bus_id"])
    return jsonify(
        {
            "bus": bus,
            "total_stops": len(stops),
            "stops": stops,
            "tracking": enrich_tracking_payload(bus, tracking) if tracking else None,
            "data_source": "DEMO DATA" if APP_MODE == "demo" else "AWS DYNAMODB",
        }
    )


@app.route("/api/buses/<bus_id>", methods=["PUT"])
def api_update_bus(bus_id: str):
    existing = get_bus_by_id_or_number(bus_id)
    if not existing:
        return jsonify({"error": f"Bus '{bus_id}' not found."}), 404
    payload = request.get_json(silent=True) or {}
    for field in ("bus_number", "source", "destination", "status", "bus_type", "frequency"):
        if field in payload and str(payload[field]).strip():
            existing[field] = str(payload[field]).strip()
    if "popular" in payload:
        existing["popular"] = bool(payload["popular"])
    upsert_bus(existing)
    return jsonify({"message": "Bus updated successfully.", "bus": existing})


@app.route("/api/buses/<bus_id>", methods=["DELETE"])
def api_delete_bus(bus_id: str):
    existing = get_bus_by_id_or_number(bus_id)
    if not existing:
        return jsonify({"error": f"Bus '{bus_id}' not found."}), 404
    remove_bus(existing["bus_id"])
    return jsonify({"message": f"Bus '{existing['bus_id']}' deleted."})


# ---------------------------------------------------------------------------
# Routes & Stops APIs
# ---------------------------------------------------------------------------
@app.route("/api/routes", methods=["GET"])
def api_get_routes():
    bus_number = request.args.get("bus_number", "").strip()
    if bus_number:
        stops = get_stops_for_bus(bus_number)
        if not stops:
            return jsonify({"error": f"No route found for bus '{bus_number}'."}), 404
        return jsonify({"bus_number": bus_number, "total_stops": len(stops), "stops": stops})

    grouped: dict[str, list[dict[str, Any]]] = {}
    for route in get_all_routes():
        grouped.setdefault(route["bus_number"], []).append(route)
    return jsonify({"count": len(grouped), "routes": grouped})


@app.route("/api/routes/<bus_number>", methods=["GET"])
def api_get_bus_route(bus_number: str):
    bus = get_bus_by_id_or_number(bus_number)
    if not bus:
        return jsonify({"error": f"Bus '{bus_number}' not found."}), 404
    stops = get_stops_for_bus(bus["bus_number"])
    return jsonify(
        {
            "bus": bus,
            "total_stops": len(stops),
            "stops": stops,
            "data_source": "DEMO DATA" if APP_MODE == "demo" else "AWS DYNAMODB",
        }
    )


@app.route("/api/stops", methods=["GET"])
def api_get_stops():
    bus_number = request.args.get("bus_number", "").strip()
    if bus_number:
        stops = get_stops_for_bus(bus_number)
        return jsonify({"bus_number": bus_number, "count": len(stops), "stops": stops})
    stops = get_unique_stops()
    return jsonify({"count": len(stops), "stops": stops})


# ---------------------------------------------------------------------------
# GPS Tracking & ETA APIs
# ---------------------------------------------------------------------------
@app.route("/api/tracking", methods=["GET"])
def api_get_all_tracking():
    if request.args.get("simulate") == "1" and APP_MODE == "demo":
        advance_demo_simulation()

    buses = {b["bus_id"]: b for b in get_all_buses()}
    enriched = []
    for rec in get_all_tracking():
        bus = buses.get(rec["bus_id"])
        if bus:
            enriched.append(enrich_tracking_payload(bus, rec))
    return jsonify(
        {
            "count": len(enriched),
            "mode": APP_MODE,
            "data_source": "DEMO DATA" if APP_MODE == "demo" else "LIVE GPS",
            "tracking": enriched,
        }
    )


@app.route("/api/tracking/<identifier>", methods=["GET"])
def api_get_bus_tracking(identifier: str):
    bus = get_bus_by_id_or_number(identifier)
    if not bus:
        return jsonify({"error": f"Bus '{identifier}' not found."}), 404

    if request.args.get("simulate") == "1" and APP_MODE == "demo":
        advance_demo_simulation(bus["bus_id"])

    tracking = get_tracking_for_bus(bus["bus_id"])
    if not tracking:
        return jsonify({"error": f"No tracking record found for bus '{bus['bus_number']}'."}), 404

    selected_stop = request.args.get("stop", "").strip() or None
    return jsonify(enrich_tracking_payload(bus, tracking, selected_stop=selected_stop))


@app.route("/api/tracking/simulate", methods=["POST"])
def api_simulate_gps():
    if APP_MODE != "demo":
        return jsonify({"error": "GPS simulation is disabled in AWS mode. Use POST /api/tracking/update."}), 400
    payload = request.get_json(silent=True) or {}
    bus_id = payload.get("bus_id") or payload.get("bus_number")
    updated = advance_demo_simulation(str(bus_id) if bus_id else None)
    return jsonify(
        {
            "message": "Simulated demo GPS positions updated.",
            "data_source": "DEMO DATA",
            "updated_count": len(updated),
            "tracking": updated,
        }
    )


@app.route("/api/tracking/update", methods=["POST"])
def api_update_gps():
    """
    Production-ready GPS ingestion endpoint.
    Accepts real GPS coordinates from onboard bus trackers / IoT gateways.
    """
    payload = request.get_json(silent=True) or {}
    identifier = str(payload.get("bus_id") or payload.get("bus_number") or "").strip()
    if not identifier:
        return jsonify({"error": "bus_id or bus_number is required."}), 400

    bus = get_bus_by_id_or_number(identifier)
    if not bus:
        return jsonify({"error": f"Bus '{identifier}' not found."}), 404

    coords = validate_coordinates(payload.get("latitude"), payload.get("longitude"))
    if coords is None:
        return jsonify({"error": "Valid latitude (-90 to 90) and longitude (-180 to 180) are required."}), 400
    lat, lon = coords

    speed_raw = payload.get("speed_kmph", AVG_BUS_SPEED_KMPH)
    try:
        speed_kmph = float(speed_raw)
        if not (0.0 <= speed_kmph <= 150.0):
            raise ValueError("Out of range")
    except (TypeError, ValueError):
        return jsonify({"error": "speed_kmph must be a number between 0 and 150."}), 400

    stops = get_stops_for_bus(bus["bus_number"])
    curr_order, next_stop_name, progress = infer_stop_progress_from_gps(stops, lat, lon)
    if payload.get("next_stop"):
        next_stop_name = str(payload["next_stop"]).strip()

    data_source = str(payload.get("data_source") or ("GPS API" if APP_MODE == "demo" else "LIVE GPS")).strip()
    timestamp = str(payload.get("timestamp") or utc_now_iso()).strip()
    status = str(payload.get("status") or bus.get("status", "Running")).strip()

    record = {
        "bus_id": bus["bus_id"],
        "bus_number": bus["bus_number"],
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "timestamp": timestamp,
        "next_stop": next_stop_name,
        "current_stop_order": curr_order,
        "segment_progress": progress,
        "speed_kmph": round(speed_kmph, 1),
        "status": status,
        "data_source": data_source,
    }
    upsert_tracking(record)
    alerts_triggered = check_and_trigger_alerts(record, stops)

    return jsonify(
        {
            "message": "GPS location updated successfully.",
            "tracking": enrich_tracking_payload(bus, record),
            "alerts_triggered": alerts_triggered,
        }
    ), 200


@app.route("/api/eta/<identifier>", methods=["GET"])
def api_get_eta(identifier: str):
    bus = get_bus_by_id_or_number(identifier)
    if not bus:
        return jsonify({"error": f"Bus '{identifier}' not found."}), 404
    tracking = get_tracking_for_bus(bus["bus_id"])
    if not tracking:
        return jsonify({"error": f"No tracking record found for bus '{bus['bus_number']}'."}), 404

    stop_name = request.args.get("stop", "").strip()
    stops = get_stops_for_bus(bus["bus_number"])
    eta_rows, next_stop_name, next_stop_eta, next_stop_dist = compute_stop_etas(stops, tracking)

    if stop_name:
        matched = next((r for r in eta_rows if r["stop_name"].lower() == stop_name.lower()), None)
        if not matched:
            return jsonify({"error": f"Stop '{stop_name}' is not on route {bus['bus_number']}."}), 404
        return jsonify(
            {
                "bus_number": bus["bus_number"],
                "stop": matched,
                "speed_kmph": float(tracking.get("speed_kmph") or AVG_BUS_SPEED_KMPH),
                "data_source": tracking.get("data_source", "DEMO DATA"),
                "disclaimer": "Arrival time is an estimate based on current GPS coordinates and average speed.",
            }
        )

    return jsonify(
        {
            "bus_number": bus["bus_number"],
            "next_stop": next_stop_name,
            "next_stop_distance_km": next_stop_dist,
            "next_stop_eta_minutes": next_stop_eta,
            "stops": eta_rows,
            "speed_kmph": float(tracking.get("speed_kmph") or AVG_BUS_SPEED_KMPH),
            "data_source": tracking.get("data_source", "DEMO DATA"),
            "disclaimer": "Arrival time is an estimate based on current GPS coordinates and average speed.",
        }
    )


# ---------------------------------------------------------------------------
# Email Arrival Alerts APIs (Amazon SNS in AWS Mode, Simulated Log in Demo)
# ---------------------------------------------------------------------------
@app.route("/api/alerts", methods=["GET"])
def api_get_alerts():
    return jsonify(
        {
            "mode": APP_MODE,
            "subscriptions": get_all_subscriptions(),
            "notification_logs": get_notification_logs(),
        }
    )


@app.route("/api/alerts", methods=["POST"])
def api_create_alert():
    payload = request.get_json(silent=True) or {}
    email = str(payload.get("email", "")).strip().lower()
    bus_number = str(payload.get("bus_number", "")).strip()
    destination_stop = str(payload.get("destination_stop", "")).strip()

    if not email or not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if not bus_number:
        return jsonify({"error": "Please select a bus number."}), 400
    if not destination_stop:
        return jsonify({"error": "Please select a destination bus stop."}), 400

    bus = get_bus_by_id_or_number(bus_number)
    if not bus:
        return jsonify({"error": f"Bus '{bus_number}' was not found."}), 404

    stops = get_stops_for_bus(bus["bus_number"])
    matched_stop = next(
        (s["stop_name"] for s in stops if s["stop_name"].lower() == destination_stop.lower()),
        None,
    )
    if not matched_stop:
        return jsonify(
            {"error": f"Stop '{destination_stop}' does not belong to Bus {bus['bus_number']}."}
        ), 400

    # Prevent duplicate subscriptions for the same email + bus + stop
    for existing in get_all_subscriptions():
        if (
            existing.get("email", "").lower() == email
            and existing.get("bus_number", "").lower() == bus["bus_number"].lower()
            and existing.get("destination_stop", "").lower() == matched_stop.lower()
        ):
            return jsonify(
                {"error": "This email is already subscribed for arrival alerts on that bus and stop."}
            ), 409

    subscription_id = f"SUB-{uuid.uuid4().hex[:8].upper()}"
    created_at = utc_now_iso()
    sns_arn = None
    status = "Demo Active"
    message = (
        f"[DEMO MODE] Subscribed {email} to simulated SNS arrival alerts for "
        f"Bus {bus['bus_number']} at {matched_stop}. No real email was sent."
    )

    if APP_MODE == "aws":
        if not SNS_TOPIC_ARN:
            return jsonify(
                {"error": "SNS_TOPIC_ARN is not configured on the server. Please configure AWS SNS first."}
            ), 503
        try:
            response = aws.sns.subscribe(
                TopicArn=SNS_TOPIC_ARN,
                Protocol="email",
                Endpoint=email,
                ReturnSubscriptionArn=True,
                Attributes={
                    "FilterPolicy": json.dumps(
                        {
                            "bus_number": [bus["bus_number"]],
                            "destination_stop": [matched_stop],
                        }
                    )
                },
            )
            sns_arn = response.get("SubscriptionArn")
            status = "Pending Confirmation"
            message = (
                f"Subscription created via Amazon SNS! Please check {email} and click "
                f"'Confirm subscription' to start receiving bus arrival alerts."
            )
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.error("Amazon SNS subscribe error: %s", exc)
            return jsonify({"error": f"Failed to subscribe via Amazon SNS: {exc}"}), 502

    sub_record = {
        "subscription_id": subscription_id,
        "email": email,
        "bus_number": bus["bus_number"],
        "destination_stop": matched_stop,
        "created_at": created_at,
        "status": status,
        "sns_subscription_arn": sns_arn,
        "last_notified_at": None,
    }
    save_subscription(sub_record)

    if APP_MODE == "demo":
        record_demo_notification(
            {
                "log_id": f"LOG-{uuid.uuid4().hex[:8].upper()}",
                "subscription_id": subscription_id,
                "bus_number": bus["bus_number"],
                "destination_stop": matched_stop,
                "email": email,
                "message": (
                    f"[DEMO SNS] Alert subscription registered for Bus {bus['bus_number']} "
                    f"→ {matched_stop} ({email})."
                ),
                "channel": "SIMULATED_SNS",
                "timestamp": created_at,
            }
        )

    return jsonify(
        {
            "message": message,
            "mode": APP_MODE,
            "subscription": sub_record,
        }
    ), 201


@app.route("/api/alerts/<subscription_id>", methods=["DELETE"])
def api_delete_alert(subscription_id: str):
    removed = remove_subscription(subscription_id)
    if not removed:
        return jsonify({"error": f"Subscription '{subscription_id}' not found."}), 404

    if APP_MODE == "aws" and removed.get("sns_subscription_arn"):
        arn = removed["sns_subscription_arn"]
        if arn.startswith("arn:aws:sns:"):
            try:
                aws.sns.unsubscribe(SubscriptionArn=arn)
            except (ClientError, BotoCoreError, NoCredentialsError) as exc:
                logger.warning("SNS unsubscribe warning for %s: %s", arn, exc)

    return jsonify({"message": "Alert subscription removed successfully.", "subscription_id": subscription_id})


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------
@app.errorhandler(404)
def handle_404(error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "API endpoint not found."}), 404
    return (
        render_template(
            "index.html",
            active_page="home",
            buses=search_buses(),
            popular_buses=search_buses()[:4],
            stops=get_unique_stops(),
            stats={
                "total_buses": len(get_all_buses()),
                "total_stops": len(get_unique_stops()),
                "active_tracking": len(get_all_tracking()),
                "avg_speed": int(AVG_BUS_SPEED_KMPH),
            },
            app_mode=APP_MODE,
            error_message="The page you requested was not found. You've been returned to the homepage.",
        ),
        404,
    )


@app.errorhandler(500)
def handle_500(error):
    logger.exception("Internal server error: %s", error)
    if request.path.startswith("/api/"):
        return jsonify({"error": "Internal server error. Please try again later."}), 500
    return jsonify({"error": "Internal server error."}), 500


# Ensure demo data file exists when imported by Gunicorn in demo mode
if APP_MODE == "demo":
    load_demo_db()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug_flag = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    logger.info("Starting City Bus Tracking System on http://127.0.0.1:%d (mode=%s)", port, APP_MODE)
    app.run(host="0.0.0.0", port=port, debug=debug_flag)

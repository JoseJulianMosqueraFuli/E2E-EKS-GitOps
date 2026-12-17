import math
import re
from datetime import UTC, datetime
from urllib.parse import urlsplit

import requests

from src.pipelines.serving import MODEL_NAME_HEADER, MODEL_VERSION_HEADER

SENSORS = (
    "flow_mean_l_min",
    "pressure_mean_bar",
    "motor_power_mean_w",
    "temperature_mean_c",
    "vibration_mean_mm_s",
)


def _cycle_time(observed_at: str | None, demo: bool) -> str:
    if type(demo) is not bool:
        raise ValueError("The simulation flag must be boolean")
    now = datetime.now(UTC)
    if demo:
        return now.isoformat()
    if not isinstance(observed_at, str):
        raise ValueError("A cycle timestamp is required")
    try:
        cycle = datetime.fromisoformat(observed_at)
    except ValueError:
        raise ValueError("Invalid cycle timestamp") from None
    if cycle.tzinfo is None or cycle > now:
        raise ValueError("The cycle timestamp must include a time zone and cannot be in the future")
    return cycle.isoformat()


def _cycle_means(readings: dict) -> dict[str, float]:
    if not isinstance(readings, dict) or readings.keys() != set(SENSORS):
        raise ValueError("Expected exactly five pump sensor means")
    if any(type(value) not in (int, float) for value in readings.values()):
        raise ValueError("Sensor means must be numbers")
    try:
        means = {name: float(readings[name]) for name in SENSORS}
    except OverflowError:
        raise ValueError("Sensor means are out of range") from None
    if not all(math.isfinite(value) for value in means.values()):
        raise ValueError("Sensor means must be finite")
    return means


def inspect_pump(
    url: str, asset: str, readings: dict, observed_at: str | None, demo: bool
) -> dict:
    if not isinstance(asset, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", asset):
        raise ValueError("Invalid asset identifier")
    if not isinstance(url, str) or re.search(r"[\s\\?#]", url):
        raise ValueError("Invalid prediction URL")
    endpoint = urlsplit(url)
    if (
        endpoint.scheme not in ("http", "https")
        or not endpoint.hostname
        or endpoint.port == 0
        or endpoint.username is not None
        or endpoint.path != "/invocations"
    ):
        raise ValueError("Expected an HTTP(S) /invocations URL without credentials")
    timestamp = _cycle_time(observed_at, demo)
    payload = {"dataframe_records": [_cycle_means(readings)]}
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.post(url, json=payload, timeout=10, allow_redirects=False)
    except requests.RequestException:
        raise ValueError("Pump prediction service unavailable") from None
    if response.status_code != 200:
        raise ValueError(f"Pump prediction request failed with HTTP {response.status_code}")
    version = response.headers.get(MODEL_VERSION_HEADER)
    if (
        response.headers.get(MODEL_NAME_HEADER) != "pump-leak"
        or not isinstance(version, str)
        or not re.fullmatch(r"[1-9][0-9]{0,18}", version)
    ):
        raise ValueError("Missing or invalid pump-leak model identity")
    try:
        body = response.json()
    except (ValueError, RecursionError):
        raise ValueError("Invalid prediction response") from None
    predictions = body.get("predictions") if isinstance(body, dict) else None
    if (
        not isinstance(predictions, list)
        or len(predictions) != 1
        or type(predictions[0]) is not int
        or predictions[0] not in (0, 1)
    ):
        raise ValueError("Expected one binary pump signal")
    return {
        "model": "pump-leak",
        "version": version,
        "asset": asset,
        "signal": predictions[0],
        "observed_at": timestamp,
        "demo": demo,
    }

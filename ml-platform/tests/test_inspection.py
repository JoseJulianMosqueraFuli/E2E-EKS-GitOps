from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest
import requests

from src.pipelines.inspection import inspect_pump

URL = "https://inference.example.test/invocations"
OBSERVED = "2025-02-08T16:30:00-05:00"
MEANS = {
    "flow_mean_l_min": 6.38,
    "pressure_mean_bar": 160.5,
    "motor_power_mean_w": 2562,
    "temperature_mean_c": 35.86,
    "vibration_mean_mm_s": 0.55,
}


@pytest.fixture(autouse=True)
def service(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    factory = MagicMock()
    monkeypatch.setattr(requests, "Session", factory)
    session = factory.return_value.__enter__.return_value
    response = session.post.return_value
    response.status_code = 200
    response.headers = {"X-Model-Name": "pump-leak", "X-Model-Version": "12"}
    response.json.return_value = {"predictions": [1]}
    return session


def test_only_sensor_means_reach_service(service: MagicMock) -> None:
    report = inspect_pump(URL, "PUMP-01", MEANS, OBSERVED, False)
    assert service.trust_env is False
    service.post.assert_called_once_with(
        URL, json={"dataframe_records": [MEANS]}, timeout=10, allow_redirects=False
    )
    assert report == {
        "model": "pump-leak",
        "version": "12",
        "asset": "PUMP-01",
        "signal": 1,
        "observed_at": OBSERVED,
        "demo": False,
    }


def test_demo_marks_simulation_at_current_time(service: MagicMock) -> None:
    service.post.return_value.json.return_value = {"predictions": [0]}
    start = datetime.now(UTC)
    result = inspect_pump("http://127.0.0.1:8080/invocations", "a.b_3", MEANS, None, True)
    assert start <= datetime.fromisoformat(result["observed_at"]) <= datetime.now(UTC)
    assert result["demo"] is True
    assert result["signal"] == 0


@pytest.mark.parametrize(
    "url",
    [
        "file:///invocations",
        "https:///invocations",
        "http://user:password@service/invocations",
        "https://service/invocations?token=invalid",
        "https://service/not-invocations",
        "https://service:90000/invocations",
    ],
)
def test_invalid_url_is_not_called(service: MagicMock, url: str) -> None:
    with pytest.raises(ValueError):
        inspect_pump(url, "pump", MEANS, OBSERVED, False)
    service.post.assert_not_called()


@pytest.mark.parametrize("asset", ["", "bomba/1", "á", "x" * 65, "two words"])
def test_invalid_asset_is_rejected(service: MagicMock, asset: str) -> None:
    with pytest.raises(ValueError):
        inspect_pump(URL, asset, MEANS, OBSERVED, False)
    service.post.assert_not_called()


@pytest.mark.parametrize(
    "observed_at",
    [None, "invalid", "2025-02-08T16:30:00", (datetime.now(UTC) + timedelta(days=1)).isoformat()],
)
def test_field_cycle_requires_nonfuture_timestamp_with_zone(
    service: MagicMock, observed_at: str | None
) -> None:
    with pytest.raises(ValueError):
        inspect_pump(URL, "pump", MEANS, observed_at, False)
    service.post.assert_not_called()


@pytest.mark.parametrize(
    "readings",
    [
        {},
        {**MEANS, "pump_leak": 1},
        {**MEANS, "flow_mean_l_min": True},
        {**MEANS, "flow_mean_l_min": "6.38"},
        {**MEANS, "flow_mean_l_min": float("nan")},
        {**MEANS, "flow_mean_l_min": float("inf")},
        {**MEANS, "flow_mean_l_min": 10**400},
    ],
)
def test_only_finite_sensor_means_are_accepted(service: MagicMock, readings: dict) -> None:
    with pytest.raises(ValueError):
        inspect_pump(URL, "pump", readings, OBSERVED, False)
    service.post.assert_not_called()


@pytest.mark.parametrize("status", [204, 302, 400, 503])
def test_non_success_is_never_a_signal(service: MagicMock, status: int) -> None:
    service.post.return_value.status_code = status
    with pytest.raises(ValueError, match=f"HTTP {status}"):
        inspect_pump(URL, "pump", MEANS, OBSERVED, False)
    service.post.return_value.json.assert_not_called()


def test_timeout_does_not_leak_server_data(service: MagicMock) -> None:
    service.post.side_effect = requests.Timeout("private")
    with pytest.raises(ValueError, match="unavailable") as failure:
        inspect_pump(URL, "pump", MEANS, OBSERVED, False)
    assert "private" not in str(failure.value)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"X-Model-Name": "other", "X-Model-Version": "2"},
        {"X-Model-Name": "pump-leak", "X-Model-Version": "champion"},
        {"X-Model-Name": "pump-leak", "X-Model-Version": "0"},
    ],
)
def test_signal_requires_matching_model_and_version(service: MagicMock, headers: dict) -> None:
    service.post.return_value.headers = headers
    with pytest.raises(ValueError, match="model identity"):
        inspect_pump(URL, "pump", MEANS, OBSERVED, False)


@pytest.mark.parametrize("predictions", [None, [], [1, 0], [False], ["1"], [0.0], [2], [-1]])
def test_signal_requires_exactly_one_binary_integer(
    service: MagicMock, predictions: object
) -> None:
    service.post.return_value.json.return_value = {"predictions": predictions}
    with pytest.raises(ValueError, match="one binary"):
        inspect_pump(URL, "pump", MEANS, OBSERVED, False)


def test_malformed_response_is_not_a_signal(service: MagicMock) -> None:
    service.post.return_value.json.side_effect = ValueError("private")
    with pytest.raises(ValueError, match="Invalid prediction response"):
        inspect_pump(URL, "pump", MEANS, OBSERVED, False)

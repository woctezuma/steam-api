from __future__ import annotations

import pytest
import requests

from conftest import FAKE_APP_LIST
from steam_client import (
    InvalidAppDetailsError,
    SteamAPIError,
    SteamClient,
    normalize_app_id,
    parse_steam_catalog,
)


def app_payload(app_id="10", name="Game"):
    return {app_id: {"success": True, "data": {"type": "game", "name": name}}}


@pytest.mark.parametrize("value", [10, "10", "00010"])
def test_normalize_app_id(value):
    assert normalize_app_id(value) == "10"


@pytest.mark.parametrize("value", [0, -1, "abc", "", True, 1.5, None])
def test_normalize_app_id_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        normalize_app_id(value)


def test_parse_steam_catalog():
    assert parse_steam_catalog(FAKE_APP_LIST) == {
        "10": {"name": "Counter-Strike"},
        "20": {"name": "Team Fortress Classic"},
    }


@pytest.mark.parametrize("payload", [None, {}, {"applist": {"apps": []}}, {"applist": {"apps": [{}]}}])
def test_parse_steam_catalog_rejects_invalid_payloads(payload):
    with pytest.raises(SteamAPIError):
        parse_steam_catalog(payload)


def test_download_json_uses_timeout_and_params(client, response_factory):
    client.session.get.return_value = response_factory(payload={"ok": True})
    result = client.download_json("https://example.test", params={"a": "b"})
    assert result == {"ok": True}
    client.session.get.assert_called_once_with(
        "https://example.test",
        params={"a": "b"},
        timeout=client.timeout,
    )


def test_download_json_retries_server_errors(client, response_factory):
    client.max_attempts = 3
    client.session.get.side_effect = [
        response_factory(status_code=500),
        response_factory(status_code=200, payload={"ok": True}),
    ]
    assert client.download_json("https://example.test") == {"ok": True}
    assert client.session.get.call_count == 2


def test_download_json_bounds_persistent_failures(client, response_factory):
    client.max_attempts = 3
    client.session.get.return_value = response_factory(status_code=503)
    with pytest.raises(SteamAPIError) as error:
        client.download_json("https://example.test")
    assert error.value.status_code == 503
    assert client.session.get.call_count == 3


def test_download_json_does_not_retry_permanent_errors(client, response_factory):
    client.session.get.return_value = response_factory(status_code=404)
    with pytest.raises(SteamAPIError) as error:
        client.download_json("https://example.test")
    assert error.value.status_code == 404
    assert client.session.get.call_count == 1


def test_download_json_retries_timeouts(client):
    client.max_attempts = 2
    client.session.get.side_effect = requests.Timeout("slow")
    with pytest.raises(SteamAPIError):
        client.download_json("https://example.test")
    assert client.session.get.call_count == 2


def test_download_json_rejects_invalid_json(client, response_factory):
    client.max_attempts = 2
    client.session.get.return_value = response_factory(json_error=ValueError("bad JSON"))
    with pytest.raises(SteamAPIError) as error:
        client.download_json("https://example.test")
    assert error.value.status_code == 200
    assert client.session.get.call_count == 2


def test_download_json_honors_retry_after(client, response_factory):
    client.max_attempts = 2
    client.backoff_seconds = 1
    client.session.get.side_effect = [
        response_factory(status_code=429, headers={"Retry-After": "3"}),
        response_factory(payload={"ok": True}),
    ]
    client.download_json("https://example.test")
    client.sleep.assert_called_once_with(3)


def test_rate_limit_sleeps_and_resets_count(client, response_factory):
    client.rate_limit = 1
    client.rate_window_seconds = 10
    client.session.get.return_value = response_factory(payload={})
    client.download_json("https://example.test")
    client.download_json("https://example.test")
    client.sleep.assert_called_once_with(10)
    assert client._query_count == 1


def test_save_and_load_json_are_atomic_and_utf8(client):
    path = client.data_dir / "nested" / "data.json"
    payload = {"name": "Café", "values": [1, 2]}
    assert client.save_json(path, payload)
    assert client.load_json(path) == payload
    assert "Café" in path.read_text(encoding="utf-8")
    assert list(path.parent.glob(f".{path.name}.*")) == []


def test_load_json_rejects_malformed_cache(client):
    path = client.data_dir / "broken.json"
    path.parent.mkdir(parents=True)
    path.write_text("not JSON", encoding="utf-8")
    with pytest.raises(SteamAPIError):
        client.load_json(path)


def test_load_json_rejects_invalid_utf8(client):
    path = client.data_dir / "invalid-utf8.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff")
    with pytest.raises(SteamAPIError):
        client.load_json(path)


def test_catalog_is_downloaded_then_cached(client, response_factory):
    client.session.get.return_value = response_factory(payload=FAKE_APP_LIST)
    first = client.load_catalog()
    second = client.load_catalog()
    assert first == second
    assert client.session.get.call_count == 1
    assert client.catalog_path().name == "20240102_steam_catalog.json"


def test_invalid_catalog_cache_is_not_accepted(client):
    client.save_json(client.catalog_path(), {})
    with pytest.raises(SteamAPIError):
        client.load_catalog()
    client.session.get.assert_not_called()


def test_steamspy_catalog_is_validated_and_cached(client, response_factory):
    client.session.get.return_value = response_factory(payload={"10": {"name": "Game"}})
    assert client.load_steamspy_catalog() == {"10": {"name": "Game"}}
    assert client.load_steamspy_catalog() == {"10": {"name": "Game"}}
    assert client.session.get.call_count == 1
    assert client.session.get.call_args.kwargs["params"] == {"request": "all", "page": "0"}


def test_app_details_are_cached_and_overwrite_downloads(client, response_factory):
    client.session.get.side_effect = [
        response_factory(payload=app_payload(name="Old")),
        response_factory(payload=app_payload(name="New")),
    ]
    assert client.load_app_details(10)["name"] == "Old"
    assert client.load_app_details("10")["name"] == "Old"
    assert client.session.get.call_count == 1
    assert client.load_app_details(10, overwrite=True)["name"] == "New"
    assert client.session.get.call_count == 2
    assert client.read_app_details(10)["name"] == "New"


def test_invalid_app_details_are_distinguished(client, response_factory):
    client.session.get.return_value = response_factory(payload={"10": {"success": False}})
    with pytest.raises(InvalidAppDetailsError) as error:
        client.download_app_details(10)
    assert error.value.app_id == "10"
    assert error.value.status_code == 200


def test_empty_cached_app_details_are_rejected(client):
    client.save_json(client.app_details_path(10), {})
    with pytest.raises(SteamAPIError):
        client.read_app_details(10)


def test_app_details_require_a_valid_type(client, response_factory):
    client.session.get.return_value = response_factory(payload={"10": {"success": True, "data": {"name": "Missing type"}}})
    with pytest.raises(InvalidAppDetailsError, match="type"):
        client.download_app_details(10)
    client.save_json(client.app_details_path(10), {"name": "Missing type"})
    with pytest.raises(SteamAPIError, match="type"):
        client.read_app_details(10)


def test_missing_cached_app_details_are_reported(client):
    with pytest.raises(SteamAPIError):
        client.read_app_details(10)


def test_append_app_id_creates_parent_and_normalizes(client):
    path = client.data_dir / "logs" / "seen.txt"
    client.append_app_id(path, "00010")
    client.append_app_id(path, 20)
    assert path.read_text(encoding="utf-8") == "10\n20\n"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"timeout": 0},
        {"max_attempts": 0},
        {"backoff_seconds": -1},
        {"rate_limit": 0},
        {"rate_window_seconds": -1},
    ],
)
def test_client_validates_configuration(tmp_path, kwargs):
    with pytest.raises(ValueError):
        SteamClient(data_dir=tmp_path, **kwargs)

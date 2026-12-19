from __future__ import annotations

from unittest import mock

import pytest

import steam_catalog_utils as catalog
from steam_client import SteamAPIError, SteamClient


def test_download_steam_catalog_success():
    client = mock.Mock(spec=SteamClient)
    client.download_catalog.return_value = {"10": {"name": "Game"}}
    assert catalog.download_steam_catalog(client) == ({"10": {"name": "Game"}}, True, 200)


def test_download_steam_catalog_failure_is_truthful():
    client = mock.Mock(spec=SteamClient)
    client.download_catalog.side_effect = SteamAPIError("unavailable", 503)
    assert catalog.download_steam_catalog(client) == ({}, False, 503)


def test_load_steam_catalog_success_and_failure():
    client = mock.Mock(spec=SteamClient)
    client.load_catalog.return_value = {"10": {"name": "Game"}}
    assert catalog.load_steam_catalog(client) == ({"10": {"name": "Game"}}, True, None)
    client.load_catalog.side_effect = SteamAPIError("broken cache")
    assert catalog.load_steam_catalog(client) == ({}, False, None)


def test_main_returns_false_on_failure(capsys):
    client = mock.Mock(spec=SteamClient)
    client.load_catalog.side_effect = SteamAPIError("unavailable", 503)
    assert not catalog.main(client)
    assert "unavailable" in capsys.readouterr().err


def test_main_returns_true_on_success():
    client = mock.Mock(spec=SteamClient)
    client.load_catalog.return_value = {"10": {"name": "Game"}}
    assert catalog.main(client)


def test_catalog_filename_uses_injected_date_and_creates_directory(tmp_path):
    filename = catalog.get_json_filename_for_steam_catalog(tmp_path, lambda: "20240102")
    assert filename == str(tmp_path / "20240102_steam_catalog.json")
    assert tmp_path.is_dir()


def test_cli_uses_client_and_returns_success(tmp_path):
    client = mock.Mock(spec=SteamClient)
    client.load_catalog.return_value = {"10": {"name": "Game"}}
    with mock.patch.object(catalog, "SteamClient", return_value=client) as client_class:
        result = catalog.cli(
            [
                "--data-dir",
                str(tmp_path),
                "--timeout",
                "5",
                "--max-attempts",
                "2",
            ]
        )
    assert result == 0
    client_class.assert_called_once_with(data_dir=tmp_path, timeout=5.0, max_attempts=2)


def test_cli_returns_failure(tmp_path):
    client = mock.Mock(spec=SteamClient)
    client.load_catalog.side_effect = SteamAPIError("unavailable")
    with mock.patch.object(catalog, "SteamClient", return_value=client):
        assert catalog.cli(["--data-dir", str(tmp_path)]) == 1


def test_cli_rejects_invalid_client_configuration(tmp_path):
    with pytest.raises(SystemExit) as error:
        catalog.cli(["--data-dir", str(tmp_path), "--max-attempts", "0"])
    assert error.value.code == 2

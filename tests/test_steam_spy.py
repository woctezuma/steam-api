from __future__ import annotations

from unittest import mock

import pytest

import steam_spy as spy
from steam_client import InvalidAppDetailsError, SteamAPIError, SteamClient


def write_log(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{value}\n" for value in values), encoding="utf-8")


def test_load_text_file_missing_creates_empty_set_and_file(tmp_path):
    path = tmp_path / "nested" / "seen.txt"
    assert spy.load_text_file(path) == set()
    assert path.exists()


def test_load_text_file_filters_blanks_and_normalizes_ids(tmp_path):
    path = tmp_path / "seen.txt"
    path.write_text("00010\n\n20\n", encoding="utf-8")
    assert spy.load_text_file(path) == {"10", "20"}


def test_load_text_file_rejects_invalid_ids(tmp_path):
    path = tmp_path / "seen.txt"
    path.write_text("10\ninvalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        spy.load_text_file(path)


def test_load_previously_seen_app_ids_can_exclude_faulty(client):
    write_log(client.data_dir / "successful_appIDs.txt", [10])
    write_log(client.data_dir / "faulty_appIDs.txt", [20])
    assert spy.load_previously_seen_app_ids(data_dir=client.data_dir) == {"10", "20"}
    assert spy.load_previously_seen_app_ids(False, client.data_dir) == {"10"}


def test_select_app_ids_sorts_and_skips_seen():
    assert spy.select_app_ids(["100", "20", "9"], {"20"}) == ["9", "100"]


def test_select_app_ids_limit_and_zero():
    assert spy.select_app_ids(["100", "20", "9"], set(), limit=2) == ["9", "20"]
    assert spy.select_app_ids(["100"], set(), limit=0) == []


def test_select_app_ids_normalizes_specific_ids_and_overrides_seen():
    assert spy.select_app_ids([], {"10"}, specific_app_ids=[20, "00010", 20]) == ["10", "20"]


@pytest.mark.parametrize("limit", [-1, 1.5, True])
def test_select_app_ids_rejects_invalid_limits(limit):
    with pytest.raises(ValueError):
        spy.select_app_ids(["10"], set(), limit=limit)


def test_scrape_specific_id_downloads_and_logs_success(client):
    with mock.patch.object(client, "load_app_details", return_value={"type": "game"}) as load:
        result = spy.scrape_with_config(spy.ScrapeConfig(specific_app_ids=(10,)), client)
    assert result.selected == 1
    assert result.succeeded == 1
    assert result.downloaded == 1
    assert result.ok
    load.assert_called_once_with("10", overwrite=False)
    assert (client.data_dir / "successful_appIDs.txt").read_text() == "10\n"


def test_scrape_uses_cache_without_downloading(client):
    client.save_json(client.app_details_path(10), {"type": "game", "name": "Cached"})
    with mock.patch.object(client, "download_app_details") as download:
        result = spy.scrape_with_config(spy.ScrapeConfig(specific_app_ids=("10",)), client)
    assert result.cached == 1
    assert result.downloaded == 0
    download.assert_not_called()


def test_scrape_overwrite_replaces_cache(client):
    client.save_json(client.app_details_path(10), {"type": "game", "name": "Old"})
    with mock.patch.object(client, "download_app_details", return_value={"type": "game", "name": "New"}) as download:
        result = spy.scrape_with_config(
            spy.ScrapeConfig(specific_app_ids=("10",), allow_to_overwrite_existing_app_details=True),
            client,
        )
    assert result.downloaded == 1
    download.assert_called_once_with("10")
    assert client.read_app_details(10)["name"] == "New"


def test_scrape_logs_definitively_faulty_app(client):
    error = InvalidAppDetailsError("10", "not accepted")
    with mock.patch.object(client, "load_app_details", side_effect=error):
        result = spy.scrape_with_config(spy.ScrapeConfig(specific_app_ids=("10",)), client)
    assert result.faulty == 1
    assert result.failed == 0
    assert result.ok
    assert (client.data_dir / "faulty_appIDs.txt").read_text() == "10\n"
    assert (client.data_dir / "successful_appIDs.txt").read_text() == ""


def test_scrape_transient_failure_is_not_marked_seen(client):
    with mock.patch.object(client, "load_app_details", side_effect=SteamAPIError("down", 503)):
        result = spy.scrape_with_config(spy.ScrapeConfig(specific_app_ids=("10",)), client)
    assert result.failed == 1
    assert result.failed_app_ids == ["10"]
    assert not result.ok
    assert (client.data_dir / "successful_appIDs.txt").read_text() == ""
    assert (client.data_dir / "faulty_appIDs.txt").read_text() == ""


def test_scrape_probable_game_filter(client):
    client.load_catalog = mock.Mock(return_value={key: {"name": key} for key in ("10", "11", "20")})
    with mock.patch.object(client, "load_app_details", return_value={"type": "game"}) as load:
        result = spy.scrape_with_config(spy.ScrapeConfig(focus_on_probable_games=True), client)
    assert result.selected == 2
    assert [call.args[0] for call in load.call_args_list] == ["10", "20"]


def test_scrape_can_retry_faulty_ids(client):
    write_log(client.data_dir / "successful_appIDs.txt", [10])
    write_log(client.data_dir / "faulty_appIDs.txt", [20])
    client.load_catalog = mock.Mock(return_value={key: {"name": key} for key in ("10", "20")})
    with mock.patch.object(client, "load_app_details", return_value={"type": "game"}):
        skipped = spy.scrape_with_config(spy.ScrapeConfig(), client)
        retried = spy.scrape_with_config(spy.ScrapeConfig(try_again_faulty_app_ids=True), client)
    assert skipped.selected == 0
    assert retried.selected == 1
    assert retried.succeeded == 1


def test_scrape_catalog_failure_propagates(client):
    client.load_catalog = mock.Mock(side_effect=SteamAPIError("down", 503))
    with pytest.raises(SteamAPIError):
        spy.scrape_with_config(spy.ScrapeConfig(), client)


def test_legacy_scrape_wrapper_builds_config():
    with mock.patch.object(spy, "scrape_with_config") as scrape:
        spy.scrape_steam_data(limit=2, specific_app_ids=[10, "20"])
    config = scrape.call_args.args[0]
    assert config.limit == 2
    assert config.specific_app_ids == (10, "20")


@pytest.mark.parametrize("args", [["--limit", "-1"], ["--app-id", "invalid"], ["--max-attempts", "0"]])
def test_cli_rejects_invalid_arguments(args):
    with pytest.raises(SystemExit) as error:
        spy.main(args)
    assert error.value.code == 2


def test_cli_returns_result_status(tmp_path):
    client = mock.Mock(spec=SteamClient)
    with (
        mock.patch.object(spy, "SteamClient", return_value=client),
        mock.patch.object(
            spy,
            "scrape_with_config",
            return_value=spy.ScrapeResult(selected=1, succeeded=1, downloaded=1),
        ),
    ):
        assert spy.main(["--data-dir", str(tmp_path)]) == 0
    with (
        mock.patch.object(spy, "SteamClient", return_value=client),
        mock.patch.object(
            spy,
            "scrape_with_config",
            return_value=spy.ScrapeResult(selected=1, failed=1, failed_app_ids=["10"]),
        ),
    ):
        assert spy.main(["--data-dir", str(tmp_path)]) == 1

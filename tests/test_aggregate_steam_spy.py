from __future__ import annotations

from unittest import mock

import pytest

import aggregate_steam_spy as aggregate


def test_parse_game_details_normalizes_ids(game_details_factory):
    record, categories, genres = aggregate.parse_game_details("10", game_details_factory())
    assert record["name"] == "Game 10"
    assert record["categories"] == [30, 1]
    assert record["genres"] == [1]
    assert categories == {30: "Steam Workshop", 1: "Multi-player"}
    assert genres == {1: "Action"}
    assert record["release_date"] == {"date": "Jan 2, 2020", "is_released": True}


def test_parse_game_details_normalizes_numeric_strings(game_details_factory):
    details = game_details_factory()
    details["required_age"] = "16"
    details["recommendations"] = {"total": "100"}
    record, _, _ = aggregate.parse_game_details("10", details)
    assert record["required_age"] == 16
    assert record["recommendations"] == 100


def test_parse_game_details_ignores_non_games(game_details_factory):
    details = game_details_factory()
    details["type"] = "dlc"
    assert aggregate.parse_game_details("10", details) is None


def test_parse_game_details_rejects_missing_required_fields(game_details_factory):
    details = game_details_factory()
    del details["publishers"]
    with pytest.raises(ValueError, match="publishers"):
        aggregate.parse_game_details("10", details)


def test_parse_game_details_defaults_optional_fields(game_details_factory):
    details = game_details_factory()
    for key in (
        "developers",
        "price_overview",
        "metacritic",
        "categories",
        "genres",
        "recommendations",
        "achievements",
        "dlc",
        "drm_notice",
        "demos",
        "controller_support",
        "ext_user_account_notice",
    ):
        details.pop(key, None)
    record, categories, genres = aggregate.parse_game_details("10", details)
    assert record["developers"] is None
    assert record["price_overview"] is None
    assert record["metacritic"] is None
    assert record["categories"] == []
    assert record["genres"] == []
    assert record["recommendations"] == 0
    assert record["achievements"] == 0
    assert record["dlc"] == 0
    assert record["drm_notice"] is None
    assert not record["demos"]
    assert categories == {}
    assert genres == {}


def test_parse_game_details_rejects_invalid_tag_ids(game_details_factory):
    details = game_details_factory()
    details["genres"] = [{"id": "invalid", "description": "Action"}]
    with pytest.raises(ValueError, match="genres.id"):
        aggregate.parse_game_details("10", details)


def test_aggregate_reports_bad_records_and_continues(client, game_details_factory):
    for app_id in (10, 20, 30):
        client.append_app_id(client.data_dir / "successful_appIDs.txt", app_id)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    client.save_json(client.app_details_path(20), {"type": "dlc", "name": "Expansion"})
    client.save_json(client.app_details_path(30), {"type": "game", "name": "Incomplete"})
    database, categories, genres, report = aggregate.aggregate_steam_data_with_report(client)
    assert list(database) == ["10"]
    assert report.processed == 3
    assert report.games == 1
    assert report.non_games == 1
    assert set(report.errors) == {"30"}
    assert not report.ok
    assert categories[30] == "Steam Workshop"
    assert genres[1] == "Action"


def test_main_writes_outputs_and_returns_false_with_errors(client, game_details_factory):
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 10)
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 30)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    client.save_json(client.app_details_path(30), {"type": "game"})
    assert not aggregate.main(client=client, verbose=False)
    database = client.load_json(client.data_dir / "steamspy.json")
    categories = client.load_json(client.data_dir / "categories.json")
    assert list(database) == ["10"]
    assert categories["30"] == "Steam Workshop"


def test_main_returns_true_for_valid_records(client, game_details_factory):
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 10)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    assert aggregate.main(client=client, verbose=False)


def test_legacy_aggregate_wrapper_returns_three_values(client, game_details_factory, capsys):
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 10)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    database, categories, genres = aggregate.aggregate_steam_data(client=client)
    assert list(database) == ["10"]
    assert categories[1] == "Multi-player"
    assert genres[1] == "Action"
    assert "Processed 1 appIDs" in capsys.readouterr().out


def test_filename_helpers_use_explicit_directory(tmp_path):
    assert aggregate.get_steam_database_filename(tmp_path) == str(tmp_path / "steamspy.json")
    assert aggregate.get_steam_categories_filename(tmp_path) == str(tmp_path / "categories.json")
    assert aggregate.get_steam_genres_filename(tmp_path) == str(tmp_path / "genres.json")


def test_cli_maps_main_result_to_exit_code():
    with mock.patch.object(aggregate, "main", return_value=True) as main:
        assert aggregate.cli(["--quiet"]) == 0
    assert main.call_args.kwargs["verbose"] is False
    with mock.patch.object(aggregate, "main", return_value=False):
        assert aggregate.cli([]) == 1

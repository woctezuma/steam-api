from __future__ import annotations

from unittest import mock

import pytest

import aggregate_game_text_descriptions as descriptions


def test_parse_description_details(game_details_factory):
    record = descriptions.parse_description_details(game_details_factory())
    assert record["text"] == "Short description Long description"
    assert record["genres"] == ["Action"]
    assert record["categories"] == ["Steam Workshop", "Multi-player"]


def test_parse_description_details_skips_non_games(game_details_factory):
    details = game_details_factory()
    details["type"] = "dlc"
    assert descriptions.parse_description_details(details) is None


def test_parse_description_details_skips_non_english_games(game_details_factory):
    details = game_details_factory()
    details["supported_languages"] = "French"
    assert descriptions.parse_description_details(details) is None


def test_parse_description_details_requires_text_fields(game_details_factory):
    details = game_details_factory()
    del details["short_description"]
    with pytest.raises(ValueError, match="short_description"):
        descriptions.parse_description_details(details)


def test_parse_description_details_rejects_empty_text(game_details_factory):
    details = game_details_factory()
    details["short_description"] = " "
    details["about_the_game"] = ""
    with pytest.raises(ValueError, match="empty"):
        descriptions.parse_description_details(details)


def test_aggregate_is_incremental(client, game_details_factory, tmp_path):
    output = tmp_path / "aggregate.json"
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 10)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    first = descriptions.aggregate_game_descriptions_from_steam_data(output, client=client)
    assert first.processed == 1
    assert first.aggregated == 1
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 20)
    client.save_json(client.app_details_path(20), game_details_factory(20))
    second = descriptions.aggregate_game_descriptions_from_steam_data(output, client=client)
    assert second.processed == 1
    assert second.aggregated == 1
    saved = client.load_json(output)
    assert set(saved) == {"10", "20"}


def test_aggregate_reports_errors_and_skips(client, game_details_factory, tmp_path):
    output = tmp_path / "aggregate.json"
    for app_id in (10, 20, 30):
        client.append_app_id(client.data_dir / "successful_appIDs.txt", app_id)
    invalid = game_details_factory(10)
    del invalid["about_the_game"]
    client.save_json(client.app_details_path(10), invalid)
    non_english = game_details_factory(20)
    non_english["supported_languages"] = "French"
    client.save_json(client.app_details_path(20), non_english)
    client.save_json(client.app_details_path(30), game_details_factory(30))
    report = descriptions.aggregate_game_descriptions_from_steam_data(output, client=client)
    assert report.aggregated == 1
    assert report.skipped == 1
    assert set(report.errors) == {"10"}
    assert not report.ok
    assert set(client.load_json(output)) == {"30"}


def test_existing_aggregate_must_be_an_object(client, tmp_path):
    output = tmp_path / "aggregate.json"
    client.save_json(output, [])
    with pytest.raises(ValueError, match="JSON object"):
        descriptions.load_existing_aggregate(client, output)


def test_main_returns_report_status(client, game_details_factory, tmp_path):
    output = tmp_path / "aggregate.json"
    client.append_app_id(client.data_dir / "successful_appIDs.txt", 10)
    client.save_json(client.app_details_path(10), game_details_factory(10))
    assert descriptions.main(output, client=client, verbose=False)


def test_cli_maps_main_result_to_exit_code(tmp_path):
    with mock.patch.object(descriptions, "main", return_value=True) as main:
        assert descriptions.cli(["--output", str(tmp_path / "out.json"), "--quiet"]) == 0
    assert main.call_args.kwargs["verbose"] is False
    with mock.patch.object(descriptions, "main", return_value=False):
        assert descriptions.cli([]) == 1

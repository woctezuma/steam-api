from __future__ import annotations

from datetime import date, datetime, timezone
from unittest import mock

import numpy as np
import pytest

import analyze_steam_database as analysis


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Jan 2, 2020", datetime(2020, 1, 2)),
        ("2 Jan 2020", datetime(2020, 1, 2)),
        ("February 2020", datetime(2020, 2, 1)),
        ("3 фев. 2017", datetime(2017, 2, 3)),
    ],
)
def test_parse_release_date(value, expected):
    assert analysis.parse_release_date(value) == expected


@pytest.mark.parametrize("value", [None, "", "not a date", 20])
def test_parse_release_date_rejects_invalid_values(value):
    assert analysis.parse_release_date(value) is None


def test_calendar_report_distinguishes_date_quality_issues():
    database = {
        "10": {"release_date": {"date": "Jan 1, 2020", "is_released": True}},
        "20": {"release_date": {"date": "", "is_released": True}},
        "30": {"release_date": {"date": "unknown", "is_released": True}},
        "40": {"release_date": {"date": "", "is_released": False}},
        "50": {"release_date": None},
    }
    calendar, weird, report = analysis.build_steam_calendar_with_report(database)
    assert list(calendar) == [datetime(2020, 1, 1)]
    assert report.released == 3
    assert report.parsed == 1
    assert report.blank == 1
    assert report.unparsed == 1
    assert set(report.errors) == {"50"}
    assert set(weird) == {"", "unknown"}
    assert report.warning_count == 2
    assert not report.ok


def test_calendar_wrapper_and_verbose_report(capsys):
    database = {"10": {"release_date": {"date": "Jan 1, 2020", "is_released": True}}}
    calendar, weird = analysis.build_steam_calendar(database, verbose=True)
    assert len(calendar) == 1
    assert weird == []
    assert "1 parsed" in capsys.readouterr().out


def test_simplify_calendar_does_not_mutate_input():
    first = datetime(2020, 1, 1)
    second = datetime(2020, 1, 2)
    calendar = {first: ["10"], second: ["20"]}
    merged = analysis.simplify_calendar(calendar)
    assert merged == {date(2020, 1, 1): ["10", "20"]}
    assert calendar == {first: ["10"], second: ["20"]}
    merged[date(2020, 1, 1)].append("30")
    assert calendar[first] == ["10"]


def test_remove_current_date_uses_injected_clock():
    calendar = {date(2024, 1, 1): ["10"], date(2023, 12, 1): ["20"]}
    filtered = analysis.remove_current_date(calendar, datetime(2024, 1, 15, tzinfo=timezone.utc))
    assert filtered == {date(2023, 12, 1): ["20"]}
    assert len(calendar) == 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [(True, 1), (False, 0), ("true", 1), ("False", 0), ("16", 1), ("0", 0), ("no", 0), (3, 1)],
)
def test_generic_converter(value, expected):
    assert analysis.generic_converter(value) == expected


def test_generic_converter_rejects_unknown_strings():
    with pytest.raises(ValueError):
        analysis.generic_converter("unknown")


def test_numeric_confidence_interval_handles_small_samples():
    mean, lb, ub = analysis.get_mean_and_confidence_interval([[1, 2, 3], [4]])
    assert mean.tolist() == [2, 4]
    assert np.isfinite(lb[0]) and np.isfinite(ub[0])
    assert np.isnan(lb[1]) and np.isnan(ub[1])


def test_wilson_confidence_interval_is_bounded():
    mean, lb, ub = analysis.get_mean_and_confidence_interval([[0, 1], [1, 1]], False)
    assert np.all((mean >= 0) & (mean <= 1))
    assert np.all(lb >= 0)
    assert np.all(ub <= 1)


def test_confidence_interval_rejects_empty_or_non_binary_samples():
    with pytest.raises(ValueError):
        analysis.get_mean_and_confidence_interval([])
    with pytest.raises(ValueError):
        analysis.get_mean_and_confidence_interval([[]])
    with pytest.raises(ValueError):
        analysis.get_mean_and_confidence_interval([[0, 2]], False)


def test_get_x_y_time_series_filters_and_validates():
    calendar = {
        datetime(2020, 1, 1): ["10", "20"],
        datetime(2021, 1, 1): ["30"],
    }
    database = {
        "10": {"value": 1},
        "20": {"value": None},
        "30": {"value": 3},
    }
    x_values, y_values = analysis.get_x_y_time_series(calendar, database, "value", 2021)
    assert x_values == [datetime(2021, 1, 1)]
    assert y_values == [["30"]]
    with pytest.raises(ValueError, match="steam_database"):
        analysis.get_x_y_time_series(calendar, description_keyword="value")
    with pytest.raises(ValueError, match="Missing value"):
        analysis.get_x_y_time_series(calendar, {"10": {}}, "value")


def test_feature_plot_validates_statistic_combinations():
    calendar = {date(2020, 1, 1): ["10"]}
    database = {"10": {"achievements": 1}}
    with pytest.raises(ValueError, match="statistic_str is required"):
        analysis.plot_time_series_for_numeric_variable_of_interest(
            calendar,
            database,
            description_keyword="achievements",
        )
    with pytest.raises(ValueError, match="must be None"):
        analysis.plot_time_series_for_numeric_variable_of_interest(calendar, statistic_str="Average")
    with pytest.raises(ValueError, match="Unknown statistic"):
        analysis.statistic_function("Mode")


def test_plot_x_y_time_series_writes_to_explicit_directory(tmp_path):
    analysis.plot_x_y_time_series(
        [date(2020, 1, 1)],
        [0],
        base_plot_filename="zero",
        is_variable_of_interest_numeric=False,
        output_dir=tmp_path,
    )
    assert (tmp_path / "zero.png").exists()
    with pytest.raises(ValueError, match="non-empty"):
        analysis.plot_x_y_time_series([], [], output_dir=tmp_path)


def test_plot_filename_is_sanitized(tmp_path):
    filename = analysis.get_full_plot_filename("../bad name", tmp_path)
    assert filename == str(tmp_path / "bad_name.png")
    assert tmp_path.is_dir()


def test_proportion_upper_bound_handles_zero_and_empty():
    assert analysis.proportion_upper_bound([0]) == 1
    assert analysis.proportion_upper_bound([0.5]) == 0.55
    assert analysis.proportion_upper_bound([2]) == 1
    with pytest.raises(ValueError):
        analysis.proportion_upper_bound([])


def test_duplicate_category_descriptions_have_distinct_keywords():
    categories = {"30": "Steam Workshop", "51": "Steam Workshop"}
    first = analysis.get_tag_keyword("category", categories, 30)
    second = analysis.get_tag_keyword("category", categories, 51)
    assert first != second
    assert first.startswith("category_30_")
    assert second.startswith("category_51_")
    assert analysis.get_dict_value_as_keyword(categories, "30") == "Steam_Workshop"
    integer_categories = {30: "Steam Workshop", 51: "Steam Workshop"}
    assert analysis.get_tag_keyword("category", integer_categories, 30) == first
    assert analysis.get_tag_keyword("category", integer_categories, 51) == second
    with pytest.raises(ValueError, match="Unknown tag"):
        analysis.tag_description(categories, 99)


def test_fill_in_category_normalizes_ids():
    database = {"10": {"categories": ["30"]}, "20": {"categories": [51]}}
    analysis.fill_in_category(database, "selected", 30)
    assert database["10"]["selected"] is True
    assert database["20"]["selected"] is False
    analysis.fill_in_categorie(database, "legacy", "51")
    assert database["20"]["legacy"] is True


def test_category_plots_use_distinct_keywords():
    categories = {"30": "Steam Workshop", "51": "Steam Workshop"}
    database = {"10": {"categories": [30, 51]}}
    with mock.patch.object(analysis, "plot_time_series_for_boolean_variable_of_interest") as plot:
        analysis.plot_time_series_category({}, database, categories, 30, output_dir="one")
        analysis.plot_time_series_categorie({}, database, categories, 51, output_dir="two")
    first_keyword = plot.call_args_list[0].args[2]
    second_keyword = plot.call_args_list[1].args[2]
    assert first_keyword != second_keyword
    assert plot.call_args_list[0].kwargs["output_dir"] == "one"
    assert plot.call_args_list[1].kwargs["output_dir"] == "two"


def test_get_steam_database_uses_client_and_adds_features(client, aggregated_data):
    database, categories, genres = analysis.get_steam_database(False, client)
    assert len(database) == 4
    assert database["10"]["windows_support"] is True
    assert database["40"]["drm_support"] is True
    assert categories["30"] == categories["51"] == "Steam Workshop"
    assert genres["1"] == "Action"


def test_get_steam_calendar_wrapper(client, aggregated_data):
    database, _, _ = analysis.get_steam_database(False, client)
    calendar = analysis.get_steam_calendar(database, now=datetime(2022, 1, 1, tzinfo=timezone.utc))
    assert len(calendar) == 3


def test_main_with_small_fixture_writes_plots(client, aggregated_data, tmp_path):
    output = tmp_path / "plots"
    success = analysis.main(
        client=client,
        output_dir=output,
        now=datetime(2022, 1, 1, tzinfo=timezone.utc),
        verbosity=False,
    )
    assert success
    filenames = {path.name for path in output.glob("*.png")}
    assert len(filenames) >= 20
    assert any(name.startswith("proportion_category_30_") for name in filenames)
    assert any(name.startswith("proportion_category_51_") for name in filenames)


def test_main_rejects_structurally_invalid_calendar(client, aggregated_data, tmp_path):
    database = client.load_json(client.data_dir / "steamspy.json")
    database["10"]["release_date"] = None
    client.save_json(client.data_dir / "steamspy.json", database)
    assert not analysis.main(client=client, output_dir=tmp_path, verbosity=False)
    assert list(tmp_path.glob("*.png")) == []


def test_cli_maps_main_result_to_exit_code(tmp_path):
    with mock.patch.object(analysis, "main", return_value=True) as main:
        assert analysis.cli(["--output-dir", str(tmp_path), "--quiet"]) == 0
    assert main.call_args.kwargs["output_dir"] == tmp_path
    assert main.call_args.kwargs["verbosity"] is False
    with mock.patch.object(analysis, "main", return_value=False):
        assert analysis.cli([]) == 1

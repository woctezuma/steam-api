from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, cast

import matplotlib.dates as mdates
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg as FigureCanvas
from matplotlib.figure import Figure
from scipy.stats import t as student_t

from aggregate_steam_spy import (
    get_steam_categories_filename,
    get_steam_database_filename,
    get_steam_genres_filename,
)
from steam_client import SteamAPIError, SteamClient

RELEASE_DATE_FORMATS = (
    "%b %d %Y",
    "%d %b %Y",
    "%B %d %Y",
    "%d %B %Y",
    "%b %Y",
    "%B %Y",
)
RUSSIAN_MONTHS = {
    "янв.": "Jan",
    "фев.": "Feb",
    "мар.": "Mar",
    "апр.": "Apr",
    "мая": "May",
    "июн.": "Jun",
    "июл.": "Jul",
    "авг.": "Aug",
    "сен.": "Sep",
    "окт.": "Oct",
    "нояб.": "Nov",
    "дек.": "Dec",
    "января": "January",
    "февраля": "February",
    "марта": "March",
    "апреля": "April",
    "июня": "June",
    "июля": "July",
    "августа": "August",
    "сентября": "September",
    "октября": "October",
    "ноября": "November",
    "декабря": "December",
}


@dataclass
class CalendarReport:
    released: int = 0
    parsed: int = 0
    blank: int = 0
    unparsed: int = 0
    blank_app_ids: list[str] = field(default_factory=list)
    unparsed_app_ids: dict[str, str] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def warning_count(self) -> int:
        return self.blank + self.unparsed


def load_aggregated_database(
    client: SteamClient | None = None,
    data_dir: str | Path = Path("data"),
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    active_client = client or SteamClient(data_dir=Path(data_dir))
    database = active_client.load_json(get_steam_database_filename(active_client.data_dir))
    categories = active_client.load_json(get_steam_categories_filename(active_client.data_dir))
    genres = active_client.load_json(get_steam_genres_filename(active_client.data_dir))
    if not isinstance(database, Mapping) or not all(isinstance(record, Mapping) for record in database.values()):
        raise ValueError("Steam database must contain an object of app records")
    if not isinstance(categories, Mapping) or not all(isinstance(value, str) for value in categories.values()):
        raise ValueError("Categories must be an object of ID-to-description strings")
    if not isinstance(genres, Mapping) or not all(isinstance(value, str) for value in genres.values()):
        raise ValueError("Genres must be an object of ID-to-description strings")
    return (
        {str(app_id): dict(record) for app_id, record in database.items()},
        {str(key): value for key, value in categories.items()},
        {str(key): value for key, value in genres.items()},
    )


def get_description_keywords(steam_database: Mapping[str, Any], verbose: bool = False) -> list[str]:
    keywords = sorted({key for record in steam_database.values() for key in record})
    if verbose:
        print("\nDescription keywords:")
        print("\n".join(keywords))
    return keywords


def normalize_release_date(value: str) -> str:
    normalized = " ".join(value.replace(",", "").split())
    for russian, english in RUSSIAN_MONTHS.items():
        normalized = re.sub(re.escape(russian), english, normalized, flags=re.IGNORECASE)
    return normalized


def parse_release_date(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    normalized = normalize_release_date(value)
    for date_format in RELEASE_DATE_FORMATS:
        try:
            return datetime.strptime(normalized, date_format)
        except ValueError:
            continue
    return None


def build_steam_calendar_with_report(
    steam_database: Mapping[str, Any],
) -> tuple[dict[datetime, list[str]], list[str], CalendarReport]:
    release_calendar: dict[datetime, list[str]] = {}
    weird_release_dates: set[str] = set()
    report = CalendarReport()
    for app_id, record in steam_database.items():
        release_info = record.get("release_date")
        if not isinstance(release_info, Mapping):
            report.errors[str(app_id)] = "release_date must be an object"
            continue
        is_released = release_info.get("is_released")
        release_date = release_info.get("date")
        if not isinstance(is_released, bool) or not isinstance(release_date, str):
            report.errors[str(app_id)] = "release_date requires boolean is_released and string date"
            continue
        if not is_released:
            continue
        report.released += 1
        if not release_date.strip():
            report.blank += 1
            report.blank_app_ids.append(str(app_id))
            weird_release_dates.add(release_date)
            continue
        parsed = parse_release_date(release_date)
        if parsed is None:
            report.unparsed += 1
            report.unparsed_app_ids[str(app_id)] = release_date
            weird_release_dates.add(normalize_release_date(release_date))
            continue
        release_calendar.setdefault(parsed, []).append(str(app_id))
        report.parsed += 1
    return release_calendar, sorted(weird_release_dates), report


def build_steam_calendar(
    steam_database: Mapping[str, Any],
    verbose: bool = False,
) -> tuple[dict[datetime, list[str]], list[str]]:
    calendar, weird_dates, report = build_steam_calendar_with_report(steam_database)
    if verbose:
        print(
            f"Release dates: {report.parsed} parsed, {report.blank} blank, "
            f"{report.unparsed} unparsed, {len(report.errors)} invalid."
        )
        print("\n".join(weird_dates))
    return calendar, weird_dates


def get_full_plot_filename(
    base_plot_filename: str,
    output_dir: str | Path = Path("plots"),
) -> str:
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", base_plot_filename).strip("._")
    if not safe_name:
        raise ValueError("Plot filename must contain letters or digits")
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    return str(output_path / f"{safe_name}.png")


def get_x_y_time_series(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: Mapping[str, Any] | None = None,
    description_keyword: str | None = None,
    starting_year: int | None = None,
) -> tuple[list[Any], list[list[str]]]:
    if description_keyword is not None and steam_database is None:
        raise ValueError("steam_database is required when description_keyword is set")
    x_list: list[Any] = []
    y_raw_list: list[list[str]] = []
    for release_date in sorted(release_calendar):
        if starting_year is not None and release_date.year < starting_year:
            continue
        app_ids = list(release_calendar[release_date])
        if description_keyword is None:
            selected_app_ids = app_ids
        else:
            assert steam_database is not None
            selected_app_ids = []
            for app_id in app_ids:
                try:
                    value = steam_database[app_id][description_keyword]
                except KeyError as exc:
                    raise ValueError(f"Missing {description_keyword} for appID {app_id}") from exc
                if value is not None:
                    selected_app_ids.append(app_id)
        if selected_app_ids:
            x_list.append(release_date)
            y_raw_list.append(selected_app_ids)
    return x_list, y_raw_list


def plot_mean_and_confidence_interval(
    ax: Any,
    mean: Any,
    lb: Any,
    ub: Any,
    x_tick_as_dates: Sequence[Any] | None = None,
    color_mean: Any = None,
    color_shading: Any = None,
) -> None:
    shading = color_shading or "b"
    mean_style = color_mean or f"{shading}--"
    x_ticks = x_tick_as_dates if x_tick_as_dates is not None else range(len(mean))
    ax.fill_between(x_ticks, ub, lb, color=shading, alpha=0.5)
    ax.plot(x_ticks, mean, mean_style)


def numeric_confidence_interval(values: np.ndarray) -> tuple[float, float, float]:
    mean = float(np.mean(values))
    if len(values) == 1:
        return mean, float("nan"), float("nan")
    critical = float(student_t.ppf(0.975, len(values) - 1))
    standard_error = float(np.std(values, ddof=1) / np.sqrt(len(values)))
    return mean, mean - critical * standard_error, mean + critical * standard_error


def wilson_confidence_interval(values: np.ndarray) -> tuple[float, float, float]:
    if not np.all((values == 0) | (values == 1)):
        raise ValueError("Proportion samples must contain only zeroes and ones")
    num_pos = float(np.sum(values))
    num_neg = float(len(values) - num_pos)
    z_quantile = 1.95996398454
    z_squared = z_quantile**2
    denominator = num_pos + num_neg + z_squared
    mean = (num_pos + z_squared / 2) / denominator
    inside_sqrt = num_pos * num_neg / (num_pos + num_neg) + z_squared / 4
    delta = z_quantile * float(np.sqrt(inside_sqrt)) / denominator
    return mean, mean - delta, mean + delta


def get_mean_and_confidence_interval(
    x_list: Sequence[Sequence[float]],
    is_variable_of_interest_numeric: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if not x_list:
        raise ValueError("At least one sample group is required")
    intervals: list[tuple[float, float, float]] = []
    for sample in x_list:
        values = np.asarray(sample, dtype=float)
        if values.ndim != 1 or not len(values):
            raise ValueError("Sample groups must be non-empty one-dimensional sequences")
        interval = numeric_confidence_interval if is_variable_of_interest_numeric else wilson_confidence_interval
        intervals.append(interval(values))
    mean, lb, ub = zip(*intervals)
    return np.asarray(mean), np.asarray(lb), np.asarray(ub)


def proportion_upper_bound(values: Any) -> float:
    if not len(values):
        raise ValueError("Cannot scale an empty plot")
    maximum = float(np.max(values))
    if not np.isfinite(maximum) or maximum <= 0:
        return 1.0
    return min(1.0, maximum * 1.1)


def plot_x_y_time_series(
    x_list: Sequence[Any],
    y_list: Sequence[float],
    chosen_title: str | None = None,
    chosen_ylabel: str | None = None,
    base_plot_filename: str | None = None,
    month_formatting: bool = False,
    is_variable_of_interest_numeric: bool = True,
    max_ordinate: float | None = None,
    confidence_interval_data: Mapping[str, Any] | None = None,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    if not x_list or len(x_list) != len(y_list):
        raise ValueError("Plot data must be non-empty and have matching lengths")
    fig = Figure(dpi=300)
    FigureCanvas(fig)
    try:
        ax = fig.add_subplot(111)
        if confidence_interval_data:
            plot_mean_and_confidence_interval(
                ax,
                confidence_interval_data["mean"],
                confidence_interval_data["lb"],
                confidence_interval_data["ub"],
                x_list,
            )
        else:
            ax.plot(x_list, y_list)
        if chosen_title is not None:
            ax.set_title(chosen_title)
        ax.set_xlabel("Date")
        if chosen_ylabel is not None:
            ax.set_ylabel(chosen_ylabel)
        if month_formatting:
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%b\n%Y"))
        ax.grid()
        if not is_variable_of_interest_numeric:
            if max_ordinate is None:
                reference = confidence_interval_data["ub"] if confidence_interval_data else y_list
                max_ordinate = proportion_upper_bound(reference)
            ax.set_ylim(0, max_ordinate)
        if base_plot_filename is not None:
            fig.savefig(get_full_plot_filename(base_plot_filename, output_dir), bbox_inches="tight")
    finally:
        fig.clear()


def simplify_calendar(
    release_calendar: Mapping[Any, Sequence[str]],
) -> dict[date, list[str]]:
    merged_calendar: dict[date, list[str]] = {}
    for release_date, app_ids in release_calendar.items():
        merged_date = date(release_date.year, release_date.month, 1)
        merged_calendar.setdefault(merged_date, []).extend(app_ids)
    return merged_calendar


def remove_current_date(
    release_calendar: Mapping[Any, Sequence[str]],
    now: datetime | None = None,
) -> dict[Any, Sequence[str]]:
    current_date = (now or datetime.now(timezone.utc)).date()
    filtered_calendar = dict(release_calendar)
    if current_date in filtered_calendar:
        del filtered_calendar[current_date]
    else:
        filtered_calendar.pop(current_date.replace(day=1), None)
    return filtered_calendar


def generic_converter(value: bool | str | int | float) -> int:
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes"}:
            return 1
        if normalized in {"false", "no", ""}:
            return 0
        try:
            return int(float(normalized) > 0)
        except ValueError as exc:
            raise ValueError(f"Cannot convert {value!r} to a boolean") from exc
    if isinstance(value, (bool, int, float)):
        return int(value > 0)
    raise ValueError(f"Cannot convert {value!r} to a boolean")


def build_feature_list(
    y_raw: Sequence[Sequence[str]],
    steam_database: Mapping[str, Any] | None,
    description_keyword: str | None,
    is_numeric: bool,
) -> list[Sequence[Any]]:
    if description_keyword is None:
        return [list(app_ids) for app_ids in y_raw]
    if steam_database is None:
        raise ValueError("steam_database is required for feature plots")
    converter = (lambda value: int(value)) if is_numeric else generic_converter
    return [[converter(steam_database[app_id][description_keyword]) for app_id in app_ids] for app_ids in y_raw]


def statistic_function(statistic: str | None) -> Any:
    functions = {"Median": np.median, "Average": np.mean, "Sum": np.sum}
    if statistic is None:
        return len
    try:
        return functions[statistic]
    except KeyError as exc:
        raise ValueError(f"Unknown statistic: {statistic}") from exc


def plot_metadata(
    statistic: str | None,
    description_keyword: str | None,
    legend_keyword: str | None,
    is_numeric: bool,
    starting_year: int | None,
) -> tuple[str, str, str]:
    if description_keyword is None:
        title = "Number of games released on Steam each month"
        ylabel = "Number of game releases"
        filename = "num_releases"
    elif description_keyword == "price_overview":
        assert statistic is not None
        title = f"{statistic} price of games released on Steam each month"
        ylabel = f"{statistic} price (in €)"
        filename = f"{statistic.lower()}_price"
    else:
        statistic_legend = f"{statistic} " if is_numeric and statistic in {"Median", "Average"} else ""
        if legend_keyword is None:
            prefix = "number of " if is_numeric else "Proportion of games with "
            legend_keyword = prefix + description_keyword
        title = f"{statistic_legend}{legend_keyword} among monthly Steam releases"
        ylabel = f"{statistic_legend}{legend_keyword}"
        if is_numeric:
            filename = f"num_{description_keyword}"
            if statistic:
                filename = f"{statistic.lower()}_{filename}"
        else:
            filename = f"proportion_{description_keyword}"
    if starting_year is not None:
        filename = f"{filename}_from_{starting_year}"
    return title, ylabel, filename


def plot_time_series_for_numeric_variable_of_interest(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: Mapping[str, Any] | None = None,
    statistic_str: str | None = None,
    description_keyword: str | None = None,
    legend_keyword: str | None = None,
    starting_year: int | None = None,
    is_variable_of_interest_numeric: bool = True,
    max_ordinate: float | None = None,
    plot_confidence_interval_if_possible: bool = True,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    if description_keyword is not None and statistic_str is None:
        raise ValueError("statistic_str is required when description_keyword is set")
    if description_keyword is None and statistic_str is not None:
        raise ValueError("statistic_str must be None when counting releases")
    x_values, y_raw = get_x_y_time_series(
        release_calendar,
        steam_database,
        description_keyword,
        starting_year,
    )
    feature_list = build_feature_list(
        y_raw,
        steam_database,
        description_keyword,
        is_variable_of_interest_numeric,
    )
    confidence_interval_data: dict[str, np.ndarray] = {}
    if plot_confidence_interval_if_possible and statistic_str == "Average":
        mean, lb, ub = get_mean_and_confidence_interval(
            feature_list,
            is_variable_of_interest_numeric,
        )
        confidence_interval_data = {"mean": mean, "lb": np.maximum(lb, 0), "ub": ub}
    function = statistic_function(statistic_str)
    y_values = [function(features) for features in feature_list]
    if description_keyword == "price_overview":
        y_values = [value / 100 for value in y_values]
        confidence_interval_data = {key: np.asarray(values) / 100 for key, values in confidence_interval_data.items()}
    title, ylabel, filename = plot_metadata(
        statistic_str,
        description_keyword,
        legend_keyword,
        is_variable_of_interest_numeric,
        starting_year,
    )
    plot_x_y_time_series(
        x_values,
        y_values,
        title,
        ylabel,
        filename,
        starting_year is not None,
        is_variable_of_interest_numeric,
        max_ordinate,
        confidence_interval_data,
        output_dir=output_dir,
    )


def plot_time_series_for_boolean_variable_of_interest(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: Mapping[str, Any],
    description_keyword: str = "controller_support",
    legend_keyword: str | None = None,
    starting_year: int | None = None,
    max_ordinate: float | None = 1.0,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    plot_time_series_for_numeric_variable_of_interest(
        release_calendar,
        steam_database,
        "Average",
        description_keyword,
        legend_keyword,
        starting_year,
        False,
        max_ordinate,
        output_dir=output_dir,
    )


def fill_in_platform_support(steam_database: dict[str, Any]) -> dict[str, Any]:
    for record in steam_database.values():
        platforms = record["platforms"]
        record["windows_support"] = platforms["windows"]
        record["mac_support"] = platforms["mac"]
        record["linux_support"] = platforms["linux"]
    return steam_database


def fill_in_drm_support(steam_database: dict[str, Any]) -> dict[str, Any]:
    for record in steam_database.values():
        notice = record.get("drm_notice")
        record["drm_support"] = bool(notice.strip()) if isinstance(notice, str) else notice is not None
    return steam_database


def plot_every_time_series_based_on_steam_calendar(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: Mapping[str, Any],
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    plot_time_series_for_numeric_variable_of_interest(release_calendar, output_dir=output_dir)
    numeric_plots = (
        ("Median", "price_overview", None),
        ("Average", "price_overview", None),
        ("Median", "achievements", None),
        ("Average", "achievements", None),
        ("Average", "dlc", None),
        ("Median", "metacritic", "Metacritic score"),
        ("Average", "metacritic", "Metacritic score"),
        ("Median", "recommendations", None),
        ("Average", "recommendations", None),
    )
    for statistic, keyword, legend in numeric_plots:
        plot_time_series_for_numeric_variable_of_interest(
            release_calendar,
            steam_database,
            statistic,
            keyword,
            legend,
            output_dir=output_dir,
        )
    boolean_plots = (
        ("controller_support", "controller support"),
        ("demos", "a demo"),
        ("ext_user_account_notice", "3rd-party account"),
        ("required_age", "age check"),
        ("windows_support", "Windows support"),
        ("mac_support", "Mac support"),
        ("linux_support", "Linux support"),
        ("drm_support", "3rd-party DRM"),
    )
    for keyword, legend in boolean_plots:
        plot_time_series_for_boolean_variable_of_interest(
            release_calendar,
            steam_database,
            keyword,
            f"Proportion of games with {legend}",
            output_dir=output_dir,
        )


def plot_durante_request(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: Mapping[str, Any],
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    plot_time_series_for_boolean_variable_of_interest(
        release_calendar,
        steam_database,
        "drm_support",
        "Proportion of games with 3rd-party DRM",
        2016,
        None,
        output_dir=output_dir,
    )
    plot_time_series_for_numeric_variable_of_interest(
        release_calendar,
        steam_database,
        "Sum",
        "drm_support",
        "Number of games with 3rd-party DRM",
        2016,
        output_dir=output_dir,
    )


def normalize_tag_id(value: str | int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Invalid tag ID: {value!r}")
    try:
        tag_id = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid tag ID: {value!r}") from exc
    if tag_id <= 0 or str(value).strip() != str(tag_id):
        raise ValueError(f"Invalid tag ID: {value!r}")
    return tag_id


def slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_")
    if not slug:
        raise ValueError("Tag description must contain letters or digits")
    return slug


def get_dict_value_as_keyword(dictionary: Mapping[Any, str], selected_key: str | int) -> str:
    return slugify(tag_description(dictionary, selected_key))


def tag_description(dictionary: Mapping[Any, str], selected_key: str | int) -> str:
    tag_id = normalize_tag_id(selected_key)
    for key in (str(selected_key), tag_id):
        if key in dictionary:
            return dictionary[key]
    raise ValueError(f"Unknown tag ID: {selected_key}")


def get_tag_keyword(
    kind: str,
    dictionary: Mapping[Any, str],
    selected_key: str | int,
) -> str:
    tag_id = normalize_tag_id(selected_key)
    return f"{kind}_{tag_id}_{slugify(tag_description(dictionary, tag_id))}"


def fill_in_tag(
    steam_database: dict[str, Any],
    keyword: str,
    tag_index: str | int,
    source_field: str,
) -> dict[str, Any]:
    selected_id = normalize_tag_id(tag_index)
    for record in steam_database.values():
        tag_ids = {normalize_tag_id(value) for value in record.get(source_field, [])}
        record[keyword] = selected_id in tag_ids
    return steam_database


def fill_in_category(
    steam_database: dict[str, Any],
    category_keyword: str,
    category_index: str | int,
) -> dict[str, Any]:
    return fill_in_tag(steam_database, category_keyword, category_index, "categories")


def fill_in_genre(
    steam_database: dict[str, Any],
    genre_keyword: str,
    genre_index: str | int,
) -> dict[str, Any]:
    return fill_in_tag(steam_database, genre_keyword, genre_index, "genres")


def fill_in_categorie(
    steam_database: dict[str, Any],
    categorie_keyword: str,
    categorie_index: str | int,
) -> dict[str, Any]:
    return fill_in_category(steam_database, categorie_keyword, categorie_index)


def plot_time_series_category(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: dict[str, Any],
    all_categories: Mapping[Any, str],
    selected_category_index: str | int,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    keyword = get_tag_keyword("category", all_categories, selected_category_index)
    fill_in_category(steam_database, keyword, selected_category_index)
    description = tag_description(all_categories, selected_category_index)
    plot_time_series_for_boolean_variable_of_interest(
        release_calendar,
        steam_database,
        keyword,
        f"Proportion of category {description}",
        2009,
        None,
        output_dir=output_dir,
    )


def plot_time_series_categorie(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: dict[str, Any],
    all_categories: Mapping[Any, str],
    selected_categorie_index: str | int,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    plot_time_series_category(
        release_calendar,
        steam_database,
        all_categories,
        selected_categorie_index,
        output_dir=output_dir,
    )


def plot_time_series_genre(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: dict[str, Any],
    all_genres: Mapping[Any, str],
    selected_genre_index: str | int,
    *,
    output_dir: str | Path = Path("plots"),
) -> None:
    keyword = get_tag_keyword("genre", all_genres, selected_genre_index)
    fill_in_genre(steam_database, keyword, selected_genre_index)
    description = tag_description(all_genres, selected_genre_index)
    plot_time_series_for_boolean_variable_of_interest(
        release_calendar,
        steam_database,
        keyword,
        f"Proportion of genre {description}",
        2009,
        None,
        output_dir=output_dir,
    )


def plot_every_time_series_based_on_categories_and_genres(
    release_calendar: Mapping[Any, Sequence[str]],
    steam_database: dict[str, Any],
    categories_dict: Mapping[Any, str],
    genres_dict: Mapping[Any, str],
    *,
    output_dir: str | Path = Path("plots"),
    verbose: bool = False,
) -> None:
    for category_key in sorted(categories_dict, key=int):
        if verbose:
            print(categories_dict[category_key])
        plot_time_series_category(
            release_calendar,
            steam_database,
            categories_dict,
            category_key,
            output_dir=output_dir,
        )
    for genre_key in sorted(genres_dict, key=int):
        if verbose:
            print(genres_dict[genre_key])
        plot_time_series_genre(
            release_calendar,
            steam_database,
            genres_dict,
            genre_key,
            output_dir=output_dir,
        )


def get_steam_database(
    verbosity: bool = True,
    client: SteamClient | None = None,
    data_dir: str | Path = Path("data"),
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    steam_database, categories, genres = load_aggregated_database(client, data_dir)
    fill_in_platform_support(steam_database)
    fill_in_drm_support(steam_database)
    get_description_keywords(steam_database, verbose=verbosity)
    return steam_database, categories, genres


def get_steam_calendar_with_report(
    steam_database: Mapping[str, Any],
    verbosity: bool = False,
    now: datetime | None = None,
) -> tuple[dict[date, list[str]], CalendarReport]:
    release_calendar, _, report = build_steam_calendar_with_report(steam_database)
    if verbosity:
        print(
            f"Release dates: {report.parsed} parsed, {report.blank} blank, "
            f"{report.unparsed} unparsed, {len(report.errors)} invalid."
        )
    simplified = simplify_calendar(release_calendar)
    filtered = cast(dict[date, list[str]], remove_current_date(simplified, now))
    return filtered, report


def get_steam_calendar(
    steam_database: Mapping[str, Any],
    verbosity: bool = False,
    now: datetime | None = None,
) -> dict[date, list[str]]:
    calendar, _ = get_steam_calendar_with_report(steam_database, verbosity, now)
    return calendar


def main(
    data_dir: str | Path = Path("data"),
    output_dir: str | Path = Path("plots"),
    client: SteamClient | None = None,
    now: datetime | None = None,
    verbosity: bool = True,
) -> bool:
    active_client = client or SteamClient(data_dir=Path(data_dir))
    steam_database, categories, genres = get_steam_database(verbosity, active_client)
    steam_calendar, report = get_steam_calendar_with_report(steam_database, verbosity, now)
    if not report.ok:
        for app_id, error in report.errors.items():
            print(f"Invalid release date for appID {app_id}: {error}", file=sys.stderr)
        return False
    if report.warning_count:
        print(
            f"Warning: skipped {report.blank} blank and {report.unparsed} unparsed release dates.",
            file=sys.stderr,
        )
    plot_every_time_series_based_on_steam_calendar(
        steam_calendar,
        steam_database,
        output_dir=output_dir,
    )
    plot_durante_request(steam_calendar, steam_database, output_dir=output_dir)
    plot_every_time_series_based_on_categories_and_genres(
        steam_calendar,
        steam_database,
        categories,
        genres,
        output_dir=output_dir,
        verbose=verbosity,
    )
    return True


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plot analyses of the aggregated Steam database")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--output-dir", type=Path, default=Path("plots"))
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        success = main(
            data_dir=args.data_dir,
            output_dir=args.output_dir,
            verbosity=not args.quiet,
        )
    except (SteamAPIError, OSError, ValueError) as exc:
        print(f"Analysis failed: {exc}", file=sys.stderr)
        return 1
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(cli())

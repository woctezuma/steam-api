from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from steam_client import SteamAPIError, SteamClient, normalize_app_id
from steam_spy import get_previously_seen_app_ids_of_games, load_text_file


@dataclass
class AggregationReport:
    processed: int = 0
    games: int = 0
    non_games: int = 0
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def get_steam_database_filename(data_dir: str | Path = Path("data")) -> str:
    return str(Path(data_dir) / "steamspy.json")


def get_steam_categories_filename(data_dir: str | Path = Path("data")) -> str:
    return str(Path(data_dir) / "categories.json")


def get_steam_genres_filename(data_dir: str | Path = Path("data")) -> str:
    return str(Path(data_dir) / "genres.json")


def require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be an object")
    return value


def require_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be a boolean")
    return value


def require_int(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label} must be an integer")
    text = str(value).strip()
    if not text.isdigit():
        raise ValueError(f"{label} must be a non-negative integer")
    return int(text)


def optional_string_list(value: Any, label: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be a list of strings or null")
    return list(value)


def optional_number(value: Any, label: str) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be numeric or null")
    return value


def optional_total(details: Mapping[str, Any], key: str) -> int:
    value = details.get(key)
    if value is None:
        return 0
    mapping = require_mapping(value, key)
    return require_int(mapping.get("total", 0), f"{key}.total")


def require_tag_id(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{label} must be an integer")
    text = str(value).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError(f"{label} must be a positive integer")
    return int(text)


def parse_tags(details: Mapping[str, Any], key: str) -> tuple[list[int], dict[int, str]]:
    raw_tags = details.get(key, [])
    if raw_tags is None:
        return [], {}
    if not isinstance(raw_tags, list):
        raise ValueError(f"{key} must be a list or null")
    tag_ids: list[int] = []
    tags: dict[int, str] = {}
    for raw_tag in raw_tags:
        tag = require_mapping(raw_tag, f"{key} entry")
        tag_id = require_tag_id(tag.get("id"), f"{key}.id")
        description = tag.get("description")
        if not isinstance(description, str) or not description:
            raise ValueError(f"{key}.description must be a non-empty string")
        tag_ids.append(tag_id)
        tags[tag_id] = description
    return tag_ids, tags


def parse_price(details: Mapping[str, Any]) -> int | float | None:
    price = details.get("price_overview")
    if price is None:
        return None
    mapping = require_mapping(price, "price_overview")
    return optional_number(mapping.get("initial"), "price_overview.initial")


def parse_metacritic(details: Mapping[str, Any]) -> int | float | None:
    metacritic = details.get("metacritic")
    if metacritic is None:
        return None
    mapping = require_mapping(metacritic, "metacritic")
    return optional_number(mapping.get("score"), "metacritic.score")


def parse_release_date(details: Mapping[str, Any]) -> dict[str, Any]:
    release = require_mapping(details.get("release_date"), "release_date")
    date = release.get("date")
    if not isinstance(date, str):
        raise ValueError("release_date.date must be a string")
    coming_soon = require_bool(release.get("coming_soon"), "release_date.coming_soon")
    return {"date": date, "is_released": not coming_soon}


def parse_platforms(details: Mapping[str, Any]) -> dict[str, Any]:
    platforms = require_mapping(details.get("platforms"), "platforms")
    for key in ("windows", "mac", "linux"):
        require_bool(platforms.get(key), f"platforms.{key}")
    return dict(platforms)


def validate_game_fields(details: Mapping[str, Any]) -> None:
    required = (
        "name",
        "steam_appid",
        "required_age",
        "is_free",
        "publishers",
        "platforms",
        "release_date",
    )
    missing = [key for key in required if key not in details]
    if missing:
        raise ValueError(f"missing required game fields: {', '.join(missing)}")
    if not isinstance(details["name"], str) or not details["name"]:
        raise ValueError("name must be a non-empty string")
    normalize_app_id(details["steam_appid"])
    require_int(details["required_age"], "required_age")
    require_bool(details["is_free"], "is_free")
    publishers = optional_string_list(details["publishers"], "publishers")
    if publishers is None:
        raise ValueError("publishers must be a list of strings")


def parse_game_details(
    app_id: str,
    details: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[int, str], dict[int, str]] | None:
    if details.get("type") != "game":
        return None
    validate_game_fields(details)
    categories, category_map = parse_tags(details, "categories")
    genres, genre_map = parse_tags(details, "genres")
    dlc = details.get("dlc", [])
    if dlc is None:
        dlc = []
    if not isinstance(dlc, list):
        raise ValueError("dlc must be a list or null")
    drm_notice = details.get("drm_notice")
    if drm_notice is not None and not isinstance(drm_notice, str):
        raise ValueError("drm_notice must be a string or null")
    record = {
        "name": details["name"],
        "steam_appid": int(normalize_app_id(details["steam_appid"])),
        "required_age": require_int(details["required_age"], "required_age"),
        "is_free": details["is_free"],
        "developers": optional_string_list(details.get("developers"), "developers"),
        "publishers": list(details["publishers"]),
        "price_overview": parse_price(details),
        "platforms": parse_platforms(details),
        "metacritic": parse_metacritic(details),
        "categories": categories,
        "genres": genres,
        "recommendations": optional_total(details, "recommendations"),
        "achievements": optional_total(details, "achievements"),
        "release_date": parse_release_date(details),
        "dlc": len(dlc),
        "demos": "demos" in details,
        "controller_support": "controller_support" in details,
        "drm_notice": drm_notice,
        "ext_user_account_notice": "ext_user_account_notice" in details,
    }
    return record, category_map, genre_map


def aggregate_steam_data_with_report(
    client: SteamClient | None = None,
    verbose: bool = False,
) -> tuple[dict[str, Any], dict[int, str], dict[int, str], AggregationReport]:
    active_client = client or SteamClient()
    app_ids = sorted(
        load_text_file(get_previously_seen_app_ids_of_games(active_client.data_dir)),
        key=int,
    )
    steam_database: dict[str, Any] = {}
    all_categories: dict[int, str] = {}
    all_genres: dict[int, str] = {}
    report = AggregationReport()
    for app_id in app_ids:
        report.processed += 1
        try:
            details = active_client.read_app_details(app_id)
            parsed = parse_game_details(app_id, details)
        except (SteamAPIError, OSError, ValueError) as exc:
            report.errors[app_id] = str(exc)
            if verbose:
                print(f"Skipping appID {app_id}: {exc}", file=sys.stderr)
            continue
        if parsed is None:
            report.non_games += 1
            continue
        record, categories, genres = parsed
        steam_database[app_id] = record
        all_categories.update(categories)
        all_genres.update(genres)
    report.games = len(steam_database)
    return steam_database, all_categories, all_genres, report


def aggregate_steam_data(
    verbose: bool = True,
    client: SteamClient | None = None,
) -> tuple[dict[str, Any], dict[int, str], dict[int, str]]:
    database, categories, genres, report = aggregate_steam_data_with_report(client, verbose)
    if verbose:
        keywords = sorted({key for record in database.values() for key in record})
        print("All possible pieces of information which can be fetched via Steam API:")
        print("\n".join(keywords))
        print(f"Processed {report.processed} appIDs; aggregated {report.games} games.")
    return database, categories, genres


def save_aggregated_database(
    client: SteamClient,
    steam_database: dict[str, Any],
    categories: dict[int, str],
    genres: dict[int, str],
) -> None:
    client.save_json(get_steam_database_filename(client.data_dir), steam_database)
    client.save_json(get_steam_categories_filename(client.data_dir), categories)
    client.save_json(get_steam_genres_filename(client.data_dir), genres)


def main(
    data_dir: str | Path = Path("data"),
    verbose: bool = True,
    client: SteamClient | None = None,
) -> bool:
    active_client = client or SteamClient(data_dir=Path(data_dir))
    database, categories, genres, report = aggregate_steam_data_with_report(active_client, verbose)
    save_aggregated_database(active_client, database, categories, genres)
    print(
        f"Processed {report.processed} appIDs: {report.games} games, "
        f"{report.non_games} non-games, {len(report.errors)} errors."
    )
    return report.ok


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate cached Steam app details")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        success = main(data_dir=args.data_dir, verbose=not args.quiet)
    except (SteamAPIError, OSError, ValueError) as exc:
        print(f"Aggregation failed: {exc}", file=sys.stderr)
        return 1
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(cli())

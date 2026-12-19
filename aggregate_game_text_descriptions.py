from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aggregate_steam_spy import require_mapping
from steam_client import SteamAPIError, SteamClient, normalize_app_id
from steam_spy import get_previously_seen_app_ids_of_games, load_text_file


@dataclass
class DescriptionReport:
    processed: int = 0
    aggregated: int = 0
    skipped: int = 0
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def description_list(details: Mapping[str, Any], key: str) -> list[str]:
    raw_items = details.get(key, [])
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise ValueError(f"{key} must be a list or null")
    descriptions: list[str] = []
    for raw_item in raw_items:
        item = require_mapping(raw_item, f"{key} entry")
        description = item.get("description")
        if not isinstance(description, str):
            raise ValueError(f"{key}.description must be a string")
        descriptions.append(description)
    return descriptions


def parse_description_details(details: Mapping[str, Any]) -> dict[str, Any] | None:
    name = details.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    app_type = details.get("type")
    if not isinstance(app_type, str):
        raise ValueError("type must be a string")
    if app_type != "game":
        return None
    supported_languages = details.get("supported_languages")
    if not isinstance(supported_languages, str):
        raise ValueError("supported_languages must be a string")
    languages = re.split(r"\W+", supported_languages, flags=re.UNICODE)
    if "English" not in languages:
        return None
    text_parts: list[str] = []
    for key in ("short_description", "about_the_game"):
        value = details.get(key)
        if not isinstance(value, str):
            raise ValueError(f"{key} must be a string")
        if value.strip():
            text_parts.append(value.strip())
    if not text_parts:
        raise ValueError("English description text is empty")
    return {
        "name": name,
        "text": " ".join(text_parts),
        "genres": description_list(details, "genres"),
        "categories": description_list(details, "categories"),
    }


def load_existing_aggregate(client: SteamClient, output_filename: str | Path) -> dict[str, Any]:
    path = Path(output_filename)
    if not path.exists():
        return {}
    data = client.load_json(path)
    if not isinstance(data, Mapping):
        raise ValueError(f"Existing aggregate {path} must contain a JSON object")
    aggregate: dict[str, Any] = {}
    for raw_app_id, record in data.items():
        app_id = normalize_app_id(raw_app_id)
        if not isinstance(record, Mapping):
            raise ValueError(f"Existing aggregate record for appID {app_id} must be an object")
        aggregate[app_id] = dict(record)
    return aggregate


def aggregate_game_descriptions_from_steam_data(
    output_filename: str | Path = "aggregate.json",
    verbose: bool = True,
    client: SteamClient | None = None,
) -> DescriptionReport:
    active_client = client or SteamClient()
    aggregate = load_existing_aggregate(active_client, output_filename)
    successful_ids = load_text_file(get_previously_seen_app_ids_of_games(active_client.data_dir))
    pending_ids = sorted(set(successful_ids).difference(aggregate), key=int)
    report = DescriptionReport()
    for app_id in pending_ids:
        report.processed += 1
        try:
            details = active_client.read_app_details(app_id)
            record = parse_description_details(details)
        except (SteamAPIError, OSError, ValueError) as exc:
            report.errors[app_id] = str(exc)
            if verbose:
                print(f"Skipping appID {app_id}: {exc}", file=sys.stderr)
            continue
        if record is None:
            report.skipped += 1
            continue
        aggregate[app_id] = record
        report.aggregated += 1
    active_client.save_json(output_filename, aggregate)
    return report


def main(
    output_filename: str | Path = "aggregate.json",
    data_dir: str | Path = Path("data"),
    verbose: bool = True,
    client: SteamClient | None = None,
) -> bool:
    active_client = client or SteamClient(data_dir=Path(data_dir))
    report = aggregate_game_descriptions_from_steam_data(
        output_filename=output_filename,
        verbose=verbose,
        client=active_client,
    )
    print(
        f"Processed {report.processed} appIDs: {report.aggregated} aggregated, "
        f"{report.skipped} skipped, {len(report.errors)} errors."
    )
    return report.ok


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate cached Steam game descriptions")
    parser.add_argument("--output", type=Path, default=Path("aggregate.json"))
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        success = main(
            output_filename=args.output,
            data_dir=args.data_dir,
            verbose=not args.quiet,
        )
    except (SteamAPIError, OSError, ValueError) as exc:
        print(f"Description aggregation failed: {exc}", file=sys.stderr)
        return 1
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(cli())

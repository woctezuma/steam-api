from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from steam_client import (
    InvalidAppDetailsError,
    SteamAPIError,
    SteamClient,
    normalize_app_id,
)

logger = logging.getLogger(__name__)


def get_previously_seen_app_ids_of_games(data_dir: str | Path = Path("data")) -> str:
    return str(Path(data_dir) / "successful_appIDs.txt")


def get_previously_seen_app_ids_of_non_games(data_dir: str | Path = Path("data")) -> str:
    return str(Path(data_dir) / "faulty_appIDs.txt")


def load_text_file(file_name: str | Path) -> set[str]:
    path = Path(file_name)
    try:
        with path.open(encoding="utf-8") as handle:
            lines = list(handle)
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return set()
    app_ids: set[str] = set()
    for line_number, line in enumerate(lines, start=1):
        value = line.strip()
        if not value:
            continue
        try:
            app_ids.add(normalize_app_id(value))
        except ValueError as exc:
            raise ValueError(f"Invalid appID in {path} on line {line_number}: {value!r}") from exc
    return app_ids


def load_previously_seen_app_ids(
    include_faulty_app_ids: bool = True,
    data_dir: str | Path = Path("data"),
) -> set[str]:
    filenames = [get_previously_seen_app_ids_of_games(data_dir)]
    if include_faulty_app_ids:
        filenames.append(get_previously_seen_app_ids_of_non_games(data_dir))
    previously_seen: set[str] = set()
    for filename in filenames:
        previously_seen.update(load_text_file(filename))
    return previously_seen


def select_app_ids(
    all_app_ids: Iterable[str | int],
    previously_seen_app_ids: Iterable[str | int],
    limit: int | None = None,
    specific_app_ids: Iterable[str | int] | None = None,
) -> list[str]:
    if isinstance(limit, bool) or (limit is not None and (not isinstance(limit, int) or limit < 0)):
        raise ValueError("limit must be a non-negative integer or None")
    specific = tuple(specific_app_ids) if specific_app_ids is not None else ()
    if specific:
        return sorted({normalize_app_id(app_id) for app_id in specific}, key=int)
    unseen = {normalize_app_id(app_id) for app_id in all_app_ids}.difference(
        normalize_app_id(app_id) for app_id in previously_seen_app_ids
    )
    selected = sorted(unseen, key=int)
    return selected[:limit] if limit is not None else selected


@dataclass(frozen=True)
class ScrapeConfig:
    import_my_own_steam_catalog: bool = True
    try_again_faulty_app_ids: bool = False
    allow_to_overwrite_existing_app_details: bool = False
    focus_on_probable_games: bool = False
    limit: int | None = None
    specific_app_ids: tuple[str | int, ...] | None = None


@dataclass
class ScrapeResult:
    selected: int = 0
    succeeded: int = 0
    cached: int = 0
    downloaded: int = 0
    faulty: int = 0
    failed: int = 0
    failed_app_ids: list[str] = field(default_factory=list)
    faulty_app_ids: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.failed == 0


def scrape_with_config(
    config: ScrapeConfig,
    client: SteamClient | None = None,
) -> ScrapeResult:
    active_client = client or SteamClient()
    steam_catalog: Mapping[str, Any]
    if config.specific_app_ids:
        steam_catalog = {}
    elif config.import_my_own_steam_catalog:
        steam_catalog = active_client.load_catalog()
    else:
        steam_catalog = active_client.load_steamspy_catalog()
    all_app_ids = list(steam_catalog)
    if config.import_my_own_steam_catalog and config.focus_on_probable_games and not config.specific_app_ids:
        all_app_ids = [app_id for app_id in all_app_ids if app_id.endswith("0")]
    previously_seen = load_previously_seen_app_ids(
        include_faulty_app_ids=not config.try_again_faulty_app_ids,
        data_dir=active_client.data_dir,
    )
    app_ids_to_scrape = select_app_ids(
        all_app_ids,
        previously_seen,
        limit=config.limit,
        specific_app_ids=config.specific_app_ids,
    )
    result = ScrapeResult(selected=len(app_ids_to_scrape))
    success_filename = get_previously_seen_app_ids_of_games(active_client.data_dir)
    error_filename = get_previously_seen_app_ids_of_non_games(active_client.data_dir)
    for app_id in app_ids_to_scrape:
        was_cached = active_client.app_details_path(app_id).exists()
        try:
            active_client.load_app_details(
                app_id,
                overwrite=config.allow_to_overwrite_existing_app_details,
            )
            active_client.append_app_id(success_filename, app_id)
        except InvalidAppDetailsError as exc:
            active_client.append_app_id(error_filename, app_id)
            result.faulty += 1
            result.faulty_app_ids.append(app_id)
            logger.warning("AppID %s was rejected: %s", app_id, exc)
        except (SteamAPIError, OSError, ValueError) as exc:
            result.failed += 1
            result.failed_app_ids.append(app_id)
            logger.error("AppID %s failed: %s", app_id, exc)
        else:
            result.succeeded += 1
            if was_cached and not config.allow_to_overwrite_existing_app_details:
                result.cached += 1
            else:
                result.downloaded += 1
    return result


def scrape_steam_data(
    import_my_own_steam_catalog: bool = True,
    try_again_faulty_app_ids: bool = False,
    allow_to_overwrite_existing_app_details: bool = False,
    focus_on_probable_games: bool = False,
    limit: int | None = None,
    specific_app_ids: Iterable[str | int] | None = None,
    *,
    client: SteamClient | None = None,
) -> ScrapeResult:
    specific = tuple(specific_app_ids) if specific_app_ids is not None else None
    config = ScrapeConfig(
        import_my_own_steam_catalog=import_my_own_steam_catalog,
        try_again_faulty_app_ids=try_again_faulty_app_ids,
        allow_to_overwrite_existing_app_details=allow_to_overwrite_existing_app_details,
        focus_on_probable_games=focus_on_probable_games,
        limit=limit,
        specific_app_ids=specific,
    )
    return scrape_with_config(config, client=client)


def non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be non-negative")
    return parsed


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return parsed


def positive_float(value: str) -> float:
    parsed = float(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def app_id_argument(value: str) -> str:
    try:
        return normalize_app_id(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scrape app details through the Steam API")
    parser.add_argument("--limit", type=non_negative_int, default=None, help="scrape at most this many unseen appIDs")
    parser.add_argument("--app-id", dest="app_ids", action="append", type=app_id_argument, default=None, metavar="APP_ID")
    parser.add_argument("--overwrite", action="store_true", help="download and replace cached app details")
    parser.add_argument("--try-again-faulty", action="store_true", help="retry appIDs in the faulty log")
    parser.add_argument("--include-all-app-ids", action="store_true", help="disable the probable-game appID filter")
    parser.add_argument(
        "--use-steamspy-catalog", action="store_true", help="use the SteamSpy catalog instead of Steam's catalog"
    )
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--timeout", type=positive_float, default=30.0)
    parser.add_argument("--max-attempts", type=positive_int, default=5)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        client = SteamClient(
            data_dir=args.data_dir,
            timeout=args.timeout,
            max_attempts=args.max_attempts,
        )
        config = ScrapeConfig(
            import_my_own_steam_catalog=not args.use_steamspy_catalog,
            try_again_faulty_app_ids=args.try_again_faulty,
            allow_to_overwrite_existing_app_details=args.overwrite,
            focus_on_probable_games=not args.include_all_app_ids,
            limit=args.limit,
            specific_app_ids=tuple(args.app_ids) if args.app_ids else None,
        )
        result = scrape_with_config(config, client=client)
    except (SteamAPIError, OSError, ValueError) as exc:
        print(f"Scraping failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"Selected {result.selected} appIDs: {result.succeeded} succeeded "
        f"({result.downloaded} downloaded, {result.cached} cached), "
        f"{result.faulty} faulty, {result.failed} failed."
    )
    if result.failed_app_ids:
        print(f"Failed appIDs: {', '.join(result.failed_app_ids)}", file=sys.stderr)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from steam_client import SteamAPIError, SteamClient, utc_date_stamp


def get_json_filename_for_steam_catalog(
    data_dir: str | Path = Path("data"),
    date_stamp=utc_date_stamp,
) -> str:
    client = SteamClient(data_dir=Path(data_dir), date_stamp=date_stamp)
    path = client.catalog_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def download_steam_catalog(
    client: SteamClient | None = None,
) -> tuple[dict[str, dict[str, str]], bool, int | None]:
    active_client = client or SteamClient()
    try:
        catalog = active_client.download_catalog()
    except (SteamAPIError, OSError) as exc:
        status_code = exc.status_code if isinstance(exc, SteamAPIError) else None
        return {}, False, status_code
    return catalog, True, 200


def load_steam_catalog(
    client: SteamClient | None = None,
) -> tuple[dict[str, dict[str, str]], bool, int | None]:
    active_client = client or SteamClient()
    try:
        catalog = active_client.load_catalog()
    except (SteamAPIError, OSError) as exc:
        status_code = exc.status_code if isinstance(exc, SteamAPIError) else None
        return {}, False, status_code
    return catalog, True, None


def main(client: SteamClient | None = None) -> bool:
    active_client = client or SteamClient()
    try:
        active_client.load_catalog()
    except (SteamAPIError, OSError) as exc:
        print(f"Steam catalog download failed: {exc}", file=sys.stderr)
        return False
    return True


def cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download and cache the Steam app catalog")
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--max-attempts", type=int, default=5)
    args = parser.parse_args(argv)
    try:
        client = SteamClient(
            data_dir=args.data_dir,
            timeout=args.timeout,
            max_attempts=args.max_attempts,
        )
    except ValueError as exc:
        parser.error(str(exc))
    return 0 if main(client) else 1


if __name__ == "__main__":
    raise SystemExit(cli())

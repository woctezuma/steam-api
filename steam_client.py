from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

STEAM_CATALOG_URL = "https://api.steampowered.com/ISteamApps/GetAppList/v0002/"
STEAM_APP_DETAILS_URL = "https://store.steampowered.com/api/appdetails"
STEAMSPY_CATALOG_URL = "https://steamspy.com/api.php"


class SteamAPIError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class InvalidAppDetailsError(SteamAPIError):
    def __init__(self, app_id: str, message: str, status_code: int | None = 200) -> None:
        super().__init__(message, status_code)
        self.app_id = app_id


def normalize_app_id(value: str | int) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"Invalid Steam appID: {value!r}")
    text = str(value).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError(f"Invalid Steam appID: {value!r}")
    return str(int(text))


def utc_date_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d")


def parse_steam_catalog(data: Any) -> dict[str, dict[str, str]]:
    try:
        apps = data["applist"]["apps"]
    except (KeyError, TypeError) as exc:
        raise SteamAPIError("Steam catalog response is missing applist.apps", 200) from exc
    if not isinstance(apps, list) or not apps:
        raise SteamAPIError("Steam catalog response contains no apps", 200)
    catalog: dict[str, dict[str, str]] = {}
    for app in apps:
        if not isinstance(app, Mapping) or not isinstance(app.get("name"), str):
            raise SteamAPIError("Steam catalog contains an invalid app entry", 200)
        raw_app_id = app.get("appid")
        if isinstance(raw_app_id, bool) or not isinstance(raw_app_id, (str, int)):
            raise SteamAPIError("Steam catalog contains an invalid appID", 200)
        try:
            app_id = normalize_app_id(raw_app_id)
        except ValueError as exc:
            raise SteamAPIError("Steam catalog contains an invalid appID", 200) from exc
        catalog[app_id] = {"name": app["name"]}
    return catalog


def validate_catalog(data: Any) -> dict[str, dict[str, str]]:
    if not isinstance(data, Mapping) or not data:
        raise SteamAPIError("Steam catalog cache is empty or invalid")
    catalog: dict[str, dict[str, str]] = {}
    for raw_app_id, record in data.items():
        try:
            app_id = normalize_app_id(raw_app_id)
        except ValueError as exc:
            raise SteamAPIError("Steam catalog cache contains an invalid appID") from exc
        if not isinstance(record, Mapping) or not isinstance(record.get("name"), str):
            raise SteamAPIError(f"Steam catalog cache has an invalid record for appID {app_id}")
        catalog[app_id] = {"name": record["name"]}
    return catalog


def validate_steamspy_catalog(data: Any) -> dict[str, Any]:
    if not isinstance(data, Mapping) or not data:
        raise SteamAPIError("SteamSpy catalog is empty or invalid")
    catalog: dict[str, Any] = {}
    for raw_app_id, record in data.items():
        try:
            app_id = normalize_app_id(raw_app_id)
        except ValueError as exc:
            raise SteamAPIError("SteamSpy catalog contains an invalid appID") from exc
        if not isinstance(record, Mapping) or not isinstance(record.get("name"), str):
            raise SteamAPIError(f"SteamSpy catalog has an invalid record for appID {app_id}")
        catalog[app_id] = dict(record)
    return catalog


def validate_app_details(data: Any, app_id: str) -> dict[str, Any]:
    if not isinstance(data, Mapping) or not data:
        raise SteamAPIError(f"App details for appID {app_id} are empty or invalid")
    if not isinstance(data.get("type"), str) or not data["type"]:
        raise SteamAPIError(f"App details for appID {app_id} are missing a valid type")
    return dict(data)


@dataclass
class SteamClient:
    data_dir: Path = Path("data")
    timeout: float = 30.0
    max_attempts: int = 5
    backoff_seconds: float = 1.0
    rate_limit: int = 200
    rate_window_seconds: float = 250.0
    session: requests.Session = field(default_factory=requests.Session)
    sleep: Callable[[float], None] = time.sleep
    date_stamp: Callable[[], str] = utc_date_stamp
    _query_count: int = field(default=0, init=False, repr=False)

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        if self.timeout <= 0:
            raise ValueError("timeout must be positive")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.backoff_seconds < 0:
            raise ValueError("backoff_seconds cannot be negative")
        if self.rate_limit < 1:
            raise ValueError("rate_limit must be at least 1")
        if self.rate_window_seconds < 0:
            raise ValueError("rate_window_seconds cannot be negative")

    def _wait_for_capacity(self) -> None:
        if self._query_count >= self.rate_limit:
            if self.rate_window_seconds:
                self.sleep(self.rate_window_seconds)
            self._query_count = 0
        self._query_count += 1

    def _sleep_before_retry(self, attempt: int, response: requests.Response | None = None) -> None:
        delay = self.backoff_seconds * (2 ** (attempt - 1))
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after is not None:
                try:
                    delay = max(delay, float(retry_after))
                except ValueError:
                    pass
        if delay:
            self.sleep(delay)

    def download_json(
        self,
        url: str,
        params: Mapping[str, str] | None = None,
    ) -> Any:
        for attempt in range(1, self.max_attempts + 1):
            self._wait_for_capacity()
            try:
                response = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException as exc:
                if attempt == self.max_attempts:
                    raise SteamAPIError(f"Request failed for {url}: {exc}") from exc
                self._sleep_before_retry(attempt)
                continue
            status_code = response.status_code
            if status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    if attempt == self.max_attempts:
                        raise SteamAPIError(f"Invalid JSON returned by {url}", status_code) from exc
                    self._sleep_before_retry(attempt, response)
                    continue
            retryable = status_code == 429 or 500 <= status_code < 600
            if not retryable or attempt == self.max_attempts:
                raise SteamAPIError(f"HTTP {status_code} returned by {url}", status_code)
            self._sleep_before_retry(attempt, response)
        raise SteamAPIError(f"Request failed for {url}")

    def load_json(self, filename: str | Path) -> Any:
        path = Path(filename)
        try:
            with path.open(encoding="utf-8") as handle:
                return json.load(handle)
        except FileNotFoundError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise SteamAPIError(f"Could not load valid JSON from {path}: {exc}") from exc

    def save_json(self, filename: str | Path, data: Any) -> bool:
        path = Path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_name: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=f".{path.name}.",
                delete=False,
            ) as handle:
                temporary_name = handle.name
                json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, path)
        finally:
            if temporary_name is not None and os.path.exists(temporary_name):
                os.unlink(temporary_name)
        return True

    def catalog_path(self) -> Path:
        return self.data_dir / f"{self.date_stamp()}_steam_catalog.json"

    def steamspy_catalog_path(self) -> Path:
        return self.data_dir / f"{self.date_stamp()}_steamspy.json"

    def app_details_path(self, app_id: str | int) -> Path:
        normalized = normalize_app_id(app_id)
        return self.data_dir / "appdetails" / f"appID_{normalized}.json"

    def append_app_id(self, filename: str | Path, app_id: str | int) -> None:
        normalized = normalize_app_id(app_id)
        path = Path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{normalized}\n")

    def download_catalog(self) -> dict[str, dict[str, str]]:
        return parse_steam_catalog(self.download_json(STEAM_CATALOG_URL))

    def load_catalog(self) -> dict[str, dict[str, str]]:
        path = self.catalog_path()
        if path.exists():
            return validate_catalog(self.load_json(path))
        catalog = self.download_catalog()
        self.save_json(path, catalog)
        return catalog

    def download_steamspy_catalog(self) -> dict[str, Any]:
        data = self.download_json(
            STEAMSPY_CATALOG_URL,
            params={"request": "all", "page": "0"},
        )
        return validate_steamspy_catalog(data)

    def load_steamspy_catalog(self) -> dict[str, Any]:
        path = self.steamspy_catalog_path()
        if path.exists():
            return validate_steamspy_catalog(self.load_json(path))
        catalog = self.download_steamspy_catalog()
        self.save_json(path, catalog)
        return catalog

    def download_app_details(self, app_id: str | int) -> dict[str, Any]:
        normalized = normalize_app_id(app_id)
        data = self.download_json(STEAM_APP_DETAILS_URL, params={"appids": normalized})
        if not isinstance(data, Mapping) or not isinstance(data.get(normalized), Mapping):
            raise InvalidAppDetailsError(normalized, f"AppID {normalized} returned an invalid response")
        payload = data[normalized]
        if payload.get("success") is not True:
            raise InvalidAppDetailsError(normalized, f"AppID {normalized} was not accepted by Steam")
        details = payload.get("data")
        if not isinstance(details, Mapping) or not details:
            raise InvalidAppDetailsError(normalized, f"AppID {normalized} returned no app details")
        try:
            return validate_app_details(details, normalized)
        except SteamAPIError as exc:
            raise InvalidAppDetailsError(normalized, str(exc)) from exc

    def read_app_details(self, app_id: str | int) -> dict[str, Any]:
        normalized = normalize_app_id(app_id)
        path = self.app_details_path(normalized)
        if not path.exists():
            raise SteamAPIError(f"No cached app details for appID {normalized}")
        return validate_app_details(self.load_json(path), normalized)

    def load_app_details(self, app_id: str | int, overwrite: bool = False) -> dict[str, Any]:
        normalized = normalize_app_id(app_id)
        path = self.app_details_path(normalized)
        if path.exists() and not overwrite:
            return self.read_app_details(normalized)
        details = self.download_app_details(normalized)
        self.save_json(path, details)
        return details

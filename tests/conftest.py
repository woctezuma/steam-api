from __future__ import annotations

from unittest import mock

import pytest
import requests

from steam_client import SteamClient

FAKE_APP_LIST = {
    "applist": {
        "apps": [
            {"appid": 10, "name": "Counter-Strike"},
            {"appid": 20, "name": "Team Fortress Classic"},
        ]
    }
}


@pytest.fixture
def client(tmp_path):
    session = mock.Mock(spec=requests.Session)
    active_client = SteamClient(
        data_dir=tmp_path / "data",
        session=session,
        backoff_seconds=0,
        rate_limit=1000,
        date_stamp=lambda: "20240102",
    )
    active_client.sleep = mock.Mock()
    return active_client


@pytest.fixture
def response_factory():
    def make_response(status_code=200, payload=None, headers=None, json_error=None):
        response = mock.Mock(spec=requests.Response)
        response.status_code = status_code
        response.headers = headers or {}
        if json_error is not None:
            response.json.side_effect = json_error
        else:
            response.json.return_value = payload
        return response

    return make_response


@pytest.fixture
def game_details_factory():
    def make_game(app_id=10):
        return {
            "type": "game",
            "name": f"Game {app_id}",
            "steam_appid": app_id,
            "required_age": 0,
            "is_free": False,
            "developers": ["Developer"],
            "publishers": ["Publisher"],
            "price_overview": {"initial": 1999},
            "platforms": {"windows": True, "mac": False, "linux": True},
            "metacritic": {"score": 80},
            "categories": [
                {"id": 30, "description": "Steam Workshop"},
                {"id": "1", "description": "Multi-player"},
            ],
            "genres": [{"id": "1", "description": "Action"}],
            "recommendations": {"total": 100},
            "achievements": {"total": 5},
            "release_date": {"date": "Jan 2, 2020", "coming_soon": False},
            "dlc": [620],
            "demos": {"appid": 620},
            "controller_support": "full",
            "drm_notice": None,
            "ext_user_account_notice": "Account required",
            "supported_languages": "English<strong>*</strong>",
            "short_description": "Short description",
            "about_the_game": "Long description",
        }

    return make_game


def aggregated_game(
    app_id,
    release_date,
    categories,
    genres,
    price,
    metacritic,
    required_age=0,
    drm_notice=None,
):
    return {
        "name": f"Game {app_id}",
        "steam_appid": app_id,
        "required_age": required_age,
        "is_free": False,
        "developers": ["Developer"],
        "publishers": ["Publisher"],
        "price_overview": price,
        "platforms": {"windows": True, "mac": False, "linux": True},
        "metacritic": metacritic,
        "categories": categories,
        "genres": genres,
        "recommendations": 100 + app_id,
        "achievements": app_id,
        "release_date": {"date": release_date, "is_released": True},
        "dlc": 1,
        "demos": app_id % 2 == 0,
        "controller_support": app_id % 2 == 0,
        "drm_notice": drm_notice,
        "ext_user_account_notice": False,
    }


@pytest.fixture
def aggregated_data(client):
    database = {
        "10": aggregated_game(10, "Jan 1, 2020", [30], [1], 1000, 80),
        "20": aggregated_game(20, "15 Jan 2020", [51], [1], 2000, None, required_age="16"),
        "30": aggregated_game(30, "February 2020", [30, 51], [2], None, 60),
        "40": aggregated_game(40, "Mar 3, 2021", [], [], 3000, 70, drm_notice="Denuvo"),
    }
    categories = {"30": "Steam Workshop", "51": "Steam Workshop"}
    genres = {"1": "Action", "2": "Adventure"}
    client.save_json(client.data_dir / "steamspy.json", database)
    client.save_json(client.data_dir / "categories.json", categories)
    client.save_json(client.data_dir / "genres.json", genres)
    return database, categories, genres

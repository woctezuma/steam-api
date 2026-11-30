import os
import tempfile
import unittest
from unittest import mock

import analyze_steam_database
import build_tag_map
import steam_catalog_utils
from steam_spy import select_app_ids

FAKE_APP_LIST = {
    'applist': {
        'apps': [
            {'appid': 10, 'name': 'Counter-Strike'},
            {'appid': 20, 'name': 'Team Fortress Classic'},
        ],
    },
}


def mock_download_json_data(payload=FAKE_APP_LIST, status_code=200):
    return mock.patch.object(
        steam_catalog_utils.steampi.json_utils,
        'download_json_data',
        return_value=(payload, status_code),
    )


def mock_catalog_filename(tmp_dir):
    return mock.patch.object(
        steam_catalog_utils,
        'get_json_filename_for_steam_catalog',
        return_value=os.path.join(tmp_dir, 'steam_catalog.json'),
    )


class TestSteamCatalogUtilsMethods(unittest.TestCase):
    def test_download_steam_catalog(self):
        with mock_download_json_data():
            catalog, success_flag, status_code = steam_catalog_utils.download_steam_catalog()

        assert success_flag
        assert status_code == 200
        assert catalog == {
            '10': {'name': 'Counter-Strike'},
            '20': {'name': 'Team Fortress Classic'},
        }

    def test_download_steam_catalog_failure(self):
        with mock_download_json_data(payload=None, status_code=503):
            catalog, success_flag, status_code = steam_catalog_utils.download_steam_catalog()

        assert not success_flag
        assert status_code == 503
        assert catalog == {}

    def test_load_steam_catalog_downloads_then_uses_cache(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with mock_catalog_filename(tmp_dir), mock_download_json_data() as mocked_download:
                catalog, success_flag, _ = steam_catalog_utils.load_steam_catalog()
                assert success_flag
                assert catalog['10']['name'] == 'Counter-Strike'
                assert mocked_download.call_count == 1

                catalog, success_flag, _ = steam_catalog_utils.load_steam_catalog()
                assert success_flag
                assert mocked_download.call_count == 1

    def test_main(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            with mock_catalog_filename(tmp_dir), mock_download_json_data():
                assert steam_catalog_utils.main()


class TestSelectAppIdsMethods(unittest.TestCase):
    def test_sorts_numerically_and_skips_seen_app_ids(self):
        selected = select_app_ids(['100', '20', '9'], {'20'})
        assert selected == ['9', '100']

    def test_limit(self):
        selected = select_app_ids(['100', '20', '9'], set(), limit=2)
        assert selected == ['9', '20']

    def test_specific_app_ids_override_seen_app_ids(self):
        selected = select_app_ids(['10', '20'], {'10'}, specific_app_ids=['20', '10'])
        assert selected == ['10', '20']


class TestAnalyzeSteamDatabaseMethods(unittest.TestCase):
    def test_main(self):
        assert analyze_steam_database.main()


class TestBuildTagMapMethods(unittest.TestCase):
    def test_main(self):
        assert build_tag_map.main()


if __name__ == '__main__':
    unittest.main()

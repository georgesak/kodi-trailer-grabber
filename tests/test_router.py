"""Unit tests for addon.router and addon.py actions."""

import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import addon  # noqa: E402
from resources.lib import config  # noqa: E402


class TestRouter(unittest.TestCase):
    def setUp(self):
        STATE.reset()

    def test_movie_click_dispatches_for_negative_and_valid_handles(self):
        for handle in (-1, 5):
            for click_action, target_fn in (
                ("grab", "grab"),
                ("play", "play_trailer"),
                ("menu", "show_movie_context_menu"),
            ):
                with self.subTest(handle=handle, click_action=click_action):
                    STATE.reset()
                    STATE.settings["default_click_action"] = click_action
                    with mock.patch.object(addon, "HANDLE", handle), \
                            mock.patch.object(addon, target_fn) as target:
                        addon.router(
                            "?action=movie_click&movie_id=123&title=Test&year=2026"
                        )
                    target.assert_called_once()
                    if handle == 5:
                        self.assertEqual(
                            STATE.end_of_directory_calls,
                            [(5, False, False)],
                        )
                    else:
                        self.assertEqual(STATE.end_of_directory_calls, [])

    def test_choose_trailer_and_details_execute_with_valid_handle(self):
        with mock.patch.object(addon, "HANDLE", 5), \
                mock.patch.object(addon, "choose_trailer") as choose_mock:
            addon.router("?action=choose_trailer&movie_id=42&title=Film&year=2026")
        choose_mock.assert_called_once_with("42", "Film", "2026")
        self.assertEqual(STATE.end_of_directory_calls, [(5, False, False)])

        STATE.reset()
        with mock.patch.object(addon, "HANDLE", 5), \
                mock.patch.object(addon, "show_details") as details_mock:
            addon.router("?action=details&movie_id=42")
        details_mock.assert_called_once_with("42")
        self.assertEqual(STATE.end_of_directory_calls, [(5, False, False)])

    def test_malformed_and_negative_page_defaults_to_one(self):
        for raw in ("abc", "-3", "0"):
            with self.subTest(raw=raw):
                with mock.patch.object(addon, "list_movies") as list_mock:
                    addon.router("?action=list&page=%s" % raw)
                list_mock.assert_called_once_with(page=1)

    def test_missing_movie_id_notifies_without_crashing(self):
        for query in (
            "?action=grab&title=NoId",
            "?action=choose_trailer&title=NoId",
            "?action=details",
            "?action=movie_click&title=NoId",
        ):
            with self.subTest(query=query):
                STATE.reset()
                with mock.patch.object(addon, "client") as client_mock, \
                        mock.patch.object(addon, "grab") as grab_mock, \
                        mock.patch.object(addon, "choose_trailer") as choose_mock, \
                        mock.patch.object(addon, "show_details") as details_mock:
                    addon.router(query)
                self.assertEqual(len(STATE.notifications), 1)
                self.assertEqual(STATE.notifications[0][2], "error")
                client_mock.assert_not_called()
                grab_mock.assert_not_called()
                choose_mock.assert_not_called()
                details_mock.assert_not_called()

    def test_missing_movie_details_on_play_notifies_error(self):
        with mock.patch.object(addon, "play_trailer") as play_mock:
            addon.router("?action=play")
        self.assertEqual(len(STATE.notifications), 1)
        self.assertEqual(STATE.notifications[0][2], "error")
        play_mock.assert_not_called()

    def test_install_ytdlp_does_not_write_ytdlp_status(self):
        with mock.patch.object(
            addon.ytdlp_loader, "bootstrap", return_value=(True, "ok")
        ), mock.patch.object(config, "set_") as set_mock:
            addon.install_ytdlp()
        set_mock.assert_not_called()
        self.assertNotIn("ytdlp_status", STATE.settings)


if __name__ == "__main__":
    unittest.main()

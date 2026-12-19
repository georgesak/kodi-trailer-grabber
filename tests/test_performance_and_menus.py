"""Unit tests for Phase 3 performance optimizations and shared UI helpers."""

import os
import tempfile
import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import addon  # noqa: E402
from resources.lib import config, downloader  # noqa: E402


class TestPerformanceAndMenus(unittest.TestCase):
    def setUp(self):
        STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = self.tmpdir.name
        with open(
            os.path.join(self.tmpdir.name, "Movie One 2026.mp4"), "wb"
        ) as handle:
            handle.write(b"v")

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_list_movies_scans_folder_and_ffmpeg_once_with_offscreen_items(self):
        movies = [
            {
                "id": idx,
                "title": name,
                "release_date": "2026-06-01",
                "genre_ids": [],
                "vote_average": 7.0,
                "overview": "Plot",
                "poster_path": "/p%d.jpg" % idx,
                "backdrop_path": "/b%d.jpg" % idx,
            }
            for idx, name in enumerate(
                ("Movie One", "Movie Two", "Movie Three", "Movie Four"), start=1
            )
        ]
        fake_client = mock.Mock()
        fake_client.discover.return_value = {"results": movies, "total_pages": 2}

        real_listdir = os.listdir
        listdir_calls = []

        def counting_listdir(path):
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(
                os.path.abspath(self.tmpdir.name)
            ):
                listdir_calls.append(path)
            return real_listdir(path)

        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.genres_mod, "genre_map", return_value={}), \
                mock.patch.object(downloader.os, "listdir", side_effect=counting_listdir), \
                mock.patch.object(addon.ffmpeg_loader, "installed", return_value=True) as ff_mock:
            addon.list_movies(page=1)

        self.assertEqual(len(listdir_calls), 1)
        self.assertEqual(ff_mock.call_count, 1)
        # 3 page-1 utility items + 4 movies + Next page >>
        self.assertEqual(len(STATE.directory_items), 8)
        self.assertEqual(STATE.directory_items[0][2].label, "Search movies...")
        self.assertEqual(STATE.directory_items[1][2].label, "Local trailers (1/20)")
        self.assertEqual(STATE.directory_items[2][2].label, "Auto-fill trailer folder")
        self.assertTrue(
            all(item.offscreen for _h, _u, item, _f in STATE.directory_items)
        )
        self.assertTrue(STATE.directory_items[3][2].label.startswith("[COLOR lime]* [/COLOR]"))
        self.assertFalse(STATE.directory_items[4][2].label.startswith("[COLOR lime]* [/COLOR]"))

        # page=2 omits the 3 header items (4 movies + Back/no Next page here -> 4 items since total_pages=2)
        STATE.directory_items.clear()
        listdir_calls.clear()
        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.genres_mod, "genre_map", return_value={}), \
                mock.patch.object(downloader.os, "listdir", side_effect=counting_listdir), \
                mock.patch.object(addon.ffmpeg_loader, "installed", return_value=True):
            addon.list_movies(page=2)
        self.assertEqual(len(listdir_calls), 1)
        self.assertEqual(len(STATE.directory_items), 4)

    def test_config_caches_addon_and_reloads_on_open_settings(self):
        original_addon = config.ADDON
        new_addon = mock.Mock()
        new_addon.getSetting.return_value = "cached-val"
        try:
            config.ADDON = new_addon
            with mock.patch.object(config.xbmcaddon, "Addon") as addon_ctor:
                self.assertEqual(config.get("api_key"), "cached-val")
                self.assertEqual(config.get("region"), "cached-val")
                addon_ctor.assert_not_called()

                refreshed = mock.Mock()
                addon_ctor.return_value = refreshed
                config.open_settings()
                new_addon.openSettings.assert_called_once()
                addon_ctor.assert_called_once()
                self.assertIs(config.ADDON, refreshed)
        finally:
            config.ADDON = original_addon

    def test_context_menu_parity_across_local_and_ffmpeg_states(self):
        movie = {
            "id": 42,
            "title": "Sample",
            "release_date": "2026-08-01",
            "genre_ids": [],
            "poster_path": "/p.jpg",
            "backdrop_path": "/b.jpg",
        }
        for has_local in (False, True):
            for have_ffmpeg in (False, True):
                with self.subTest(has_local=has_local, have_ffmpeg=have_ffmpeg):
                    STATE.reset()
                    captured_options = []

                    class CapturingDialog(kodi_mocks._FakeDialog):
                        def contextmenu(self, items):
                            captured_options.extend(items)
                            return -1

                    with mock.patch.object(
                        addon.downloader, "already_have", return_value=has_local
                    ), mock.patch.object(
                        addon.ffmpeg_loader, "installed", return_value=have_ffmpeg
                    ), mock.patch.object(
                        addon.xbmcgui, "Dialog", CapturingDialog
                    ):
                        addon.add_movie_item(movie, {})
                        addon.show_movie_context_menu(42, "Sample", "2026")

                    item_labels = [
                        lbl for lbl, _cmd in STATE.directory_items[0][2].context_menu
                    ]
                    self.assertEqual(item_labels, captured_options)

    def test_play_trailer_attaches_artwork_and_metadata(self):
        local_path = os.path.join(self.tmpdir.name, "Movie One 2026.mp4")
        addon.play_trailer(
            "1",
            "Movie One",
            "2026",
            poster="https://img/p.jpg",
            fanart="https://img/f.jpg",
        )
        self.assertEqual(len(STATE.played), 1)
        played_url, played_item = STATE.played[0]
        self.assertEqual(played_url, local_path)
        self.assertTrue(played_item.offscreen)
        self.assertEqual(played_item.art["poster"], "https://img/p.jpg")
        self.assertEqual(played_item.art["thumb"], "https://img/p.jpg")
        self.assertEqual(played_item.art["icon"], "https://img/p.jpg")
        self.assertEqual(played_item.art["fanart"], "https://img/f.jpg")
        self.assertEqual(played_item.getVideoInfoTag().data["title"], "Movie One")
        self.assertEqual(played_item.getVideoInfoTag().data["year"], 2026)
        self.assertEqual(played_item.getVideoInfoTag().data["mediatype"], "movie")

    def test_grab_passes_probed_info_to_download(self):
        raw_info = {"id": "yt123", "extractor": "youtube"}
        fake_client = mock.Mock()
        fake_client.videos.return_value = [
            {
                "site": "YouTube",
                "key": "yt123",
                "type": "Trailer",
                "official": True,
                "name": "Official Trailer",
                "size": 1080,
                "published_at": "2026-05-01",
            }
        ]
        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(
                    addon.downloader,
                    "probe_info",
                    return_value=(1080, raw_info, ""),
                ), mock.patch.object(
                    addon.downloader,
                    "download",
                    return_value=os.path.join(self.tmpdir.name, "Movie One 2026.mp4"),
                ) as dl_mock, mock.patch.object(
                    addon.downloader, "prune", return_value=0
                ):
            addon.grab("1", "Movie One", "2026")

        dl_mock.assert_called_once()
        self.assertIs(dl_mock.call_args.kwargs["pre_extracted_info"], raw_info)


if __name__ == "__main__":
    unittest.main()

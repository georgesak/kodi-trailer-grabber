"""Unit tests for Phase 4 UX features: search, local trailers, autofill, HD preview fallback."""

import os
import tempfile
import types
import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import addon  # noqa: E402
from resources.lib import downloader  # noqa: E402
from resources.lib.tmdb import Tmdb  # noqa: E402


class TestUxFeatures(unittest.TestCase):
    def setUp(self):
        STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = self.tmpdir.name
        STATE.settings["max_height"] = "1080"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _touch(self, name, mtime=None, data=b"x" * 1024):
        path = os.path.join(self.tmpdir.name, name)
        with open(path, "wb") as handle:
            handle.write(data)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_tmdb_search_params_and_empty_short_circuit(self):
        tmdb = Tmdb("fake-key", region="CA")
        with mock.patch.object(tmdb, "_get", return_value={"results": []}) as get_mock:
            empty = tmdb.search("   ")
            self.assertEqual(empty, {"results": [], "total_pages": 1})
            get_mock.assert_not_called()

            tmdb.search("Dune", page=2, include_adult=False, region="GB")
        get_mock.assert_called_once_with(
            "/search/movie",
            query="Dune",
            page=2,
            include_adult="false",
            region="GB",
        )

    def test_local_trailers_sorted_newest_first_and_traversal_rejected(self):
        self._touch("Old Movie 2025.mp4", mtime=1700000000)
        self._touch("New Movie 2026.mp4", mtime=1750000000)
        self._touch("New Movie 2026.norm_tmp.mp4", mtime=1760000000)

        with mock.patch.object(addon, "HANDLE", 5), \
                mock.patch.object(addon.ffmpeg_loader, "installed", return_value=True):
            addon.router("?action=local_trailers")

        self.assertEqual(len(STATE.directory_items), 2)
        self.assertTrue(STATE.directory_items[0][2].label.startswith("New Movie 2026"))
        self.assertTrue(STATE.directory_items[1][2].label.startswith("Old Movie 2025"))
        menu_labels = [lbl for lbl, _ in STATE.directory_items[0][2].context_menu]
        self.assertIn("Play trailer", menu_labels)
        self.assertIn("Normalize audio", menu_labels)
        self.assertIn("Delete local trailer", menu_labels)
        self.assertIn("Normalize all local trailers", menu_labels)
        self.assertIn("Prune trailer folder now", menu_labels)

        self.assertIsNone(downloader.resolve_local_trailer_name("../secret.mp4"))
        self.assertIsNone(downloader.resolve_local_trailer_name("sub/New Movie 2026.mp4"))
        self.assertIsNone(downloader.resolve_local_trailer_name("New Movie 2026.norm_tmp.mp4"))

    def test_play_normalize_and_delete_local_routes(self):
        path = self._touch("Local Film 2026.mp4")

        addon.router("?action=play_local&filename=Local+Film+2026.mp4")
        self.assertEqual(len(STATE.played), 1)
        self.assertEqual(STATE.played[0][0], path)

        STATE.reset()
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = self.tmpdir.name
        with mock.patch.object(addon.ffmpeg_loader, "installed", return_value=True), \
                mock.patch.object(
                    addon.downloader, "normalize_audio", return_value=(True, "")
                ) as norm_mock:
            addon.router("?action=normalize_local&filename=Local+Film+2026.mp4")
        norm_mock.assert_called_once()
        self.assertIn("Container.Refresh", STATE.executed_builtins)

        STATE.reset()
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = self.tmpdir.name
        STATE.yesno_response = True
        addon.router("?action=delete_local&filename=Local+Film+2026.mp4")
        self.assertFalse(os.path.exists(path))
        self.assertIn("Container.Refresh", STATE.executed_builtins)

    def test_search_movies_cancel_and_paginated_results(self):
        STATE.input_responses = [""]
        with mock.patch.object(addon, "HANDLE", 5), \
                mock.patch.object(addon, "client") as client_mock:
            addon.router("?action=search")
        client_mock.assert_not_called()
        self.assertEqual(STATE.end_of_directory_calls, [(5, False, False)])

        STATE.reset()
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = self.tmpdir.name
        self._touch("Dune 2026.mp4")
        fake_client = mock.Mock()
        fake_client.search.return_value = {
            "results": [
                {
                    "id": 10,
                    "title": "Dune",
                    "release_date": "2026-05-01",
                    "genre_ids": [],
                }
            ],
            "total_pages": 3,
        }
        with mock.patch.object(addon, "HANDLE", 5), \
                mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.genres_mod, "genre_map", return_value={}), \
                mock.patch.object(addon.ffmpeg_loader, "installed", return_value=False):
            addon.router("?action=search&query=Dune&page=1")

        self.assertEqual(len(STATE.directory_items), 2)
        self.assertTrue(STATE.directory_items[0][2].label.startswith("[COLOR lime]* [/COLOR]Dune"))
        self.assertEqual(STATE.directory_items[1][2].label, "Next page >>")
        self.assertIn("action=search", STATE.directory_items[1][1])
        self.assertIn("query=Dune", STATE.directory_items[1][1])
        self.assertIn("page=2", STATE.directory_items[1][1])

    def test_autofill_fills_missing_slots_and_reuses_probed_info(self):
        STATE.settings["trailer_cap"] = "3"
        STATE.yesno_response = True
        self._touch("Existing 2026.mp4")

        movies = [
            {"id": 1, "title": "Existing", "release_date": "2026-06-01"},
            {"id": 2, "title": "Missing One", "release_date": "2026-07-01"},
            {"id": 3, "title": "Missing Two", "release_date": "2026-08-01"},
            {"id": 4, "title": "Missing Three", "release_date": "2026-09-01"},
        ]
        fake_client = mock.Mock()
        fake_client.discover.return_value = {"results": movies, "total_pages": 1}
        fake_client.videos.side_effect = lambda mid: [
            {"site": "YouTube", "key": "yt_%d" % mid, "type": "Trailer", "official": True, "size": 1080}
        ]

        downloaded_keys = []

        def fake_dl(key, title, year, progress_cb=None, cancel_cb=None, pre_extracted_info=None):
            downloaded_keys.append((key, pre_extracted_info))
            return self._touch("%s %s.mp4" % (title, year))

        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.ytdlp_loader, "load", return_value=object()), \
                mock.patch.object(
                    addon.downloader,
                    "probe_info",
                    side_effect=lambda k: (1080, {"id": k}, ""),
                ), mock.patch.object(
                    addon.downloader, "download", side_effect=fake_dl
                ), mock.patch.object(
                    addon.downloader, "prune", return_value=0
                ) as prune_mock:
            addon.autofill_trailers()

        self.assertEqual(
            downloaded_keys,
            [("yt_2", {"id": "yt_2"}), ("yt_3", {"id": "yt_3"})],
        )
        prune_mock.assert_called_once()
        self.assertIn("Auto-fill saved 2 trailer(s)", STATE.notifications[-1][1])

    def test_autofill_prompts_when_full_and_prunes(self):
        STATE.settings["trailer_cap"] = "2"
        STATE.numeric_responses = ["1"]
        self._touch("Old One 2026.mp4", mtime=1700000000)
        self._touch("Old Two 2026.mp4", mtime=1710000000)

        fake_client = mock.Mock()
        fake_client.discover.return_value = {
            "results": [
                {"id": 9, "title": "Fresh Film", "release_date": "2026-10-01"},
                {"id": 10, "title": "Extra Film", "release_date": "2026-11-01"},
            ],
            "total_pages": 1,
        }
        fake_client.videos.return_value = [
            {"site": "YouTube", "key": "yt_9", "type": "Trailer", "official": True, "size": 1080}
        ]

        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.ytdlp_loader, "load", return_value=object()), \
                mock.patch.object(
                    addon.downloader, "probe_info", return_value=(1080, {"id": "yt_9"}, "")
                ), mock.patch.object(
                    addon.downloader,
                    "download",
                    side_effect=lambda k, t, y, **kw: self._touch("%s %s.mp4" % (t, y), mtime=1750000000),
                ):
            addon.autofill_trailers()

        self.assertFalse(os.path.exists(os.path.join(self.tmpdir.name, "Old One 2026.mp4")))
        self.assertTrue(os.path.isfile(os.path.join(self.tmpdir.name, "Fresh Film 2026.mp4")))
        self.assertIn("pruned 1 old", STATE.notifications[-1][1])

    def test_autofill_cancel_stops_cleanly(self):
        STATE.settings["trailer_cap"] = "3"
        STATE.yesno_response = True
        STATE.progress_canceled = True
        fake_client = mock.Mock()
        fake_client.discover.return_value = {
            "results": [{"id": 1, "title": "One", "release_date": "2026-06-01"}],
            "total_pages": 1,
        }
        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.ytdlp_loader, "load", return_value=object()), \
                mock.patch.object(addon.downloader, "download") as dl_mock:
            addon.autofill_trailers()
        dl_mock.assert_not_called()
        self.assertIn("Auto-fill cancelled (0 downloaded)", STATE.notifications[-1][1])

    def test_play_trailer_falls_back_to_second_candidate(self):
        fake_client = mock.Mock()
        fake_client.videos.return_value = [
            {"site": "YouTube", "key": "bad_1", "type": "Trailer", "official": True, "size": 1080, "published_at": "2026-06-02"},
            {"site": "YouTube", "key": "good_2", "type": "Trailer", "official": True, "size": 1080, "published_at": "2026-06-01"},
        ]
        tried = []

        def fake_stream(key):
            tried.append(key)
            if key == "bad_1":
                return None, "geo blocked"
            return "https://stream.invalid/hd.m3u8", ""

        with mock.patch.object(addon, "client", return_value=fake_client), \
                mock.patch.object(addon.downloader, "find_local_trailer", return_value=None), \
                mock.patch.object(addon.downloader, "get_stream_url", side_effect=fake_stream):
            addon.play_trailer("5", "Sample", "2026")

        self.assertEqual(tried, ["bad_1", "good_2"])
        self.assertEqual(STATE.played[0][0], "https://stream.invalid/hd.m3u8")

    def test_get_stream_url_prefers_hd_up_to_max_height(self):
        STATE.settings["max_height"] = "720"
        captured = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                captured.update(options)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=False):
                return {
                    "formats": [
                        {"vcodec": "avc1", "acodec": "mp4a", "height": 360, "url": "https://cdn/360.mp4"},
                        {"vcodec": "avc1", "acodec": "mp4a", "height": 720, "url": "https://cdn/720.m3u8"},
                        {"vcodec": "avc1", "acodec": "mp4a", "height": 1080, "url": "https://cdn/1080.m3u8"},
                    ]
                }

        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader,
                    "load",
                    return_value=types.SimpleNamespace(YoutubeDL=FakeYoutubeDL),
                ):
            url, err = downloader.get_stream_url("abc")

        self.assertEqual(err, "")
        self.assertEqual(url, "https://cdn/720.m3u8")
        self.assertIn("height<=720", captured["format"])
        self.assertEqual(
            captured["extractor_args"]["youtube"]["player_client"],
            ["web_embedded", "default"],
        )


if __name__ == "__main__":
    unittest.main()

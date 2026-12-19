"""Unit tests for resources.lib.tmdb and addon.show_details certification fallback."""

import urllib.error
import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import addon  # noqa: E402
from resources.lib import http_util  # noqa: E402
from resources.lib.tmdb import Tmdb, TmdbError, pick_trailer, rank_trailers  # noqa: E402


class TestTmdb(unittest.TestCase):
    def setUp(self):
        STATE.reset()

    def test_discover_allow_unrated_uses_lte_and_us_for_mpaa(self):
        tmdb = Tmdb("fake-key", region="GB")
        with mock.patch.object(tmdb, "_get", return_value={}) as get_mock:
            tmdb.discover(
                max_certification="PG-13",
                allow_unrated=True,
                region="GB",
            )
        args, kwargs = get_mock.call_args
        self.assertEqual(args, ("/discover/movie",))
        self.assertEqual(kwargs["region"], "GB")
        self.assertEqual(kwargs["certification_country"], "US")
        self.assertEqual(kwargs["certification.lte"], "PG-13")
        self.assertNotIn("certification", kwargs)

    def test_discover_disallow_unrated_uses_explicit_mpaa_list(self):
        tmdb = Tmdb("fake-key", region="GB")
        with mock.patch.object(tmdb, "_get", return_value={}) as get_mock:
            tmdb.discover(
                max_certification="PG-13",
                allow_unrated=False,
                region="GB",
            )
        _, kwargs = get_mock.call_args
        self.assertEqual(kwargs["region"], "GB")
        self.assertEqual(kwargs["certification_country"], "US")
        self.assertEqual(kwargs["certification"], "G|PG|PG-13")
        self.assertNotIn("certification.lte", kwargs)
        self.assertNotIn("NR", kwargs["certification"])

    def test_rank_and_pick_trailers(self):
        videos = [
            {
                "site": "Vimeo",
                "key": "skip",
                "type": "Trailer",
                "official": True,
                "size": 1080,
                "published_at": "2026-01-01",
            },
            {
                "site": "YouTube",
                "key": "teaser1",
                "type": "Teaser",
                "official": True,
                "size": 1080,
                "published_at": "2026-05-01",
            },
            {
                "site": "YouTube",
                "key": "unofficial",
                "type": "Trailer",
                "official": False,
                "size": 1080,
                "published_at": "2026-06-01",
            },
            {
                "site": "YouTube",
                "key": "official_1080",
                "type": "Trailer",
                "official": True,
                "size": 1080,
                "published_at": "2026-04-01",
            },
        ]
        ranked = rank_trailers(videos)
        self.assertEqual(
            [v["key"] for v in ranked],
            ["official_1080", "unofficial", "teaser1"],
        )
        self.assertEqual(pick_trailer(videos)["key"], "official_1080")

    def test_certification_from_details(self):
        details = {
            "release_dates": {
                "results": [
                    {
                        "iso_3166_1": "GB",
                        "release_dates": [{"certification": ""}],
                    },
                    {
                        "iso_3166_1": "US",
                        "release_dates": [
                            {"certification": "  "},
                            {"certification": "PG-13"},
                        ],
                    },
                ]
            }
        }
        self.assertEqual(Tmdb.certification_from_details(details, "GB"), "")
        self.assertEqual(Tmdb.certification_from_details(details, "US"), "PG-13")

    def test_show_details_falls_back_to_us_certification(self):
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["region"] = "GB"
        details = {
            "title": "Sample Film",
            "release_date": "2026-07-10",
            "runtime": 110,
            "vote_average": 7.5,
            "vote_count": 200,
            "genres": [{"name": "Drama"}],
            "overview": "Plot.",
            "release_dates": {
                "results": [
                    {
                        "iso_3166_1": "GB",
                        "release_dates": [{"certification": ""}],
                    },
                    {
                        "iso_3166_1": "US",
                        "release_dates": [{"certification": "PG-13"}],
                    },
                ]
            },
        }
        fake_client = mock.Mock()
        fake_client.details.return_value = details
        with mock.patch.object(addon, "client", return_value=fake_client):
            addon.show_details("99")
        self.assertEqual(len(STATE.textviewer_dialogs), 1)
        self.assertIn("Certification (US): PG-13", STATE.textviewer_dialogs[0][1])

    def test_get_sends_user_agent_and_retries_only_between_attempts(self):
        captured_requests = []

        def fail_429(req, timeout=15):
            captured_requests.append(req)
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {}, None
            )

        tmdb = Tmdb("fake-key")
        with mock.patch("urllib.request.urlopen", side_effect=fail_429):
            with self.assertRaises(TmdbError):
                tmdb._get("/genre/movie/list")

        self.assertEqual(len(captured_requests), 3)
        self.assertEqual(
            captured_requests[0].get_header("User-agent"),
            http_util.USER_AGENT,
        )
        self.assertEqual(STATE.wait_calls, [1, 2])

    def test_get_aborts_immediately_when_kodi_abort_requested(self):
        STATE.abort_requested = True

        def fail_urlerror(req, timeout=15):
            raise urllib.error.URLError("temp failure")

        tmdb = Tmdb("fake-key")
        with mock.patch("urllib.request.urlopen", side_effect=fail_urlerror) as mock_open:
            with self.assertRaises(TmdbError) as ctx:
                tmdb._get("/genre/movie/list")

        self.assertIn("aborted", str(ctx.exception).lower())
        self.assertEqual(mock_open.call_count, 1)
        self.assertEqual(STATE.wait_calls, [1])


if __name__ == "__main__":
    unittest.main()

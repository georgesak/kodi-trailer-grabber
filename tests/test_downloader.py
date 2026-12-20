"""Unit tests for resources.lib.downloader download overwrite and cleanup."""

import json
import os
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import addon  # noqa: E402
from resources.lib import downloader  # noqa: E402


class TestDownloader(unittest.TestCase):
    def setUp(self):
        STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        STATE.settings["trailer_dir"] = self.tmpdir.name
        STATE.settings["normalize_audio"] = "false"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _make_fake_ytdlp(self, captured_opts, output_ext=".mp4", error=None):
        class FakeYoutubeDL:
            def __init__(self, options):
                captured_opts.update(options)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=True):
                if error is not None:
                    raise error
                path = captured_opts["outtmpl"].replace("%(ext)s", output_ext.lstrip("."))
                with open(path, "wb") as handle:
                    handle.write(b"new-video")
                return {"requested_downloads": [{"filepath": path}]}

        return types.SimpleNamespace(YoutubeDL=FakeYoutubeDL)

    def test_download_sets_overwrites_and_removes_stale_sibling(self):
        old_webm = os.path.join(self.tmpdir.name, "Movie 2026.webm")
        other_webm = os.path.join(self.tmpdir.name, "Other Movie 2026.webm")
        for path in (old_webm, other_webm):
            with open(path, "wb") as handle:
                handle.write(b"old-video")

        captured = {}
        fake_ytdlp = self._make_fake_ytdlp(captured, output_ext=".mp4")
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(downloader.ytdlp_loader, "load", return_value=fake_ytdlp), \
                mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            result = downloader.download("abc123", "Movie", "2026")

        self.assertTrue(captured.get("overwrites"))
        self.assertEqual(result, os.path.join(self.tmpdir.name, "Movie 2026.mp4"))
        self.assertTrue(os.path.isfile(result))
        self.assertFalse(os.path.exists(old_webm))
        self.assertTrue(os.path.isfile(other_webm))

    def test_failed_download_keeps_existing_trailer(self):
        old_webm = os.path.join(self.tmpdir.name, "Movie 2026.webm")
        with open(old_webm, "wb") as handle:
            handle.write(b"old-video")

        captured = {}
        fake_ytdlp = self._make_fake_ytdlp(
            captured, error=RuntimeError("network error")
        )
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(downloader.ytdlp_loader, "load", return_value=fake_ytdlp), \
                mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            with self.assertRaises(downloader.DownloadError):
                downloader.download("abc123", "Movie", "2026")

        self.assertTrue(os.path.isfile(old_webm))

    def test_format_movie_label_and_trailer_stem_without_year(self):
        self.assertEqual(downloader.format_movie_label("Dune", "2026"), "Dune (2026)")
        self.assertEqual(downloader.format_movie_label("Dune", ""), "Dune")
        self.assertEqual(downloader.format_movie_label("Dune", "  "), "Dune")
        self.assertEqual(downloader.trailer_stem("Dune", "2026"), "Dune 2026")
        self.assertEqual(downloader.trailer_stem("Dune", ""), "Dune")

    def test_exact_stem_matching_and_temp_file_filtering(self):
        for name in (
            "Up.mp4",
            "Up 2.mp4",
            "Upgrade.mp4",
            "Up.norm_tmp.mp4",
            "Up.mp4.part",
            "Other.ytdl",
        ):
            with open(os.path.join(self.tmpdir.name, name), "wb") as handle:
                handle.write(b"x")

        self.assertEqual(
            downloader.find_local_trailer("Up", ""),
            os.path.join(self.tmpdir.name, "Up.mp4"),
        )
        self.assertIsNone(downloader.find_local_trailer("U", ""))
        self.assertEqual(downloader.count_trailers(), 3)

        # Removing Up.mp4 leaves only Up 2.mp4 and Upgrade.mp4
        os.remove(os.path.join(self.tmpdir.name, "Up.mp4"))
        self.assertIsNone(downloader.find_local_trailer("Up", ""))
        self.assertEqual(downloader.count_trailers(), 2)

        # prune ignores .norm_tmp and .part
        removed = downloader.prune(cap=1)
        self.assertEqual(removed, 1)
        self.assertTrue(
            os.path.isfile(os.path.join(self.tmpdir.name, "Up.norm_tmp.mp4"))
        )
        self.assertTrue(
            os.path.isfile(os.path.join(self.tmpdir.name, "Up.mp4.part"))
        )

        # normalize_all ignores .norm_tmp and .part
        seen = []
        with mock.patch.object(
            downloader.ffmpeg_loader, "installed", return_value=True
        ), mock.patch.object(
            downloader,
            "normalize_audio",
            side_effect=lambda p, cancel_cb=None: (seen.append(os.path.basename(p)) or (True, "")),
        ):
            ok, failed = downloader.normalize_all()
        self.assertEqual((ok, failed), (1, 0))
        self.assertEqual(len(seen), 1)
        self.assertNotIn(".norm_tmp", seen[0])

    def test_vfs_folder_rejected_in_download_and_list_movies(self):
        STATE.settings["api_key"] = "fake-key"
        STATE.settings["trailer_dir"] = "smb://server/share/trailers"
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader, "load", return_value=object()
                ):
            with self.assertRaises(downloader.DownloadError) as ctx:
                downloader.download("abc123", "Movie", "2026")
        self.assertIn("smb://", str(ctx.exception))

        STATE.directory_items.clear()
        addon.list_movies()
        self.assertTrue(STATE.directory_items)
        self.assertIn("smb://", STATE.directory_items[0][2].label)

    def test_ssl_default_and_client_args(self):
        expected_clients = {"youtube": {"player_client": ["web_embedded", "default"]}}
        self.assertEqual(downloader._client_args(False), expected_clients)
        self.assertEqual(downloader._client_args(True), expected_clients)
        base_opts = downloader._base_options(None, 1080)
        self.assertFalse(base_opts["nocheckcertificate"])
        self.assertIn("js_runtimes", base_opts)
        self.assertEqual(base_opts["remote_components"], ["ejs:github"])
        self.assertIn("cachedir", base_opts)
        STATE.settings["allow_insecure_ssl"] = "true"
        self.assertTrue(downloader._base_options(None, 1080)["nocheckcertificate"])

        captured = {}

        class FakeYoutubeDL:
            def __init__(self, options):
                captured.update(options)

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=False):
                return {"url": "https://example.invalid/video.mp4"}

        STATE.settings["allow_insecure_ssl"] = "false"
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader,
                    "load",
                    return_value=types.SimpleNamespace(YoutubeDL=FakeYoutubeDL),
                ):
            url, err = downloader.get_stream_url("abc123")
        self.assertEqual(err, "")
        self.assertEqual(url, "https://example.invalid/video.mp4")
        self.assertFalse(captured["nocheckcertificate"])
        self.assertEqual(captured["extractor_args"], expected_clients)
        self.assertIn("js_runtimes", captured)
        self.assertEqual(captured["remote_components"], ["ejs:github"])
        self.assertIn("cachedir", captured)

    def test_format_selector_prefers_https_without_ffmpeg_and_avc1_with_ffmpeg(self):
        no_ff = downloader._format_selector(720, False)
        self.assertTrue(
            no_ff.startswith(
                "best[protocol=https][vcodec!=none][acodec!=none][height<=720]/"
                "best[protocol=https][vcodec!=none][acodec!=none]/"
            )
        )
        self.assertIn("best[vcodec!=none][acodec!=none][height<=720]", no_ff)

        with_ff = downloader._format_selector(1080, True)
        self.assertIn("bestvideo[height<=1080][vcodec^=avc1]+bestaudio[acodec^=mp4a]/", with_ff)
        self.assertIn("best[height<=1080][vcodec^=avc1]/", with_ff)
        self.assertLess(
            with_ff.index("best[height<=1080][vcodec^=avc1]/"),
            with_ff.index("best[height<=1080]/"),
        )

    def test_ensure_companions_called_before_options_in_probe_stream_and_download(self):
        out_path = os.path.join(self.tmpdir.name, "Order 2026.mp4")
        events = []

        class FakeYoutubeDL:
            def __init__(self, options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=True, process=True):
                if download:
                    with open(out_path, "wb") as handle:
                        handle.write(b"v")
                    return {"requested_downloads": [{"filepath": out_path}]}
                return {"url": "https://example.invalid/v.mp4", "height": 720}

        fake_ytdlp = types.SimpleNamespace(YoutubeDL=FakeYoutubeDL)

        def fake_ensure(mod):
            events.append("ensure_companions")
            return mod

        def fake_js_runtimes():
            events.append("js_runtimes")
            return {"quickjs": {"path": "/tmp/qjs"}}

        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(downloader.ytdlp_loader, "load", return_value=fake_ytdlp), \
                mock.patch.object(downloader.ytdlp_loader, "ensure_companions", side_effect=fake_ensure), \
                mock.patch.object(downloader.ytdlp_loader, "js_runtimes", side_effect=fake_js_runtimes), \
                mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            events.clear()
            downloader.probe_info("abc123")
            self.assertEqual(events, ["ensure_companions", "js_runtimes"])

            events.clear()
            downloader.get_stream_url("abc123")
            self.assertEqual(events, ["ensure_companions", "js_runtimes"])

            events.clear()
            downloader.download("abc123", "Order", "2026")
            self.assertEqual(events, ["ensure_companions", "js_runtimes"])

    def test_cancel_during_download_cleans_partials_and_logs_no_error(self):
        existing = os.path.join(self.tmpdir.name, "Movie 2026.mp4")
        part = os.path.join(self.tmpdir.name, "Movie 2026.mp4.part")
        ytdl = os.path.join(self.tmpdir.name, "Movie 2026.mp4.ytdl")
        frag = os.path.join(self.tmpdir.name, "Movie 2026.f137.mp4")
        for p in (existing, part, ytdl, frag):
            with open(p, "wb") as handle:
                handle.write(b"data")

        class CancelYoutubeDL:
            def __init__(self, options):
                self.hooks = options.get("progress_hooks", [])

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=True):
                for h in self.hooks:
                    h({"status": "downloading", "downloaded_bytes": 10, "total_bytes": 100})
                return {}

        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader,
                    "load",
                    return_value=types.SimpleNamespace(YoutubeDL=CancelYoutubeDL),
                ), mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            with self.assertRaises(downloader.CancelledError):
                downloader.download(
                    "abc123", "Movie", "2026", cancel_cb=lambda: True
                )

        self.assertTrue(os.path.isfile(existing))
        self.assertFalse(os.path.exists(part))
        self.assertFalse(os.path.exists(ytdl))
        self.assertFalse(os.path.exists(frag))
        self.assertFalse(any(level == 3 for level, _msg in STATE.logs))

    def _make_fake_popen(self, cmds, behaviors):
        class FakePopen:
            def __init__(self, cmd, **kwargs):
                cmds.append(cmd)
                self._behavior = behaviors.pop(0)
                self.returncode = 0
                self.killed = False

            def communicate(self, timeout=None):
                if callable(self._behavior):
                    return self._behavior(self, timeout)
                rc, out, err, side_effect = self._behavior
                if side_effect:
                    side_effect(cmds[-1])
                self.returncode = rc
                return out, err

            def kill(self):
                self.killed = True
                self.returncode = -9

        return FakePopen

    @staticmethod
    def _write_bytes(path, data):
        with open(path, "wb") as handle:
            handle.write(data)

    def test_normalize_audio_mp4_webm_ar48000_and_mtime_preserved(self):
        for ext, expected_codec, expect_faststart in (
            (".mp4", "aac", True),
            (".webm", "libopus", False),
        ):
            with self.subTest(ext=ext):
                path = os.path.join(self.tmpdir.name, "Clip%s" % ext)
                self._write_bytes(path, b"orig")
                old_ts = 1700000000
                os.utime(path, (old_ts, old_ts))

                pass1_json = json.dumps(
                    {
                        "input_i": "-24.00",
                        "input_tp": "-3.00",
                        "input_lra": "8.00",
                        "input_thresh": "-34.00",
                        "target_offset": "0.50",
                    }
                )
                cmds = []
                behaviors = [
                    (0, "", pass1_json, None),
                    (
                        0,
                        "",
                        "",
                        lambda cmd: self._write_bytes(cmd[-1], b"normalized"),
                    ),
                ]
                with mock.patch.object(
                    downloader.ffmpeg_loader, "binary", return_value="/bin/ffmpeg"
                ), mock.patch.object(
                    downloader.subprocess,
                    "Popen",
                    self._make_fake_popen(cmds, behaviors),
                ):
                    ok, err = downloader.normalize_audio(path)

                self.assertTrue(ok, err)
                self.assertEqual(len(cmds), 2)
                cmd2 = cmds[1]
                self.assertIn("-ar", cmd2)
                self.assertEqual(cmd2[cmd2.index("-ar") + 1], "48000")
                self.assertEqual(cmd2[cmd2.index("-c:a") + 1], expected_codec)
                if expect_faststart:
                    self.assertIn("+faststart", cmd2)
                else:
                    self.assertNotIn("+faststart", cmd2)
                self.assertEqual(int(os.path.getmtime(path)), old_ts)
                self.assertEqual(int(os.path.getatime(path)), old_ts)

    def test_normalize_audio_skips_already_normalized_and_silent(self):
        path = os.path.join(self.tmpdir.name, "Skip.mp4")
        with open(path, "wb") as handle:
            handle.write(b"orig")

        for stats, expected_msg in (
            (
                {
                    "input_i": "-16.2",
                    "input_tp": "-1.6",
                    "input_lra": "7.0",
                    "input_thresh": "-26.0",
                    "target_offset": "0.2",
                },
                "Already normalized",
            ),
            (
                {
                    "input_i": "-inf",
                    "input_tp": "-inf",
                    "input_lra": "0.0",
                    "input_thresh": "-inf",
                    "target_offset": "inf",
                },
                "Skipped silent audio",
            ),
        ):
            with self.subTest(expected_msg=expected_msg):
                cmds = []
                behaviors = [(0, "", json.dumps(stats), None)]
                with mock.patch.object(
                    downloader.ffmpeg_loader, "binary", return_value="/bin/ffmpeg"
                ), mock.patch.object(
                    downloader.subprocess,
                    "Popen",
                    self._make_fake_popen(cmds, behaviors),
                ):
                    ok, msg = downloader.normalize_audio(path)
                self.assertTrue(ok)
                self.assertEqual(msg, expected_msg)
                self.assertEqual(len(cmds), 1)

    def test_normalize_audio_falls_back_to_single_pass_on_non_finite_offset(self):
        path = os.path.join(self.tmpdir.name, "Fallback.mp4")
        with open(path, "wb") as handle:
            handle.write(b"orig")
        stats = {
            "input_i": "-22.0",
            "input_tp": "-2.0",
            "input_lra": "8.0",
            "input_thresh": "-32.0",
            "target_offset": "inf",
        }
        cmds = []
        behaviors = [
            (0, "", json.dumps(stats), None),
            (0, "", "", lambda cmd: self._write_bytes(cmd[-1], b"norm")),
        ]
        with mock.patch.object(
            downloader.ffmpeg_loader, "binary", return_value="/bin/ffmpeg"
        ), mock.patch.object(
            downloader.subprocess,
            "Popen",
            self._make_fake_popen(cmds, behaviors),
        ):
            ok, err = downloader.normalize_audio(path)
        self.assertTrue(ok, err)
        af_arg = cmds[1][cmds[1].index("-af") + 1]
        self.assertNotIn("linear=true", af_arg)
        self.assertNotIn("inf", af_arg.lower())

    def test_normalize_audio_cancel_kills_subprocess_and_cleans_tmp(self):
        path = os.path.join(self.tmpdir.name, "CancelNorm.mp4")
        tmp_path = os.path.join(self.tmpdir.name, "CancelNorm.norm_tmp.mp4")
        with open(path, "wb") as handle:
            handle.write(b"orig")

        pass1_json = json.dumps(
            {
                "input_i": "-24.00",
                "input_tp": "-3.00",
                "input_lra": "8.00",
                "input_thresh": "-34.00",
                "target_offset": "0.50",
            }
        )
        cmds = []
        cancel_flag = {"value": False}
        killed_procs = []

        def pass2_behavior(proc, timeout):
            if proc.killed:
                killed_procs.append(proc)
                return "", ""
            with open(tmp_path, "wb") as handle:
                handle.write(b"partial")
            cancel_flag["value"] = True
            raise subprocess.TimeoutExpired(cmds[-1], timeout)

        behaviors = [
            (0, "", pass1_json, None),
            pass2_behavior,
        ]
        with mock.patch.object(
            downloader.ffmpeg_loader, "binary", return_value="/bin/ffmpeg"
        ), mock.patch.object(
            downloader.subprocess,
            "Popen",
            self._make_fake_popen(cmds, behaviors),
        ):
            ok, err = downloader.normalize_audio(
                path, cancel_cb=lambda: cancel_flag["value"]
            )

        self.assertFalse(ok)
        self.assertEqual(err, "Cancelled")
        self.assertEqual(len(killed_procs), 1)
        self.assertFalse(os.path.exists(tmp_path))
        self.assertTrue(os.path.isfile(path))

    def test_probe_info_uses_process_false_and_download_reuses_raw_info(self):
        calls = []
        raw_info = {"id": "abc123", "extractor": "youtube", "height": 1080}
        out_path = os.path.join(self.tmpdir.name, "Reused 2026.mp4")

        class FakeYoutubeDL:
            def __init__(self, options):
                self.options = options

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def extract_info(self, url, download=True, process=True):
                calls.append(("extract_info", download, process))
                return dict(raw_info)

            def process_ie_result(self, info, download=False):
                calls.append(("process_ie_result", download))
                info["height"] = 1080
                if download:
                    with open(out_path, "wb") as handle:
                        handle.write(b"video")
                    return {"requested_downloads": [{"filepath": out_path}]}
                return info

        fake_ytdlp = types.SimpleNamespace(YoutubeDL=FakeYoutubeDL)
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(downloader.ytdlp_loader, "load", return_value=fake_ytdlp), \
                mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            height, probed, err = downloader.probe_info("abc123")
            self.assertEqual(err, "")
            self.assertEqual(height, 1080)
            self.assertEqual(probed, raw_info)

            calls.clear()
            path = downloader.download(
                "abc123", "Reused", "2026", pre_extracted_info=probed
            )

        self.assertEqual(path, out_path)
        self.assertEqual(calls, [("process_ie_result", True)])

    def test_download_falls_back_on_cached_error_but_not_cancel(self):
        out_path = os.path.join(self.tmpdir.name, "Fallback 2026.mp4")
        raw_info = {"id": "abc123", "extractor": "youtube"}

        def make_ydl(process_exc):
            calls = []

            class FakeYoutubeDL:
                def __init__(self, options):
                    self.options = options

                def __enter__(self):
                    return self

                def __exit__(self, exc_type, exc, tb):
                    return False

                def process_ie_result(self, info, download=False):
                    calls.append("process_ie_result")
                    raise process_exc

                def extract_info(self, url, download=True):
                    calls.append("extract_info")
                    with open(out_path, "wb") as handle:
                        handle.write(b"video")
                    return {"requested_downloads": [{"filepath": out_path}]}

            return FakeYoutubeDL, calls

        # Non-cancel error -> falls back to extract_info
        ydl_cls, calls = make_ydl(RuntimeError("expired cache"))
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader,
                    "load",
                    return_value=types.SimpleNamespace(YoutubeDL=ydl_cls),
                ), mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            path = downloader.download(
                "abc123", "Fallback", "2026", pre_extracted_info=raw_info
            )
        self.assertEqual(path, out_path)
        self.assertEqual(calls, ["process_ie_result", "extract_info"])

        # Cancel error -> does NOT fall back to extract_info
        ydl_cls, calls = make_ydl(downloader.CancelledError("Cancelled"))
        with mock.patch.object(downloader.kodi_compat, "apply"), \
                mock.patch.object(
                    downloader.ytdlp_loader,
                    "load",
                    return_value=types.SimpleNamespace(YoutubeDL=ydl_cls),
                ), mock.patch.object(downloader.ffmpeg_loader, "find", return_value=None):
            with self.assertRaises(downloader.CancelledError):
                downloader.download(
                    "abc123", "Fallback", "2026", pre_extracted_info=raw_info
                )
        self.assertEqual(calls, ["process_ie_result"])

    def test_local_trailer_index_scans_once(self):
        for name in ("Alpha 2026.mp4", "Beta 2026.mkv", "Alpha 2026.norm_tmp.mp4"):
            self._write_bytes(os.path.join(self.tmpdir.name, name), b"x")

        real_listdir = os.listdir
        listdir_calls = []

        def counting_listdir(path):
            listdir_calls.append(path)
            return real_listdir(path)

        with mock.patch.object(downloader.os, "listdir", side_effect=counting_listdir):
            index = downloader.local_trailer_index(self.tmpdir.name)

        self.assertEqual(len(listdir_calls), 1)
        self.assertEqual(
            set(index.keys()),
            {"alpha 2026", "beta 2026"},
        )


if __name__ == "__main__":
    unittest.main()

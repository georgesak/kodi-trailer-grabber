"""Unit tests for resources.lib.ffmpeg_loader OS/arch gating and extraction."""

import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
import zipfile
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

from resources.lib import config, ffmpeg_loader  # noqa: E402


class _FakeResponse:
    def __init__(self, data):
        self._buf = io.BytesIO(data)

    def read(self, size=-1):
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestFfmpegLoader(unittest.TestCase):
    def setUp(self):
        STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.profile_patch = mock.patch.object(
            config, "PROFILE_PATH", self.tmpdir.name
        )
        self.vendor_patch = mock.patch.object(
            config, "VENDOR_PATH", os.path.join(self.tmpdir.name, "vendor")
        )
        self.profile_patch.start()
        self.vendor_patch.start()

    def tearDown(self):
        self.vendor_patch.stop()
        self.profile_patch.stop()
        self.tmpdir.cleanup()

    def test_asset_suffixes_os_and_arch_matrix(self):
        self.assertEqual(
            ffmpeg_loader.ASSET_SUFFIXES[("linux", "x86_64")],
            "linux64-gpl.tar.xz",
        )
        self.assertEqual(
            ffmpeg_loader.ASSET_SUFFIXES[("linux", "aarch64")],
            "linuxarm64-gpl.tar.xz",
        )
        self.assertEqual(
            ffmpeg_loader.ASSET_SUFFIXES[("windows", "amd64")],
            "win64-gpl.zip",
        )
        self.assertNotIn(("darwin", "arm64"), ffmpeg_loader.ASSET_SUFFIXES)

    def test_unsupported_os_returns_false_without_network_call(self):
        with mock.patch("platform.system", return_value="Darwin"), \
                mock.patch("platform.machine", return_value="arm64"), \
                mock.patch("urllib.request.urlopen") as urlopen_mock:
            ok, message = ffmpeg_loader.bootstrap()
        self.assertFalse(ok)
        self.assertIn("darwin/arm64", message)
        urlopen_mock.assert_not_called()

    def test_bootstrap_extracts_windows_zip_binaries(self):
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w") as archive:
            archive.writestr("ffmpeg-build/bin/ffmpeg.exe", b"win-ffmpeg")
            archive.writestr("ffmpeg-build/bin/ffprobe.exe", b"win-ffprobe")
            archive.writestr("ffmpeg-build/bin/ignored.txt", b"nope")
        zip_bytes = zip_buf.getvalue()

        meta = {
            "assets": [
                {
                    "name": "ffmpeg-master-latest-win64-gpl.zip",
                    "size": len(zip_bytes),
                    "browser_download_url": "https://example.invalid/win64-gpl.zip",
                }
            ]
        }

        with mock.patch("platform.system", return_value="Windows"), \
                mock.patch("platform.machine", return_value="AMD64"), \
                mock.patch(
                    "urllib.request.urlopen",
                    side_effect=[
                        _FakeResponse(json.dumps(meta).encode("utf-8")),
                        _FakeResponse(zip_bytes),
                    ],
                ):
            ok, message = ffmpeg_loader.bootstrap()

        self.assertTrue(ok, message)
        bin_dir = os.path.join(config.VENDOR_PATH, "ffmpeg")
        self.assertTrue(os.path.isfile(os.path.join(bin_dir, "ffmpeg.exe")))
        self.assertTrue(os.path.isfile(os.path.join(bin_dir, "ffprobe.exe")))
        self.assertFalse(os.path.exists(os.path.join(bin_dir, "ignored.txt")))

    def test_bootstrap_extracts_linux_tar_xz_binaries(self):
        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:xz") as archive:
            for rel, payload in (
                ("ffmpeg-build/bin/ffmpeg", b"linux-ffmpeg"),
                ("ffmpeg-build/bin/ffprobe", b"linux-ffprobe"),
                ("ffmpeg-build/doc/readme.txt", b"docs"),
            ):
                info = tarfile.TarInfo(name=rel)
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))
        tar_bytes = tar_buf.getvalue()

        meta = {
            "assets": [
                {
                    "name": "ffmpeg-master-latest-linux64-gpl.tar.xz",
                    "size": len(tar_bytes),
                    "browser_download_url": "https://example.invalid/linux64-gpl.tar.xz",
                }
            ]
        }

        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch(
                    "urllib.request.urlopen",
                    side_effect=[
                        _FakeResponse(json.dumps(meta).encode("utf-8")),
                        _FakeResponse(tar_bytes),
                    ],
                ):
            ok, message = ffmpeg_loader.bootstrap()

        self.assertTrue(ok, message)
        bin_dir = os.path.join(config.VENDOR_PATH, "ffmpeg")
        self.assertTrue(os.path.isfile(os.path.join(bin_dir, "ffmpeg")))
        self.assertTrue(os.path.isfile(os.path.join(bin_dir, "ffprobe")))
        self.assertFalse(os.path.exists(os.path.join(bin_dir, "readme.txt")))

    def test_find_ignores_wrong_os_binary_name(self):
        bin_dir = os.path.join(config.VENDOR_PATH, "ffmpeg")
        os.makedirs(bin_dir)
        posix_bin = os.path.join(bin_dir, "ffmpeg")
        with open(posix_bin, "wb") as handle:
            handle.write(b"elf")

        with mock.patch.object(ffmpeg_loader.os, "name", "nt"), \
                mock.patch("shutil.which", return_value=None):
            self.assertIsNone(ffmpeg_loader.find())

        os.remove(posix_bin)
        win_bin = os.path.join(bin_dir, "ffmpeg.exe")
        with open(win_bin, "wb") as handle:
            handle.write(b"pe")

        with mock.patch.object(ffmpeg_loader.os, "name", "posix"), \
                mock.patch("shutil.which", return_value=None):
            self.assertIsNone(ffmpeg_loader.find())

    def _make_linux_tar_bytes(self):
        tar_buf = io.BytesIO()
        with tarfile.open(fileobj=tar_buf, mode="w:xz") as archive:
            info = tarfile.TarInfo(name="ffmpeg-build/bin/ffmpeg")
            payload = b"new-linux-ffmpeg"
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        return tar_buf.getvalue()

    def test_bootstrap_verifies_sha256_and_preserves_existing_on_mismatch(self):
        tar_bytes = self._make_linux_tar_bytes()
        good_digest = "sha256:" + hashlib.sha256(tar_bytes).hexdigest()

        meta_good = {
            "assets": [
                {
                    "name": "ffmpeg-master-latest-linux64-gpl.tar.xz",
                    "size": len(tar_bytes),
                    "digest": good_digest,
                    "browser_download_url": "https://example.invalid/linux64-gpl.tar.xz",
                }
            ]
        }
        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch(
                    "urllib.request.urlopen",
                    side_effect=[
                        _FakeResponse(json.dumps(meta_good).encode("utf-8")),
                        _FakeResponse(tar_bytes),
                    ],
                ):
            ok, message = ffmpeg_loader.bootstrap()
        self.assertTrue(ok, message)

        bin_path = os.path.join(config.VENDOR_PATH, "ffmpeg", "ffmpeg")
        with open(bin_path, "wb") as handle:
            handle.write(b"existing-good")

        meta_bad = {
            "assets": [
                {
                    "name": "ffmpeg-master-latest-linux64-gpl.tar.xz",
                    "size": len(tar_bytes),
                    "digest": "sha256:" + ("0" * 64),
                    "browser_download_url": "https://example.invalid/linux64-gpl.tar.xz",
                }
            ]
        }
        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch(
                    "urllib.request.urlopen",
                    side_effect=[
                        _FakeResponse(json.dumps(meta_bad).encode("utf-8")),
                        _FakeResponse(tar_bytes),
                    ],
                ):
            ok, message = ffmpeg_loader.bootstrap()
        self.assertFalse(ok)
        self.assertIn("SHA-256", message)
        with open(bin_path, "rb") as handle:
            self.assertEqual(handle.read(), b"existing-good")
        self.assertFalse(
            os.path.exists(os.path.join(config.PROFILE_PATH, "ffmpeg.tar.xz.tmp"))
        )

    def test_bootstrap_cancel_preserves_existing_and_cleans_tmp(self):
        bin_dir = os.path.join(config.VENDOR_PATH, "ffmpeg")
        os.makedirs(bin_dir)
        bin_path = os.path.join(bin_dir, "ffmpeg")
        with open(bin_path, "wb") as handle:
            handle.write(b"existing-good")

        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch("urllib.request.urlopen") as urlopen_mock:
            ok, message = ffmpeg_loader.bootstrap(cancel_cb=lambda: True)

        self.assertFalse(ok)
        self.assertEqual(message, "Cancelled")
        urlopen_mock.assert_not_called()
        with open(bin_path, "rb") as handle:
            self.assertEqual(handle.read(), b"existing-good")
        self.assertFalse(
            os.path.exists(os.path.join(config.PROFILE_PATH, "ffmpeg.tar.xz.tmp"))
        )


if __name__ == "__main__":
    unittest.main()
